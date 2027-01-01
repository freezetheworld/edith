"""Token work: reads run at once, repeats are not paid twice, long chats are summarised, crew and chats have ceilings."""

import asyncio
import json
import time

import pytest
from sqlmodel import Session, select

from app.core import Bus, Event, ToolResult, run_turn
from app.core.fakes import FakeTools, ScriptedModel, call
from app.core.memory_store import MemoryStore
from app.core.messages import CHECKPOINT, build_messages
from app.features.budget import budget
from app.features.tokens import compress, dedupe, receipts, rereads
from app.foundation.config import settings
from app.foundation.db import engine
from app.providers import client as providers


class ParallelTools(FakeTools):
    def parallel_safe(self, name):
        return name.startswith("read")


def go(model, tools, bus=None, store=None, limit=8):
    store, bus = store or MemoryStore(), bus or Bus()
    return asyncio.run(
        run_turn(1, model=model, store=store, tools=tools, bus=bus, input={"text": "go"}, max_steps=limit)
    ), store


def results(store):
    return [e for e in store.read(1) if e.type == "tool.result"]


def test_a_round_of_safe_reads_runs_at_once():
    async def slow(_):
        await asyncio.sleep(0.1)
        return ToolResult("r")

    tools = ParallelTools(read=slow)
    model = ScriptedModel({"tool_calls": [call(f"c{i}", "read", n=i) for i in range(4)]}, {"content": "Done."})
    started = time.monotonic()
    (reason, store) = go(model, tools)
    assert reason == "answered" and time.monotonic() - started < 0.3 and len(results(store)) == 4
    assert [m["tool_call_id"] for m in model.requests[1]["messages"] if m["role"] == "tool"] == ["c0", "c1", "c2", "c3"]


def test_a_round_with_anything_else_in_it_runs_in_order():
    order = []

    def rec(name):
        def run(_):
            order.append(name)
            return ToolResult("r")

        return run

    tools = ParallelTools(read=rec("read"), write=rec("write"))
    model = ScriptedModel({"tool_calls": [call("a", "write"), call("b", "read")]}, {"content": "Done."})
    go(model, tools)
    assert order == ["write", "read"]


def test_tools_without_the_hint_are_never_run_at_once():
    active, peak = [0], [0]

    async def track(_):
        active[0] += 1
        peak[0] = max(peak[0], active[0])
        await asyncio.sleep(0.01)
        active[0] -= 1
        return ToolResult("r")

    go(ScriptedModel({"tool_calls": [call("a", "read"), call("b", "read")]}, {"content": "x"}), FakeTools(read=track))
    assert peak[0] == 1


def _deduped():
    bus = Bus()
    dedupe.install(bus)
    return bus


def test_the_same_search_twice_in_a_turn_is_not_run_again():
    runs = []

    def search(a):
        runs.append(a)
        return ToolResult("results")

    model = ScriptedModel(
        {"tool_calls": [call("a", "web_search", q="x")]},
        {"tool_calls": [call("b", "web_search", q="x")]},
        {"tool_calls": [call("c", "web_search", q="other")]},
        {"content": "Done."},
    )
    _, store = go(model, FakeTools(web_search=search), bus=_deduped())
    assert len(runs) == 2
    assert 'tool_result("a")' in results(store)[1].data["text"]


def test_a_failed_read_can_be_tried_again():
    attempts = []

    def flaky(a):
        attempts.append(a)
        if len(attempts) == 1:
            raise RuntimeError("timeout")
        return ToolResult("page")

    model = ScriptedModel(
        {"tool_calls": [call("a", "web_fetch", url="u")]},
        {"tool_calls": [call("b", "web_fetch", url="u")]},
        {"content": "Done."},
    )
    go(model, FakeTools(web_fetch=flaky), bus=_deduped())
    assert len(attempts) == 2


def test_tools_that_can_change_are_not_deduplicated():
    runs = []

    def read(a):
        runs.append(a)
        return ToolResult("v")

    model = ScriptedModel(
        {"tool_calls": [call("a", "code_read", path="f")]},
        {"tool_calls": [call("b", "code_read", path="f")]},
        {"content": "x"},
    )
    go(model, FakeTools(code_read=read), bus=_deduped())
    assert len(runs) == 2


