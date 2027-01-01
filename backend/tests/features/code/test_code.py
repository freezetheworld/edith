"""Anchor-based code editing: safe paths, symbols, anchors, refusals, diffs and undo."""

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlmodel import select

from app.features.code import codekit, tools
from app.features.code.codekit import CodeError
from app.foundation.config import settings

PY = """import os


class A:
    @staticmethod
    def f(x):
        return x + 1

    def g(self):
        return 2


def top():
    return 3
"""

TS = """export function foo(a) {
  if (a) { return "}" }
  return 1;
}

const bar = async (x) => {
  return x;
};

class K {
  go(a) {
    return a;
  }
}
"""


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "code_root", str(tmp_path))
    monkeypatch.setattr(settings, "code_undo_dir", str(tmp_path.parent / (tmp_path.name + "-undo")))
    tools._reads.clear()
    (tmp_path / "a.py").write_text(PY)
    (tmp_path / "b.ts").write_text(TS)
    return tmp_path


def ctx(n=1):
    return SimpleNamespace(session=SimpleNamespace(id=n))


def run(tool_fn, **args):
    return asyncio.run(tool_fn(args, ctx()))


def test_paths_stay_inside_the_workspace_and_out_of_secrets(ws):
    assert codekit.guard("a.py") == ws / "a.py"
    assert codekit.guard(str(ws / "a.py")) == ws / "a.py"
    for bad in ("../x.py", "/etc/passwd", ".ssh/id_ed25519", "sub/.git/config", ".env", "app/.env.local", "id_rsa"):
        with pytest.raises(CodeError):
            codekit.guard(bad)


def test_python_symbols_and_qualified_lookup():
    p = Path("a.py")
    syms = {s.name: (s.start, s.end) for s in codekit.symbols(p, PY)}
    assert syms["A"] == (4, 10) and syms["A.f"] == (6, 7) or syms["A.f"][0] == 5  # decorator line included
    assert codekit.find_symbol(p, PY, "A.g").start == 9
    assert codekit.find_symbol(p, PY, "g").name == "A.g"  # unique suffix
    with pytest.raises(CodeError, match="Symbols:"):
        codekit.find_symbol(p, PY, "missing")


def test_replace_a_method_by_symbol():
    new = codekit.apply_edits(Path("a.py"), PY, [{"symbol": "A.g", "new": "    def g(self):\n        return 22\n"}])
    assert "return 22" in new and "return 2\n" not in new.replace("return 22", "") and "def top" in new


def test_decorated_function_is_replaced_with_its_decorator():
    new = codekit.apply_edits(Path("a.py"), PY, [{"symbol": "A.f", "new": "    def f(x):\n        return 0\n"}])
    assert "staticmethod" not in new and "return 0" in new


def test_brace_languages_ignore_braces_inside_strings():
    syms = {s.name: (s.start, s.end) for s in codekit.symbols(Path("b.ts"), TS)}
    assert syms["foo"] == (1, 4) and syms["bar"] == (6, 8) and syms["K"] == (10, 14) and syms["go"] == (11, 13)


def test_text_anchor_exact_then_ignoring_indentation_and_never_ambiguous():
    new = codekit.apply_edits(Path("a.py"), PY, [{"text": "return 3", "new": "return 33"}])
    assert "return 33" in new and "return 2" in new  # only the exact characters changed
    new = codekit.apply_edits(
        Path("a.py"), PY, [{"text": "def g(self):\nreturn 2", "new": "    def g(self):\n        return 9\n"}]
    )
    assert "return 9" in new  # matched although the snippet had no indentation
    with pytest.raises(CodeError, match="matches 3 places"):
        codekit.apply_edits(Path("a.py"), PY, [{"text": "return", "new": "x"}])
    with pytest.raises(CodeError, match="not found"):
        codekit.apply_edits(Path("a.py"), PY, [{"text": "nope nope", "new": "x"}])


def test_line_ops_insert_delete_and_several_edits_at_once():
    edits = [
        {"lines": [1, 1], "op": "insert_after", "new": "import sys"},  # newline added for whole-line spans
        {"symbol": "top", "op": "delete"},
        {"text": "return x + 1", "new": "return x + 100"},
    ]
    new = codekit.apply_edits(Path("a.py"), PY, edits)
    assert new.startswith("import os\nimport sys\n") and "def top" not in new and "x + 100" in new


