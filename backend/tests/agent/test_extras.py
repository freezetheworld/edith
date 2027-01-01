"""py_run and processes, agent-written packs with scripts, the MCP bridge, and the critic loop."""

import asyncio
import json
import sys
import textwrap
from types import SimpleNamespace

import pytest

from app.agent.registry import TOOLS
from app.core import Bus, Event, run_turn
from app.core.fakes import ScriptedModel
from app.core.memory_store import MemoryStore
from app.features.packs import author, mcp
from app.features.packs import loader as packs
from app.features.review import critic
from app.features.shell import py_and_proc as execute
from app.features.vault import store as vault
from app.foundation.config import settings


def ctx(n=1):
    return SimpleNamespace(session=SimpleNamespace(id=n))


def go(coro):
    return asyncio.run(coro)


# --- py_run and processes -------------------------------------------------------------------------------------------


def test_py_run_prints_and_reports_failures():
    ok = go(execute.py_run({"code": "print(sum(range(10)))"}, ctx()))
    assert ok.ok and "45" in ok.text and ok.summary == "Ran Python"
    bad = go(execute.py_run({"code": "raise SystemExit(3)"}, ctx()))
    assert not bad.ok and bad.summary.endswith("(failed)")
    iso = go(execute.py_run({"code": "import sys; print(sys.flags.isolated)"}, ctx()))
    assert "1" in iso.text


def test_background_processes_can_be_started_read_and_stopped():
    async def scenario():
        started = await execute.proc_start({"command": "echo up; sleep 30"}, ctx())
        pid = int(started.text.split()[2].rstrip(":"))
        for _ in range(50):
            await asyncio.sleep(0.05)
            out = await execute.proc_read({"id": pid}, ctx())
            if "up" in out.text:
                break
        assert "[running]" in out.text and "up" in out.text
        assert "running" in (await execute.proc_list({}, ctx())).text
        await execute.proc_stop({"id": pid}, ctx())
        return (await execute.proc_read({"id": pid}, ctx())).text

    assert go(scenario()).startswith("[exited")
    assert not go(execute.proc_read({"id": 999}, ctx())).ok


# --- agent-written packs ----------------------------------------------------------------------------------------------


@pytest.fixture
def vault_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "vault_dir", str(tmp_path))
    vault.root()
    yield tmp_path
    packs.owned()  # unregisters any script tools the test made


def test_the_agent_can_write_a_pack_with_a_script_and_it_needs_approval_to_run(vault_dir):
    r = go(
        author.pack_write(
            {
                "name": "word-count",
                "summary": "Count words in a text.",
                "notes": "Pass {'text': '...'}.",
                "scripts": [
                    {
                        "name": "count",
                        "filename": "count.py",
                        "content": "import json, os\nprint(len(json.loads(os.environ['PACK_INPUT'])['text'].split()))",
                    }
                ],
            },
            ctx(),
        )
    )
    assert r.ok and "need approval" in r.text
    found = packs.all_packs()["word-count"]
    assert found.source == "vault" and found.tools == ["pk_word_count_count"]
    tool = TOOLS["pk_word_count_count"]
    assert tool.risk == "danger"  # asked in ask mode, refused in read-only
    out = go(tool.handler({"input": {"text": "one two three"}}, ctx()))
    assert out.ok and out.text.strip().endswith("3")
    assert "word-count" in {p.name for p in packs.stubs("assistant")}
    assert "pk_word_count_count" not in {s["function"]["name"] for s in packs.schemas("assistant", set())}
    assert "pk_word_count_count" in {s["function"]["name"] for s in packs.schemas("assistant", {"word-count"})}
    assert "pk_word_count_count" not in {s["function"]["name"] for s in packs.schemas("browser", {"word-count"})}
    assert go(author.pack_remove({"name": "word-count"}, ctx())).ok
    assert "pk_word_count_count" not in TOOLS and "word-count" not in packs.all_packs()


def test_pack_writing_refuses_bad_names_builtins_unknown_tools_and_odd_scripts(vault_dir):
    base = {"summary": "s", "notes": "n"}
    assert not go(author.pack_write({**base, "name": "../x"}, ctx())).ok
    assert "built-in" in go(author.pack_write({**base, "name": "web"}, ctx())).text
    assert "unknown tools" in go(author.pack_write({**base, "name": "ok-pack", "tools": ["nope"]}, ctx())).text
    bad = {"name": "x", "filename": "evil.exe", "content": "x"}
    assert not go(author.pack_write({**base, "name": "ok-pack", "scripts": [bad]}, ctx())).ok
    assert not go(author.pack_remove({"name": "web"}, ctx())).ok
    assert not (vault_dir / "packs" / "ok-pack").exists()