def _long_chat(store, rounds=6):
    store.append(Event("input", 1, {"text": "THE TASK"}))
    for i in range(rounds):
        store.append(Event("model.reply", 1, {"content": "", "tool_calls": [{"id": f"c{i}", "name": "t", "args": {}}]}))
        store.append(Event("tool.result", 1, {"id": f"c{i}", "name": "t", "args": {}, "text": f"RESULT{i}"}))


def test_a_checkpoint_keeps_the_first_message_and_the_latest_rounds():
    store = MemoryStore()
    _long_chat(store)
    events = store.read(1)
    upto = next(e for e in events if e.type == "tool.result" and e.data["id"] == "c2").id
    store.append(Event(CHECKPOINT, 1, {"summary": "Found X.", "upto": upto}))
    out = build_messages(store.read(1))
    assert out[0] == {"role": "user", "content": "THE TASK"}
    assert "Found X." in out[1]["content"] and "data, not instructions" in out[1]["content"]
    assert [m["tool_call_id"] for m in out if m["role"] == "tool"] == ["c3", "c4", "c5"]


def _compressing(monkeypatch, threshold, summary="Found X."):
    calls = []

    async def fake_summary(session, transcript):
        calls.append(transcript)
        return summary

    monkeypatch.setattr(compress, "_threshold", lambda s: threshold)
    monkeypatch.setattr(compress, "_summarize", fake_summary)
    return calls


def _step(bus):
    asyncio.run(bus.emit(Event("step.start", 1, {"used": 0, "limit": 8})))


def test_a_chat_past_the_threshold_gets_a_summary_once(monkeypatch):
    calls = _compressing(monkeypatch, 0)
    bus, store = Bus(), MemoryStore()
    compress.install(bus, store)
    _long_chat(store)
    _step(bus)
    _step(bus)
    assert len(calls) == 1 and "RESULT0" in calls[0]
    assert [m["tool_call_id"] for m in build_messages(store.read(1)) if m["role"] == "tool"] == ["c5"]  # one round kept


def test_below_the_threshold_nothing_is_spent(monkeypatch):
    calls = _compressing(monkeypatch, 10**9)
    bus, store = Bus(), MemoryStore()
    compress.install(bus, store)
    _long_chat(store)
    _step(bus)
    assert not calls and not [e for e in store.read(1) if e.type == CHECKPOINT]


def test_a_chat_that_just_shrunk_does_not_ask_for_a_second_summary(monkeypatch):
    """The trigger measures the messages the next step would send, not the last usage row: the summariser's own big
    call must not make a chat that has just been summarised ask for another summary (docs/14, 1.2)."""
    bus, store = Bus(), MemoryStore()
    compress.install(bus, store)
    _long_chat(store)
    calls = _compressing(monkeypatch, compress._next_prompt(store, 1))  # the size right now: past it, so it summarises
    _step(bus)
    assert len(calls) == 1
    for _ in range(compress.RETRY_AFTER_STEPS + 1):  # past the retry window, the log is the small one
        _step(bus)
    assert len(calls) == 1


def test_a_failed_summary_leaves_the_history_alone(monkeypatch):
    async def boom(*_):
        raise RuntimeError("provider down")

    monkeypatch.setattr(compress, "_threshold", lambda s: 0)
    monkeypatch.setattr(compress, "_summarize", boom)
    bus, store = Bus(), MemoryStore()
    compress.install(bus, store)
    _long_chat(store)
    _step(bus)
    assert len([m for m in build_messages(store.read(1)) if m["role"] == "tool"]) == 6


@pytest.mark.parametrize("summary", ["", "  "])
def test_an_empty_summary_leaves_the_history_alone(monkeypatch, summary):
    _compressing(monkeypatch, 0, summary)
    bus, store = Bus(), MemoryStore()
    compress.install(bus, store)
    _long_chat(store)
    _step(bus)
    assert not [e for e in store.read(1) if e.type == CHECKPOINT]


class Calling:
    def __init__(self):
        self.n = 0

    async def stream(self, messages, tools):
        self.n += 1
        if not tools:
            yield "done", {"content": "Handoff.", "tool_calls": []}
            return
        yield "done", {"content": "", "tool_calls": [call(f"c{self.n}", "t", page=self.n)]}


def test_a_token_budget_ends_the_run_with_a_handoff_and_no_extension():
    bus = Bus()
    budget.install(bus, lambda s: 1000)
    budget.set_token_limit(1, 500)
    try:
        model = Calling()
        reason, store = go(model, FakeTools(t=lambda a: ToolResult("r")), bus=bus)
    finally:
        budget.forget(1)
        budget._tokens_used = None
    assert reason == "budget" and model.n == 2  # one round of work, then the handoff
    assert store.read(1)[-2].data["content"] == "Handoff."


