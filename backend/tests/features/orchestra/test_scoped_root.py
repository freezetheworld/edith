"""Rule 6: a child working in a worktree cannot read or write the main checkout through the code tools."""

import asyncio
from types import SimpleNamespace

from app.agent.types import RUNNING_CHAT
from app.features.code import codekit, tools, workspace
from app.foundation.config import settings


def test_a_scoped_child_cannot_read_or_write_outside_its_worktree(tmp_path, monkeypatch):
    main, wt = tmp_path / "main", tmp_path / "worktree"
    main.mkdir()
    wt.mkdir()
    (main / "owner.txt").write_text("owner only\n")
    monkeypatch.setattr(workspace, "TASK_ROOTS", {7: wt.resolve()})
    monkeypatch.setattr(settings, "code_undo_dir", str(tmp_path / "undo"))
    ctx = SimpleNamespace(session=SimpleNamespace(id=7))

    with workspace.scoped(wt):
        assert codekit.root() == wt.resolve()
        assert codekit.guard("new.py") == wt.resolve() / "new.py"

        inside = asyncio.run(tools.code_write({"path": "new.py", "content": "print('hi')\n"}, ctx))
        assert inside.ok and (wt / "new.py").exists()

        write = asyncio.run(tools.code_write({"path": str(main / "evil.py"), "content": "x\n"}, ctx))
        read = asyncio.run(tools.code_read({"path": str(main / "owner.txt")}, ctx))
        assert not write.ok and not read.ok
        assert "outside the workspace" in write.text and "outside the workspace" in read.text

    assert not (main / "evil.py").exists()
    assert codekit.root(7) == wt.resolve()  # no scope: the session's own root still applies
    assert codekit.root() != wt.resolve()  # and the global workspace is untouched


def test_a_turn_started_later_finds_its_worktree_from_the_running_chat(tmp_path, monkeypatch):
    """A message or a resume runs on the runner's queue worker, outside scoped(): the running-chat var must find it."""
    main, wt = tmp_path / "main", tmp_path / "worktree"
    main.mkdir()
    wt.mkdir()
    monkeypatch.setattr(workspace, "TASK_ROOTS", {9: wt.resolve()})
    monkeypatch.setattr(settings, "code_undo_dir", str(tmp_path / "undo"))
    ctx = SimpleNamespace(session=SimpleNamespace(id=9))
    token = RUNNING_CHAT.set(9)  # what runner._run_with_goal sets for every run, queued ones included
    try:
        assert codekit.root() == wt.resolve()

        inside = asyncio.run(tools.code_write({"path": "later.py", "content": "print('later')\n"}, ctx))
        assert inside.ok and (wt / "later.py").exists()

        write = asyncio.run(tools.code_write({"path": str(main / "evil.py"), "content": "x\n"}, ctx))
        assert not write.ok and "outside the workspace" in write.text and not (main / "evil.py").exists()
    finally:
        RUNNING_CHAT.reset(token)