def test_a_pack_that_only_regroups_tools_works_without_scripts(vault_dir):
    assert go(
        author.pack_write(
            {"name": "triage", "summary": "Look around.", "notes": "Read only.", "tools": ["web_search", "vault_list"]},
            ctx(),
        )
    ).ok
    p = packs.all_packs()["triage"]
    assert p.tools == ["web_search", "vault_list"] and p.prompt == "Read only."
    go(author.pack_remove({"name": "triage"}, ctx()))


# --- MCP ---------------------------------------------------------------------------------------------------------------

FAKE_MCP = textwrap.dedent(
    """
    import json, sys
    for line in sys.stdin:
        msg = json.loads(line)
        if "id" not in msg:
            continue
        m = msg["method"]
        if m == "initialize":
            res = {"protocolVersion": "2024-11-05", "capabilities": {}, "serverInfo": {"name": "fake"}}
        elif m == "tools/list":
            res = {"tools": [
                {"name": "echo", "description": "Echo text", "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}}},
                {"name": "peek", "description": "Read only", "annotations": {"readOnlyHint": True}},
            ]}
        elif m == "tools/call":
            a = msg["params"]["arguments"]
            if msg["params"]["name"] == "echo":
                res = {"content": [{"type": "text", "text": "echo: " + a.get("text", "")}]}
            else:
                res = {"content": [{"type": "text", "text": "nope"}], "isError": True}
        else:
            res = {}
        print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": res}), flush=True)
    """
)


def test_mcp_servers_become_packs_with_callable_tools(tmp_path):
    (tmp_path / "server.py").write_text(FAKE_MCP)
    cfg = tmp_path / "mcp.json"
    cfg.write_text(
        json.dumps(
            {
                "servers": {
                    "fake files": {"command": sys.executable, "args": [str(tmp_path / "server.py")]},
                    "broken": {"command": "/no/such/binary"},
                }
            }
        )
    )

    async def scenario():
        await mcp.connect_all(cfg)
        try:
            found = mcp.packs()
            assert list(found) == ["mcp-fake-files"]  # the broken server is skipped, the other still works
            p = found["mcp-fake-files"]
            assert p.tools == ["mcp_fake_files_echo", "mcp_fake_files_peek"] and "untrusted" in p.prompt
            assert TOOLS["mcp_fake_files_echo"].risk == "act" and TOOLS["mcp_fake_files_peek"].risk == "read"
            out = await TOOLS["mcp_fake_files_echo"].handler({"text": "hi"}, ctx())
            assert out.ok and out.text == "echo: hi"
            assert not (await TOOLS["mcp_fake_files_peek"].handler({}, ctx())).ok  # the server's isError comes through
            assert "mcp-fake-files" in packs.all_packs()
            assert "mcp_fake_files_echo" in {
                s["function"]["name"] for s in packs.schemas("assistant", {"mcp-fake-files"})
            }
        finally:
            await mcp.shutdown()

    go(scenario())
    assert "mcp_fake_files_echo" not in TOOLS and not mcp.packs()


# --- critic -------------------------------------------------------------------------------------------------------------


def turn_with_critic(verdicts, on=True, replies=None):
    store = MemoryStore()
    if on:
        store.append(Event("setting", 1, {"critic": True}))
    bus = Bus()
    asked = []

    async def ask(session, prompt):
        asked.append(prompt)
        v = verdicts.pop(0)
        if isinstance(v, Exception):
            raise v
        return v

    critic.install(bus, store, ask)
    model = ScriptedModel(
        *(replies or [{"content": "first answer"}, {"content": "better answer"}, {"content": "again"}])
    )
    tools = SimpleNamespace(visible=lambda s: [], call=None)
    go(run_turn(1, model=model, store=store, tools=tools, bus=bus, input={"text": "do the thing"}))
    return model, store, asked


def test_critic_sends_the_agent_back_once_when_the_review_finds_problems():
    model, store, asked = turn_with_critic(["- misses the second half", "- still odd"])
    autos = [e.data for e in store.read(1) if e.type == "input" and e.data.get("auto")]
    assert len(autos) == 1 and autos[0]["critic"] and "misses the second half" in autos[0]["text"]
    assert len(model.requests) == 2 and len(asked) == 1  # one review per request
    assert "do the thing" in asked[0] and "first answer" in asked[0]


def test_critic_stays_quiet_when_off_when_ok_and_when_the_reviewer_fails():
    for verdicts, on in ((["OK"], True), (["- bad"], False), ([RuntimeError("down")], True)):
        model, store, _ = turn_with_critic(list(verdicts), on)
        assert len(model.requests) == 1 and not [e for e in store.read(1) if e.type == "input" and e.data.get("auto")]


def test_the_switch_is_the_latest_setting_event():
    on, off = Event("setting", 1, {"critic": True}), Event("setting", 1, {"critic": False})
    assert (
        critic.enabled([on])
        and not critic.enabled([on, off])
        and critic.enabled([on, off, on])
        and not critic.enabled([])
    )