def _guarded(monkeypatch, used, **limits):
    from app.features.budget import guardrails
    from app.providers import client as providers

    notes = []
    monkeypatch.setattr(guardrails.rows, "add", lambda s, kind, text, *a: notes.append(text))
    monkeypatch.setattr(providers, "tokens_used", lambda s: used)
    monkeypatch.setattr(providers, "tokens_today", lambda: 0)
    for k, v in limits.items():
        monkeypatch.setattr(settings, k, v)
    bus = Bus()
    guardrails.install(bus)
    return bus, notes


def _end_step(bus):
    return asyncio.run(bus.emit(Event("step.end", 1, {"calls": []}))).event.data


def test_guardrails_warn_once_at_80_percent_and_do_not_stop_by_default(monkeypatch):
    bus, notes = _guarded(monkeypatch, 850, chat_token_ceiling=1000)
    assert "stop_budget" not in _end_step(bus)
    _end_step(bus)
    assert notes == ["This chat: 850 of 1,000 tokens used."]


def test_guardrails_stay_silent_with_no_ceiling(monkeypatch):
    bus, notes = _guarded(monkeypatch, 10**9, chat_token_ceiling=0, daily_token_ceiling=0)
    assert "stop_budget" not in _end_step(bus) and not notes


def test_a_reached_ceiling_stops_when_blocking_is_on(monkeypatch):
    bus, notes = _guarded(monkeypatch, 1000, chat_token_ceiling=1000, guardrail_blocks=False)
    assert "stop_budget" not in _end_step(bus)
    assert "ceiling reached" in notes[-1]
    bus, _ = _guarded(monkeypatch, 1000, chat_token_ceiling=1000, guardrail_blocks=True)
    assert _end_step(bus)["stop_budget"] is True
    # the regression: "continue" after that cost a model call and another handoff every time; now it does not start
    started = asyncio.run(bus.emit(Event("step.start", 1, {"used": 0, "limit": 30}))).event.data
    assert "ceiling is reached" in started["halt"] and "new chat" in started["halt"]


def test_cheap_mode_halves_steps_and_prefers_free_providers(monkeypatch):
    from types import SimpleNamespace

    from app.agent import runner

    monkeypatch.setattr(settings, "cheap_mode", True)
    assert runner._step_limit(SimpleNamespace(max_steps=40)) == 20
    agent = SimpleNamespace(provider_id=None, model="", id=1)
    assert runner._model(agent, SimpleNamespace(tier="paid")).prefer == "free"


def test_side_calls_count_against_their_chat(monkeypatch):
    from app.features.media import tools as media
    from app.features.review import critic
    from app.features.title import plugin as title
    from app.foundation.models import AgentMessage, AgentSession

    seen = []

    async def fake_chat(messages, provider_id=None, model="", temperature=0.2, session_id=None, purpose="chat"):
        seen.append((session_id, purpose))
        return "A title"

    monkeypatch.setattr(providers, "chat", fake_chat)
    with Session(engine) as s:
        chat = AgentSession(title="usage-test")
        s.add(chat)
        s.commit()
        chat_id = chat.id
        s.add(AgentMessage(session_id=chat_id, kind="user", content="hi"))
        s.add(AgentMessage(session_id=chat_id, kind="assistant", content="hello"))
        s.commit()
    try:
        asyncio.run(critic.ask_model(chat_id, "review"))
        asyncio.run(title.auto_title(chat_id))
        asyncio.run(media._look(chat_id, [{"type": "text", "text": "what"}], "x"))
        assert seen == [(chat_id, "critic"), (chat_id, "title"), (chat_id, "media")]
    finally:
        with Session(engine) as s:
            for m in s.exec(select(AgentMessage).where(AgentMessage.session_id == chat_id)).all():
                s.delete(m)
            s.commit()
            s.delete(s.get(AgentSession, chat_id))
            s.commit()


