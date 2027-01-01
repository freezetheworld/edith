"""The bug that really happened (2026-11-14): EDITH said "I've written the trick up at skills/facebook-web-ui.md" in a
turn with no tool call. A claimed write no tool backs sends her back once; a real write, or an offer, does not."""

import asyncio

from app.core import Bus, run_turn
from app.core.events import ToolResult
from app.core.fakes import FakeTools, ScriptedModel, call
from app.core.memory_store import MemoryStore
from app.features.review import claims

CLAIM = (
    "Two things worth fixing: I've written the trick up at skills/facebook-web-ui.md so a future run doesn't "
    "rediscover it, and the real fix is on my side. Say the word and I'll raise that as a self-edit."
)


def turn(replies):
    tools = FakeTools(vault_write=lambda a: ToolResult("Saved."))
    bus, store, model = Bus(), MemoryStore(), ScriptedModel(*replies)
    claims.install(bus, store)
    asyncio.run(run_turn(1, model=model, store=store, tools=tools, bus=bus, input={"text": "what was hard?"}))
    return model, [e.data for e in store.read(1) if e.type == "input" and e.data.get("auto")]


def test_a_claimed_write_with_no_tool_call_is_sent_back_once():
    model, autos = turn([{"content": CLAIM}, {"content": CLAIM}, {"content": "never reached"}])
    assert len(autos) == 1 and "skills/facebook-web-ui.md" in autos[0]["text"]
    assert len(model.requests) == 2  # the second, still unbacked answer stands: no loop


def test_a_real_write_and_an_offer_pass():
    model, autos = turn(
        [{"tool_calls": [call("1", "vault_write", path="skills/facebook-web-ui.md", content="x")]}, {"content": CLAIM}]
    )
    assert not autos and len(model.requests) == 2
    offers = "I can save it to skills/facebook-web-ui.md if you want. Should I write `notes/x.md` too?"
    assert claims.claims(offers) == []
    assert claims.claims("Saved to `notes/ideas.md`. Works on Node.js too.") == [("saved", "notes/ideas.md")]


def test_a_write_whose_file_is_gone_by_the_answer_is_sent_back(tmp_path):
    """docs/53 Phase 5: the receipt is read back from disk, so "saved" is held to the file still being there."""
    target = tmp_path / "facebook-web-ui.md"
    target.write_text("x")

    def write(a):
        return ToolResult("Saved.", extra={"receipt": claims.file_receipt(target)})

    tools = FakeTools(vault_write=write, shell_run=lambda a: (target.unlink(), ToolResult("exit 0"))[1])
    bus, store = Bus(), MemoryStore()
    model = ScriptedModel(
        {"tool_calls": [call("1", "vault_write", path="skills/facebook-web-ui.md", content="x")]},
        {"tool_calls": [call("2", "shell_run", command="rm it")]},
        {"content": CLAIM},
        {"content": "It is not there any more, so nothing was saved."},
    )
    claims.install(bus, store)
    asyncio.run(run_turn(1, model=model, store=store, tools=tools, bus=bus, input={"text": "what was hard?"}))
    autos = [e.data for e in store.read(1) if e.type == "input" and e.data.get("auto")]
    assert len(autos) == 1 and "skills/facebook-web-ui.md" in autos[0]["text"]