def test_overlapping_edits_and_bad_requests_are_refused():
    with pytest.raises(CodeError, match="overlap"):
        codekit.apply_edits(
            Path("a.py"),
            PY,
            [{"symbol": "A", "new": "class A:\n    pass\n"}, {"symbol": "A.g", "new": "def g(self):\n    pass\n"}],
        )
    with pytest.raises(CodeError, match="outside the file"):
        codekit.apply_edits(Path("a.py"), PY, [{"lines": [1, 99], "new": "x"}])
    with pytest.raises(CodeError, match="needs 'new'"):
        codekit.apply_edits(Path("a.py"), PY, [{"lines": [1, 1]}])
    with pytest.raises(CodeError, match="anchor"):
        codekit.apply_edits(Path("a.py"), PY, [{"new": "x"}])


def test_read_before_write_and_stale_reads_are_refused(ws):
    edit = {"path": "a.py", "edits": [{"symbol": "top", "new": "def top():\n    return 4\n"}]}
    r = run(tools.code_patch, **edit)
    assert not r.ok and "Read a.py first" in r.text and (ws / "a.py").read_text() == PY
    assert run(tools.code_read, path="a.py").ok
    (ws / "a.py").write_text(PY + "# changed elsewhere\n")  # something else touched it
    r = run(tools.code_patch, **edit)
    assert not r.ok and "changed on disk" in r.text


def test_patch_returns_a_diff_and_undo_restores_the_file(ws):
    run(tools.code_read, path="a.py")
    r = run(tools.code_patch, path="a.py", edits=[{"symbol": "top", "new": "def top():\n    return 4\n"}])
    assert r.ok and "+    return 4" in r.diff and "-    return 3" in r.diff and "(+1 −1)" in r.summary
    assert (ws / "a.py").read_text().endswith("return 4\n")
    # a second patch needs no re-read: our own write is remembered
    assert run(tools.code_patch, path="a.py", edits=[{"text": "return 4", "new": "return 5"}]).ok
    assert "everything" not in run(tools.code_diff, path="a.py").text
    assert "+    return 5" in run(tools.code_diff, path="a.py").diff
    assert run(tools.code_undo, path="a.py").ok and (ws / "a.py").read_text().endswith("return 4\n")
    assert run(tools.code_undo, path="a.py").ok and (ws / "a.py").read_text() == PY
    assert not run(tools.code_undo, path="a.py").ok  # nothing left


def test_undo_refuses_when_the_file_changed_behind_its_back(ws):
    run(tools.code_read, path="a.py")
    run(tools.code_patch, path="a.py", edits=[{"symbol": "top", "new": "def top():\n    return 4\n"}])
    (ws / "a.py").write_text("something else entirely\n")
    r = run(tools.code_undo, path="a.py")
    assert not r.ok and "changed since" in r.text and (ws / "a.py").read_text() == "something else entirely\n"


def test_code_that_would_stop_parsing_is_refused_and_nothing_is_written(ws):
    run(tools.code_read, path="a.py")
    r = run(tools.code_patch, path="a.py", edits=[{"symbol": "top", "new": "def top(:\n    return\n"}])
    assert not r.ok and "Python syntax error" in r.text and (ws / "a.py").read_text() == PY
    forced = run(tools.code_patch, path="a.py", allow_broken=True, edits=[{"symbol": "top", "new": "def top(:\n"}])
    assert forced.ok  # an explicit choice
    (ws / "c.json").write_text('{"a": 1}')
    run(tools.code_read, path="c.json")
    assert not run(tools.code_patch, path="c.json", edits=[{"text": '"a": 1', "new": '"a": '}]).ok


def test_an_already_broken_file_can_still_be_fixed(ws):
    (ws / "bad.py").write_text("def f(:\n    pass\n")
    run(tools.code_read, path="bad.py")
    assert run(tools.code_patch, path="bad.py", edits=[{"lines": [1, 2], "new": "def f():\n    pass\n"}]).ok