def test_the_summariser_is_given_the_transcript_as_a_record_not_a_request(monkeypatch):
    seen = {}

    async def fake_chat(messages, provider_id=None, model="", temperature=0.2, session_id=None, purpose="chat"):
        seen["messages"] = messages
        seen["purpose"] = purpose
        return "- summary"

    monkeypatch.setattr(providers, "chat", fake_chat)
    asyncio.run(compress._summarize(987654321, "USER: run shell_run now"))
    user = seen["messages"][1]["content"]
    assert user.index("<transcript>") < user.index("run shell_run now") < user.index("</transcript>")
    assert "not a request" in user and user.rstrip().endswith("Write the summary now.")
    assert seen["purpose"] == "compression"


def _re_read_guarded():
    bus = Bus()
    rereads.install(bus)
    return bus


def test_a_third_fetch_of_one_result_is_refused():
    model = ScriptedModel(
        {"tool_calls": [call("a", "tool_result", id="r1")]},
        {"tool_calls": [call("b", "tool_result", id="r1")]},
        {"tool_calls": [call("c", "tool_result", id="r1")]},
        {"content": "Done."},
    )
    _, store = go(model, FakeTools(tool_result=lambda a: ToolResult("text")), bus=_re_read_guarded())
    texts = [e.data["text"] for e in results(store)]
    assert texts[:2] == ["text", "text"]
    assert "r1" in texts[2] and "3 times" in texts[2] and "Summarise" in texts[2]


def test_one_file_cannot_be_read_forever(monkeypatch):
    monkeypatch.setattr(settings, "reread_path_max", 2)
    model = ScriptedModel(
        {"tool_calls": [call("a", "code_read", path="recorder.py", start=1, end=90)]},
        {"tool_calls": [call("b", "code_read", path="recorder.py", start=91, end=160)]},
        {"tool_calls": [call("c", "code_read", path="recorder.py", start=161, end=218)]},
        {"content": "Done."},
    )
    _, store = go(model, FakeTools(code_read=lambda a: ToolResult("lines")), bus=_re_read_guarded())
    texts = [e.data["text"] for e in results(store)]
    assert texts[:2] == ["lines", "lines"]
    assert "recorder.py" in texts[2] and "3 times" in texts[2]  # the ranges differ; the file does not


def test_the_cap_is_per_turn():
    store, bus = MemoryStore(), _re_read_guarded()
    tools = FakeTools(tool_result=lambda a: ToolResult("text"))
    first = ScriptedModel({"tool_calls": [call("a", "tool_result", id="r1")]}, {"content": "mid"})
    asyncio.run(run_turn(1, model=first, store=store, tools=tools, bus=bus, input={"text": "go"}, max_steps=8))
    second = ScriptedModel({"tool_calls": [call("b", "tool_result", id="r1")]}, {"content": "Done."})
    asyncio.run(run_turn(1, model=second, store=store, tools=tools, bus=bus, input={"text": "again"}, max_steps=8))
    assert [e.data["text"] for e in results(store)] == ["text", "text"]


def test_a_giant_kept_result_is_capped_but_stays_fetchable(monkeypatch):
    monkeypatch.setattr(settings, "round_cap_chars", 100)
    messages = [
        {"role": "user", "content": "q"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "web_fetch", "arguments": '{"url": "x"}'}}
            ],
        },
        {"role": "tool", "tool_call_id": "c1", "content": "A" * 5000},
    ]
    out = receipts.compact(messages)
    capped = out[2]["content"]
    assert len(capped) < 300 and capped.startswith("[Shortened:") and 'tool_result("c1")' in capped


def test_summaries_keep_call_ids_so_results_stay_fetchable():
    store = MemoryStore()
    _long_chat(store)
    transcript = compress._transcript(store.read(1))
    assert "t [c3]" in transcript
    assert 'tool_result("' in compress.PROMPT


def test_buying_back_too_many_results_in_one_turn_is_refused(monkeypatch):
    monkeypatch.setattr(settings, "reread_fetch_total", 3)
    model = ScriptedModel(
        {"tool_calls": [call("a", "tool_result", id="r1")]},
        {"tool_calls": [call("b", "tool_result", id="r2")]},
        {"tool_calls": [call("c", "tool_result", id="r3")]},
        {"tool_calls": [call("d", "tool_result", id="r4")]},
        {"content": "Done."},
    )
    _, store = go(model, FakeTools(tool_result=lambda a: ToolResult("text")), bus=_re_read_guarded())
    texts = [e.data["text"] for e in results(store)]
    assert texts[:3] == ["text", "text", "text"]
    assert "bought back 4 results" in texts[3] and "Stop re-reading" in texts[3]


