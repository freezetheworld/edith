"""Worktrees: create → commit at the end → diff → merge, and the refusals that keep the main checkout safe."""

import asyncio
import subprocess
from pathlib import Path

import pytest

from app.features.orchestra import worktree
from app.foundation.config import settings


def git(cwd, *args):
    return subprocess.run(
        ["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "orchestra_worktrees", str(tmp_path / "worktrees"))
    path = tmp_path / "project"
    path.mkdir()
    git(path, "init", "-b", "main")
    git(path, "config", "user.name", "Owner")
    git(path, "config", "user.email", "owner@example.com")
    (path / "README.md").write_text("base\n")
    git(path, "add", "-A")
    git(path, "commit", "-m", "base")
    return path


def test_a_new_worktree_starts_warm_with_a_hardlinked_node_modules(repo, tmp_path):
    # docs/34: a nested, gitignored node_modules in the base checkout is hardlink-cloned into the worktree, so the builder
    # starts warm. Hardlinks (same inode) mean no disk copy; replace-on-write keeps the two isolated afterwards.
    (repo / ".gitignore").write_text("node_modules/\n")
    dep = repo / "mobile" / "node_modules" / "left-pad"
    dep.mkdir(parents=True)
    (dep / "index.js").write_text("module.exports = () => {}\n")

    path, _, _ = asyncio.run(worktree.create(repo, "main", "m1-EM-5", "edith/EM-5"))
    warmed = path / "mobile" / "node_modules" / "left-pad" / "index.js"
    assert warmed.exists()  # present without a fresh install
    assert warmed.stat().st_ino == (dep / "index.js").stat().st_ino  # hardlinked, not copied

    # Disabling it (empty names) leaves a new worktree cold, so the switch is real.
    import app.foundation.config as cfg

    object.__setattr__(cfg.settings, "orchestra_warm_dir_names", "")
    try:
        cold, _, _ = asyncio.run(worktree.create(repo, "main", "m1-EM-6", "edith/EM-6"))
    finally:
        object.__setattr__(cfg.settings, "orchestra_warm_dir_names", "node_modules,.venv")
    assert not (cold / "mobile" / "node_modules").exists()


def test_a_worktree_commits_its_work_merges_into_a_clean_checkout_and_refuses_a_dirty_one(repo, tmp_path):
    path, branch, base = asyncio.run(worktree.create(repo, "main", "m3-t1", "edith/SAN-1"))
    assert branch == "edith/SAN-1" and git(repo, "rev-parse", "main") == base
    assert path.is_relative_to(Path(settings.orchestra_worktrees).resolve()) and not path.is_relative_to(repo)

    (path / "hello.py").write_text("print('hi')\n")
    # What happened on ARC-4: the agent's scratch files and bytecode were committed with its work. Only owned files go in;
    # the rest stays in the worktree, named, never lost.
    (path / "_scratch").mkdir()
    (path / "_scratch" / "try.c").write_text("int main(){}\n")
    (path / "notes.txt").write_text("mine, not the ticket's\n")
    commit, left_out = asyncio.run(worktree.finalize(path, "EDITH task t1: hello", ["*.py"]))
    assert commit and git(path, "log", "-1", "--format=%s") == "EDITH task t1: hello"
    assert git(path, "show", "--name-only", "--format=", "HEAD").split() == ["hello.py"]
    assert sorted(left_out) == ["_scratch/try.c", "notes.txt"] and (path / "notes.txt").exists()
    assert asyncio.run(worktree.finalize(path, "again", ["*.py"]))[0] == ""  # nothing owned left: no empty commit

    shown = asyncio.run(worktree.diff(repo, base, branch))
    assert "hello.py" in shown["stat"] and "+print('hi')" in shown["patch"]

    (repo / "README.md").write_text("dirty\n")
    refused = asyncio.run(worktree.merge(repo, "main", branch, "Merge EDITH SAN-1: Add hello"))
    assert refused["merged"] is False and "uncommitted" in refused["reason"] and not (repo / "hello.py").exists()
    git(repo, "checkout", "--", "README.md")

    merged = asyncio.run(worktree.merge(repo, "main", branch, "Merge EDITH SAN-1: Add hello"))
    assert merged["merged"] is True and merged["commit"]
    assert (repo / "hello.py").read_text() == "print('hi')\n"
    assert git(repo, "log", "-1", "--format=%s").startswith("Merge EDITH SAN-1:")

    kept = asyncio.run(worktree.cleanup(repo, path))
    assert not path.exists() and git(repo, "rev-parse", "--verify", branch)  # the branch stays
    assert (kept / "notes.txt").read_text() == "mine, not the ticket's\n"  # left-out files outlive the worktree

    plain = tmp_path / "not-a-repo"
    plain.mkdir()
    with pytest.raises(worktree.WorktreeError, match="not a git repo"):
        asyncio.run(worktree.create(plain, "main", "m3-t2"))


def test_a_conflicting_merge_is_aborted_and_names_the_files(repo):
    path, branch, _ = asyncio.run(worktree.create(repo, "main", "m3-t2", "edith/SAN-2"))
    (path / "README.md").write_text("branch\n")
    asyncio.run(worktree.finalize(path, "branch edit"))  # nothing owned: everything but junk
    (repo / "README.md").write_text("main\n")
    git(repo, "commit", "-am", "main edit")

    out = asyncio.run(worktree.merge(repo, "main", branch, "Merge EDITH SAN-2: Edit readme"))
    assert out["merged"] is False and out["conflicts"] == ["README.md"] and "README.md" in out["reason"]
    assert (repo / "README.md").read_text() == "main\n" and git(repo, "status", "--porcelain") == ""