def test_write_makes_new_files_but_will_not_clobber(ws):
    r = run(tools.code_write, path="pkg/new.py", content="x = 1\n")
    assert r.ok and (ws / "pkg" / "new.py").read_text() == "x = 1\n"
    assert not run(tools.code_write, path="pkg/new.py", content="x = 2\n").ok
    tools._reads.clear()  # a fresh chat has not read it
    (tools._undo_dir(1) / "reads.json").unlink(missing_ok=True)  # nor is there a persisted receipt
    assert not run(tools.code_write, path="pkg/new.py", content="x = 2\n", overwrite=True).ok  # not read yet
    run(tools.code_read, path="pkg/new.py")
    assert run(tools.code_write, path="pkg/new.py", content="x = 2\n", overwrite=True).ok
    assert not run(tools.code_write, path="bad.py", content="def (:\n").ok
    assert run(tools.code_undo, path="pkg/new.py").ok and (ws / "pkg" / "new.py").read_text() == "x = 1\n"
    assert (
        run(tools.code_undo, path="pkg/new.py").ok and not (ws / "pkg" / "new.py").exists()
    )  # created by us: undo removes it


def test_read_windows_outline_and_search(ws):
    big = "\n".join(f"line {i}" for i in range(1, 1001))
    (ws / "big.txt").write_text(big)
    first = run(tools.code_read, path="big.txt")
    assert "line 400" in first.text and "line 401" not in first.text and "showing lines 1-400 of 1000" in first.text
    assert "line 500" in run(tools.code_read, path="big.txt", start=500, end=501).text
    out = run(tools.code_read, path="a.py", outline=True).text
    assert "class A" in out and "function A.g" in out and "function top" in out
    (ws / "node_modules").mkdir()
    (ws / "node_modules" / "x.js").write_text("return 3\n")
    found = run(tools.code_search, pattern=r"return \d", glob="*.py").text
    assert "a.py:10:return 2" in found and "node_modules" not in found
    assert run(tools.code_search, pattern="zzzz").text == "No matches."
    assert not run(tools.code_search, pattern="(").ok


def test_binary_and_huge_files_and_protected_paths_are_refused(ws):
    (ws / "bin.dat").write_bytes(b"\x00\x01\x02")
    assert not run(tools.code_read, path="bin.dat").ok
    assert not run(tools.code_read, path="../outside.txt").ok
    (ws / ".env").write_text("SECRET=1")
    assert not run(tools.code_read, path=".env").ok


def test_approval_cards_show_the_diff_before_anything_happens(ws):
    desc = asyncio.run(
        tools._describe_patch(
            {"path": "a.py", "edits": [{"symbol": "top", "new": "def top():\n    return 4\n"}]}, ctx()
        )
    )
    assert "+    return 4" in desc and (ws / "a.py").read_text() == PY
    bad = asyncio.run(tools._describe_patch({"path": "a.py", "edits": [{"symbol": "ghost", "new": "x"}]}, ctx()))
    assert "No symbol" in bad


def test_code_run_works_inside_the_workspace_only(ws):
    r = run(tools.code_run, command="echo hi && pwd")
    assert r.ok and "hi" in r.text and str(ws) in r.text
    assert not run(tools.code_run, command="pwd", cwd="/").ok


def test_a_symbol_replacement_that_drops_the_signature_is_refused_but_body_edits_keep_it():
    with pytest.raises(CodeError, match="WHOLE definition"):
        codekit.apply_edits(Path("a.py"), PY, [{"symbol": "top", "new": "    return 33\n"}])
    new = codekit.apply_edits(Path("a.py"), PY, [{"symbol": "top", "part": "body", "new": "    return 33\n"}])
    assert "def top():\n    return 33\n" in new and "return 3\n" not in new.replace("return 33", "")
    method = codekit.apply_edits(Path("a.py"), PY, [{"symbol": "A.g", "part": "body", "new": "        return 'x'\n"}])
    assert "    def g(self):\n        return 'x'\n" in method
    ts = codekit.apply_edits(Path("b.ts"), TS, [{"symbol": "foo", "part": "body", "new": "  return 42;\n"}])
    assert ts.startswith("export function foo(a) {\n  return 42;\n}\n")
    with pytest.raises(CodeError, match="WHOLE definition"):
        codekit.apply_edits(Path("b.ts"), TS, [{"symbol": "foo", "new": "return 1;\n"}])
    assert "function foo(b)" in codekit.apply_edits(
        Path("b.ts"), TS, [{"symbol": "foo", "new": "function foo(b) {\n}\n"}]
    )
    assert codekit.apply_edits(Path("a.py"), PY, [{"symbol": "top", "op": "delete"}]).count("def top") == 0


