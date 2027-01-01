"""selfedit: staged, owner-approved self-edits. A proposal is a diff that is not
written until approval; apply mirrors code_patch's snapshot + atomic write."""

import asyncio

import pytest

from app.features.selfedit import store as store_mod
from app.features.selfedit import tools
from app.foundation.config import settings

NEW = "# v2\nprint('hi')\n"


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "code_root", str(tmp_path))
    monkeypatch.setattr(settings, "code_undo_dir", str(tmp_path.parent / (tmp_path.name + "-undo")))
    store_mod.store._proposals.clear()
    (tmp_path / "scratch.py").write_text("# v1\nprint('old')\n")
    return tmp_path


def ctx(n=1):
    from types import SimpleNamespace
    return SimpleNamespace(session=SimpleNamespace(id=n))


def run(tool_fn, **args):
    return asyncio.run(tool_fn(args, ctx()))


def test_propose_renders_diff_and_writes_nothing(ws):
    r = run(
        tools.self_edit_propose,
        path="scratch.py",
        edits=[{"op": "replace", "text": "# v1", "new": "# v2"},
              {"op": "replace", "text": "print('old')", "new": "print('hi')"}],
    )
    assert r.ok
    assert "+" in r.diff and "-" in r.diff
    # nothing written yet
    assert (ws / "scratch.py").read_text() == "# v1\nprint('old')\n"


def test_propose_with_anchors(ws):
    r = run(
        tools.self_edit_propose,
        path="scratch.py",
        edits=[{"op": "replace", "text": "# v1", "new": "# v2"}],
    )
    assert r.ok and "+" in r.diff


def test_apply_writes_after_stage(ws):
    r = run(
        tools.self_edit_propose,
        path="scratch.py",
        edits=[{"op": "replace", "text": "# v1", "new": "# v2"},
              {"op": "replace", "text": "print('old')", "new": "print('hi')"}],
    )
    pid = r.summary.split("proposal ")[-1].rstrip(")")
    a = run(tools.self_edit_apply, proposal_id=pid)
    assert a.ok
    assert (ws / "scratch.py").read_text() == NEW
    assert store_mod.store.get(pid).status == "applied"


def test_apply_rejects_unknown_and_wrong_session(ws):
    r = run(tools.self_edit_apply, proposal_id="nope")
    assert not r.ok
    r2 = run(tools.self_edit_propose, path="scratch.py", diff="@@\n-# v1\n+# v9\n")
    pid = r2.summary.split("proposal ")[-1].rstrip(")")
    # different session must fail
    import asyncio as aio
    got = aio.run(tools.self_edit_apply({"proposal_id": pid}, ctx(999)))
    assert not got.ok


def test_propose_returns_not_ok_for_bad_path(ws):
    r = run(tools.self_edit_propose, path="/etc/passwd", diff="@@\n")
    assert not r.ok


def test_safety_files_are_refused_from_any_workspace_root(monkeypatch, tmp_path):
    # Bug seen live: the blocklist compared paths relative to the workspace (~/Desktop), so it never matched.
    from app.features.code import codekit
    from app.features.code import tools as code_tools

    monkeypatch.setattr(settings, "code_root", str(codekit.BACKEND.parents[1]))
    monkeypatch.setattr(settings, "code_undo_dir", str(tmp_path / "undo"))
    gate = codekit.BACKEND / "app/features/safety/decide.py"
    r = run(tools.self_edit_propose, path=str(gate), edits=[{"op": "insert_before", "lines": [1], "new": "#\n"}])
    assert not r.ok and "Refused" in r.text
    r = run(code_tools.code_patch, path=str(gate), edits=[{"op": "insert_before", "lines": [1], "new": "#\n"}])
    assert not r.ok and "Refused" in r.text