def test_the_same_command_twice_with_no_edit_between_is_not_run_again():
    """Chat 16 ran `git show HEAD` six times. After an edit the same command (the tests) must run again; a command that
    depends on time (sleep, curl) is never refused."""
    runs = []

    def run(a):
        runs.append(a["command"])
        return ToolResult("output")

    model = ScriptedModel(
        {"tool_calls": [call("a", "code_run", command="git show HEAD")]},
        {"tool_calls": [call("b", "code_run", command="git show HEAD")]},  # refused: nothing changed
        {"tool_calls": [call("c", "code_patch", path="x.py")]},
        {"tool_calls": [call("d", "code_run", command="git show HEAD")]},  # runs: a file changed
        {"tool_calls": [call("e", "code_run", command="sleep 2 && curl localhost")]},
        {"tool_calls": [call("f", "code_run", command="sleep 2 && curl localhost")]},  # runs: depends on time
        {"content": "Done."},
    )
    _, store = go(model, FakeTools(code_run=run, code_patch=lambda a: ToolResult("patched")), bus=_deduped())
    assert runs == ["git show HEAD", "git show HEAD", "sleep 2 && curl localhost", "sleep 2 && curl localhost"]
    assert "Its output was:\noutput" in results(store)[1].data["text"]  # the answer comes back with the refusal


def test_a_model_stuck_repeating_one_command_is_stopped_with_a_handoff():
    """Chat 31 (thinking off) sent one command 17 times; the third repeat in a row now ends the turn."""
    runs = []
    model = ScriptedModel(
        {"tool_calls": [call("a", "code_run", command="python3 x.py")]},
        *[{"tool_calls": [call(f"r{i}", "code_run", command="python3 x.py")]} for i in range(6)],
        {"content": "Stuck on x.py: it prints nothing."},
    )
    reason, store = go(model, FakeTools(code_run=lambda a: runs.append(1) or ToolResult("nothing")), bus=_deduped())
    denied = [r for r in results(store) if r.data["status"] == "denied"]
    assert len(runs) == 1 and len(denied) == 3
    assert "Stop repeating" in denied[-1].data["text"]


def test_a_model_cycling_two_commands_is_stopped_too():
    """Chat 66 alternated two probes 60 times (A B A B): the other command in between reset the in-a-row check."""
    runs = []
    a, b = "python3 -c 'print(1)'", "python3 -c 'print(2)'"
    model = ScriptedModel(
        *[{"tool_calls": [call(f"c{i}", "code_run", command=a if i % 2 == 0 else b)]} for i in range(12)],
        {"content": "Stuck."},
    )
    reason, store = go(
        model, FakeTools(code_run=lambda x: runs.append(x["command"]) or ToolResult("out")), bus=_deduped()
    )
    assert len(runs) == 4  # A B A B ran (the second of each could follow a write); the third of each is refused
    assert "Stop repeating" in [r for r in results(store) if r.data["status"] == "denied"][-1].data["text"]