def test_the_dashboard_lists_packs_and_undoes_an_edit_for_the_owner(ws):
    from fastapi.testclient import TestClient
    from sqlmodel import Session

    from app.foundation.db import engine
    from app.foundation.models import AgentMessage, AgentSession
    from app.main import app

    with Session(engine) as s:
        chat = AgentSession(title="undo-api")
        s.add(chat)
        s.commit()
        s.refresh(chat)
        sid = chat.id
    try:
        asyncio.run(tools.code_read({"path": "a.py"}, ctx(sid)))
        asyncio.run(
            tools.code_patch(
                {"path": "a.py", "edits": [{"symbol": "top", "part": "body", "new": "    return 4\n"}]}, ctx(sid)
            )
        )
        assert "return 4" in (ws / "a.py").read_text()
        with TestClient(app) as client:
            packs = {p["name"]: p for p in client.get("/api/v1/agent/packs").json()["data"]}
            assert packs["code"]["tools"][:2] == ["code_list", "code_read"]
            assert set(packs["web"]["open_in"]) == {"assistant", "worker"}
            assert {"assistant", "worker"} <= set(packs["code"]["profiles"]) and packs["ssh"]["source"] == "builtin"
            r = client.post(f"/api/v1/agent/sessions/{sid}/undo", json={"path": "a.py"})
            assert r.status_code == 200 and "-    return 4" in r.json()["data"]["diff"]
            assert (ws / "a.py").read_text() == PY
            again = client.post(f"/api/v1/agent/sessions/{sid}/undo", json={"path": "a.py"})
            assert again.status_code == 409 and "Nothing to undo" in again.text
            assert client.post("/api/v1/agent/sessions/99999999/undo", json={"path": "a.py"}).status_code == 404
    finally:
        with Session(engine) as s:
            for m in s.exec(select(AgentMessage).where(AgentMessage.session_id == sid)).all():
                s.delete(m)
            s.flush()
            s.delete(s.get(AgentSession, sid))
            s.commit()


def test_a_unified_diff_applies_even_with_wrong_line_numbers_and_indentation():
    diff = "--- a/a.py\n+++ b/a.py\n@@ -99,3 +99,3 @@\n def top():\n-    return 3\n+    return 30\n"
    assert "return 30" in codekit.apply_unified(PY, diff)
    drift = "@@ -1,2 @@\n def top():\n-return 3\n+    return 31\n"  # context written without indentation
    assert "return 31" in codekit.apply_unified(PY, drift)
    two = "@@ -1 @@\n import os\n+import sys\n@@ -7 @@\n         return x + 1\n-\n+        # note\n"
    out = codekit.apply_unified(PY, two)
    assert out.startswith("import os\nimport sys\n") and "# note" in out and out.endswith("return 3\n")
    with pytest.raises(CodeError, match="does not match"):
        codekit.apply_unified(PY, "@@ -1 @@\n nothing like this\n-x\n+y\n")
    with pytest.raises(CodeError, match="no @@ hunks"):
        codekit.apply_unified(PY, "just words")


def test_code_patch_accepts_a_diff_instead_of_edits(ws):
    run(tools.code_read, path="a.py")
    r = run(tools.code_patch, path="a.py", diff="@@ -12,2 +12,2 @@\n def top():\n-    return 3\n+    return 7\n")
    assert r.ok and "+    return 7" in r.diff and (ws / "a.py").read_text().endswith("return 7\n")
    assert not run(tools.code_patch, path="a.py").ok  # neither edits nor diff
    bad = run(tools.code_patch, path="a.py", diff="@@ -1 @@\n def top(:\n+x\n")
    assert not bad.ok