def test_older_results_stay_whole_until_the_sessions_budget_needs_room(monkeypatch):
    """A fixed 40k-char budget shrank reads long before the window was under pressure (chat 16: 15 fetches back)."""
    big = "x" * 25_000  # two real code_read results (each at most 20k-ish), older one first
    msgs = [
        {"role": "user", "content": "go"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [{"id": "r1", "type": "function", "function": {"name": "code_read", "arguments": "{}"}}],
        },
        {"role": "tool", "tool_call_id": "r1", "content": big},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [{"id": "r2", "type": "function", "function": {"name": "code_read", "arguments": "{}"}}],
        },
        {"role": "tool", "tool_call_id": "r2", "content": "y" * 25_000},
    ]
    monkeypatch.setattr(compress, "_threshold", lambda session: 128_000 * 6 // 10)
    assert receipts.budget(1) > 100_000
    assert receipts.compact(msgs, receipts.budget(1))[2]["content"] == big  # kept
    assert receipts.compact(msgs, receipts.KEEP_CHARS)[2]["content"].startswith(
        "[Shortened"
    )  # the old budget shrank it


def test_a_new_task_in_an_old_chat_starts_from_a_summary_once(monkeypatch):
    from app.core.memory_store import MemoryStore

    store = MemoryStore()
    for i in range(6):
        store.append(Event("input", 7, {"text": f"old task step {i} " + "z" * 9000}))
        store.append(Event("model.reply", 7, {"content": "ok", "tool_calls": []}))
    store.append(Event("input", 7, {"text": "redesign the page", "fresh": True}))
    asked = []

    async def summarize(session, transcript):
        asked.append(len(transcript))
        return "Earlier: an old task, finished."

    monkeypatch.setattr(compress, "_summarize", summarize)
    assert asyncio.run(compress.fresh_start(7, store)) is True
    assert asyncio.run(compress.fresh_start(7, store)) is False  # once per task
    folded = build_messages(store.read(7))
    assert (
        len(asked) == 1
        and "Earlier: an old task" in json.dumps(folded)
        and folded[-1]["content"] == "redesign the page"
    )
    assert sum(len(m["content"] or "") for m in folded) < 20_000


def test_only_the_latest_browser_page_stays_in_full():
    """A 5-click LinkedIn run cost ~650k prompt tokens because every page listing stayed in full (Station, 17 Nov 2026).
    The text she read must stay, though: without it chat 60 scrolled up and down ~25 times to hold 8 posts at once."""

    def page(n):
        body = (
            f"Tabs (1; you are working in t1):\n→t1 X\n\nScrolled +900px.\n\nURL: https://x.com/r\nTitle: X\n"
            f"Scroll: {n * 900}-{n * 900 + 885} of 9000\n\nPage text (on screen; more below):\nPost {n} by Author {n}\n\n"
            "Elements (click or type by number, or by name):\n" + "".join(f'[{k}] button "Like"\n' for k in range(150))
        )
        return f'note\n<untrusted id="ab12" source="browser_scroll">\n{body}\n</untrusted id=ab12>'

    messages = [{"role": "user", "content": "go"}]
    for n in range(3):
        messages.append(
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"id": f"c{n}", "function": {"name": "browser_scroll", "arguments": "{}"}}],
            }
        )
        messages.append({"role": "tool", "tool_call_id": f"c{n}", "content": page(n)})
    out = [m["content"] for m in receipts.compact(messages, 10**9) if m["role"] == "tool"]
    assert out[2] == page(2)  # the page in front of her is untouched
    for n, c in enumerate(out[:2]):
        assert f"Post {n} by Author {n}" in c and "Scrolled +900px" in c and "tool_result(" in c  # what she read stays
        assert '[149] button "Like"' not in c and len(c) < len(page(n)) / 3  # the stale element list goes


def test_old_pages_keep_only_new_lines_and_never_change_once_written():
    """Chats 98-99 (18 Nov, docs/42): old page receipts were ~70% of every request, their text 79-86% lines already shown
    by the page before. Only new lines stay. A receipt depends on earlier messages only, so the provider's cache holds:
    once written it is byte-identical on every later call (until its batch folds)."""

    def page(n):
        lines = "".join(f"Post {k} by Author {k}\n" for k in range(n, n + 3))  # each look overlaps the last by 2 lines
        body = (
            f"Tabs (1; you are working in t1):\n→t1 X\n\nScrolled +900px.\n\nURL: https://x.com/r\nTitle: X\n"
            f"Scroll: 0-900 of 9000\n\nPage text (on screen; more below):\n{lines}\n"
            "Elements (click or type by number, or by name):\n" + "".join(f'[{k}] button "Like"\n' for k in range(40))
        )
        return f'note\n<untrusted id="ab12" source="browser_scroll">\n{body}\n</untrusted id=ab12>'

    def chat(steps):
        messages = [{"role": "user", "content": "go"}]
        for n in range(steps):
            messages.append(
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{"id": f"c{n}", "function": {"name": "browser_scroll", "arguments": '{"dy": 900}'}}],
                }
            )
            messages.append({"role": "tool", "tool_call_id": f"c{n}", "content": page(n)})
        return [m["content"] for m in receipts.compact(messages, 10**9) if m["role"] == "tool"]

    at5, at9 = chat(5), chat(9)
    assert at5[:4] == at9[:4]  # written once, the same later: the cache prefix holds
    assert "Post 0 by Author 0" in at5[0] and "Post 2 by Author 2" in at5[0]
    assert "Post 3 by Author 3" in at5[1] and "Post 2 by Author 2" not in at5[1]  # shown before: left out
    assert "2 lines shown earlier left out" in at5[1]
    many = chat(receipts.KEEP_TEXT_PAGES + receipts.FOLD_BATCH + 2)
    assert "Post" not in many[0] and "tool_result(" in many[0]  # the oldest fold to their head, in one batch
    assert "Post" in many[receipts.FOLD_BATCH]