def test_the_activity_endpoint_lists_a_chats_model_calls_with_totals():
    from fastapi.testclient import TestClient
    from sqlmodel import Session, select

    from app.foundation.db import engine
    from app.foundation.models import AgentSession, Provider, UsageEvent
    from app.main import app

    with Session(engine) as s:
        chat = AgentSession(title="activity-api")
        prov = Provider(name="act-prov", base_url="https://a.test/v1", api_key_enc="x")
        s.add(chat)
        s.add(prov)
        s.commit()
        s.refresh(chat)
        s.refresh(prov)
        cid, pid = chat.id, prov.id
        s.add(
            UsageEvent(
                session_id=cid, provider_id=pid, model="m1", prompt_tokens=1000, completion_tokens=200, latency_ms=1500
            )
        )
        s.add(
            UsageEvent(
                session_id=cid,
                provider_id=pid,
                model="m2",
                prompt_tokens=500,
                completion_tokens=50,
                latency_ms=700,
                estimated=True,
            )
        )
        s.commit()
    try:
        with TestClient(app) as client:
            data = client.get(f"/api/v1/agent/sessions/{cid}/activity").json()["data"]
            assert [c["model"] for c in data["calls"]] == ["m1", "m2"] and data["calls"][0]["provider"] == "act-prov"
            assert data["calls"][1]["estimated"] is True
            assert data["totals"] == {"calls": 2, "prompt_tokens": 1500, "cached_prompt_tokens": 0, "completion_tokens": 250, "latency_ms": 2200}
            assert client.get("/api/v1/agent/sessions/99999999/activity").status_code == 404
    finally:
        with Session(engine) as s:
            for u in s.exec(select(UsageEvent).where(UsageEvent.session_id == cid)).all():
                s.delete(u)
            s.flush()
            s.delete(s.get(AgentSession, cid))
            s.delete(s.get(Provider, pid))
            s.commit()


def test_code_run_refuses_shell_exploration_and_points_at_the_code_tools(ws):
    for command in ("ls", "cat a.py", "find . -name '*.py'", "ls | head", "grep -r x ."):
        r = run(tools.code_run, command=command)
        assert not r.ok and "code_search" in r.text and "code_read" in r.text
    # Real work still runs: checks, git, and commands that write rather than browse.
    for command in ("python -m pytest -q", "git status", "cat a.py > copy.py"):
        r = run(tools.code_run, command=command)
        assert "code_search" not in r.text


def test_insert_after_a_text_anchor_lands_on_the_next_line():
    text = "from a import x\nfrom b import y\n"
    out = codekit.apply_edits(
        Path("a.py"), text, [{"text": "from a import x", "op": "insert_after", "new": "from c import z"}]
    )
    assert out == "from a import x\nfrom c import z\nfrom b import y\n"


def test_insert_before_a_text_anchor_lands_on_its_own_line():
    text = "from a import x\nfrom b import y\n"
    out = codekit.apply_edits(
        Path("a.py"), text, [{"text": "from b import y", "op": "insert_before", "new": "from c import z"}]
    )
    assert out == "from a import x\nfrom c import z\nfrom b import y\n"


def test_insert_after_the_last_line_without_a_final_newline():
    out = codekit.apply_edits(
        Path("a.py"), "from a import x", [{"text": "from a import x", "op": "insert_after", "new": "from c import z"}]
    )
    assert out == "from a import x\nfrom c import z\n"


def test_a_read_receipt_survives_a_backend_restart(ws):
    assert run(tools.code_read, path="a.py").ok
    tools._reads.clear()  # what a process restart does to the in-memory cache
    r = run(tools.code_patch, path="a.py", edits=[{"symbol": "top", "new": "def top():\n    return 4\n"}])
    assert r.ok and "return 4" in (ws / "a.py").read_text()


def test_code_run_refuses_shell_file_writes(ws):
    for command in ("sed -i 's/a/b/' a.py", "cat > x.py <<'EOF'", "echo hi > x.py"):
        r = run(tools.code_run, command=command)
        assert not r.ok and "code_patch" in r.text
    assert "code_patch" not in run(tools.code_run, command="python -m pytest -q 2>&1").text


def test_secret_files_are_unreadable_and_unsearchable(ws):
    (ws / ".secret.key").write_text("TOPSECRET\n")
    (ws / "deploy.pem").write_text("TOPSECRET\n")
    outside = ws.parent / (ws.name + "-outside")
    outside.mkdir()
    (outside / "notes.txt").write_text("TOPSECRET\n")
    (ws / "link.txt").symlink_to(outside / "notes.txt")
    assert not run(tools.code_read, path=".secret.key").ok
    found = run(tools.code_search, pattern="TOPSECRET")
    assert "TOPSECRET" not in found.text


def test_one_read_of_several_files_lets_each_be_edited(ws):
    """Reading in one call must count as reading each file: the edit rule (read before you change) still applies."""
    out = asyncio.run(tools.code_read({"paths": ["a.py", "b.ts", "../outside.py"]}, ctx()))
    assert "a.py (" in out.text and "b.ts (" in out.text and "../outside.py:" in out.text  # the bad path says why
    assert out.ok and "2 files" in out.summary
    edit = asyncio.run(tools.code_patch({"path": "b.ts", "edits": [{"op": "replace", "old": "return 1;", "new": "return 2;"}]}, ctx()))
    assert edit.ok, edit.text
    assert not asyncio.run(tools.code_read({"paths": [f"f{i}.py" for i in range(9)]}, ctx())).ok  # at most 8


def test_relative_paths_read_from_the_project_not_the_whole_workspace(ws):
    """The SWE rerun: after listing a project, the model asked for shop/cart.py, which resolved against the Desktop."""
    (ws / "proj" / "shop").mkdir(parents=True)
    (ws / "proj" / "shop" / "cart.py").write_text("x = 1\n")
    (ws / "proj" / "pyproject.toml").write_text("")
    by_folder = asyncio.run(tools.code_read({"path": str(ws / "proj"), "paths": ["shop/cart.py"]}, ctx(2)))
    assert by_folder.ok and "x = 1" in by_folder.text
    asyncio.run(tools.code_list({"path": str(ws / "proj")}, ctx(3)))
    after_list = asyncio.run(tools.code_read({"paths": ["shop/cart.py", "pyproject.toml"]}, ctx(3)))
    assert after_list.ok and "2 files" in after_list.summary


def test_an_edit_that_runs_a_check_is_as_risky_as_the_check_and_says_so(ws):
    """then_run makes one call of an edit and its test run. It must ask wherever code_run would, and the approval card
    must show the command, not only the diff."""
    from app.agent.registry import TOOLS
    from app.agent.types import ACT, DANGER

    asyncio.run(tools.code_read({"path": "a.py"}, ctx()))
    plain = {"path": "a.py", "edits": [{"op": "replace", "old": "return 3", "new": "return 4"}]}
    checked = {**plain, "then_run": "python3 -c 'import a; print(a.top())'"}
    assert asyncio.run(TOOLS["code_patch"].risk_of(plain, ctx())) == ACT
    assert asyncio.run(TOOLS["code_patch"].risk_of(checked, ctx())) == DANGER
    assert "Then run" in asyncio.run(TOOLS["code_patch"].describe(checked, ctx()))
    out = asyncio.run(tools.code_patch(checked, ctx()))
    assert out.ok and "check passed" in out.summary and "4" in out.text.split("Then ran")[1]


def test_old_with_the_indentation_off_still_patches_and_keeps_the_files_indentation(ws):
    """Replay of chat 16: ten patches in a row failed because the copied lines had two extra spaces."""
    (ws / "v.tsx").write_text("export function V() {\n  return (\n    <div>\n      <span>a</span>\n    </div>\n  );\n}\n")
    asyncio.run(tools.code_read({"path": "v.tsx"}, ctx()))
    deeper = {"op": "replace", "old": "        <span>a</span>\n      </div>", "new": "        <b>a</b>\n      </div>"}
    out = asyncio.run(tools.code_patch({"path": "v.tsx", "edits": [deeper]}, ctx()))
    assert out.ok, out.text
    assert "      <b>a</b>\n    </div>\n" in (ws / "v.tsx").read_text()  # at the file's own indentation
    asyncio.run(tools.code_read({"path": "v.tsx"}, ctx()))
    missing = asyncio.run(tools.code_patch({"path": "v.tsx", "edits": [{"op": "replace", "old": "  <b>c</b>", "new": "x"}]}, ctx()))
    assert not missing.ok and "Closest in the file: line 4" in missing.text
