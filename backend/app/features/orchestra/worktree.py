"""Worktrees: one git checkout per writing agent, always outside every repo.

Nothing here runs a shell, pushes, resets a branch, or deletes one except `discard` — which the router only allows after
the owner confirms. The scheduler creates a worktree when an attempt starts, commits whatever is left when it ends, and
merges only into a clean main checkout.

The branch is a parameter: a crew task gets `edith/m<mission>-t<task>`, a ticket's attempts share `edith/<TICKET-KEY>`
(docs/31 §14.2). Worktrees live under `settings.orchestra_worktrees`, so hot reload never sees an agent's edits.
"""

import asyncio
import hashlib
import logging
import os
import re
import shutil
from fnmatch import fnmatch
from pathlib import Path

from app.foundation.config import settings

log = logging.getLogger(__name__)

DIFF_CAP = 200 * 1024  # bytes of patch kept; the stat is never cut
BRANCH = re.compile(r"^edith/[A-Za-z0-9][A-Za-z0-9._-]*(?:/[A-Za-z0-9._-]+)*$")
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
IDENTITY = ("-c", "user.name=EDITH", "-c", "user.email=edith@sanctuary.local")


class WorktreeError(RuntimeError):
    """A git operation the person can fix; the message says how."""


async def _git(cwd: Path, *args: str) -> tuple[int, str, str]:
    """Run one git command through exec (never a shell). Returns (exit code, stdout, stderr)."""
    proc = await asyncio.create_subprocess_exec(
        "git",
        "-C",
        str(cwd),
        *args,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},  # never wait for a login: there is nobody to type it
    )
    out, err = await proc.communicate()
    return proc.returncode, out.decode(errors="replace").strip(), err.decode(errors="replace").strip()


def _last(text: str) -> str:
    return ((text.strip().splitlines() or ["git failed"])[-1])[:200]


def _repo_path(repo: str | Path) -> Path:
    p = Path(repo).expanduser().resolve()
    if not p.is_dir():
        raise WorktreeError(f"{p} is not a folder that exists.")
    return p


def _folder(repo: Path, name: str) -> Path:
    """<orchestra_worktrees>/<repo>-<8 hex of its full path>/<name>: outside the repo, keyed by repo."""
    base = Path(settings.orchestra_worktrees).expanduser().resolve()
    if base.is_relative_to(repo):
        raise WorktreeError(f"Worktrees must live outside the repo; {base} is inside {repo}.")
    tag = f"{repo.name}-{hashlib.sha1(str(repo).encode()).hexdigest()[:8]}"
    return base / tag / name


def _branch_ok(branch: str) -> bool:
    return (
        bool(BRANCH.match(branch))
        and ".." not in branch
        and not branch.endswith(".")
        and all(part not in ("", ".", "..") for part in branch.split("/"))
    )


async def create(repo: str | Path, base_ref: str, name: str, branch: str = "") -> tuple[Path, str, str]:
    """Add a worktree at <orchestra_worktrees>/<repo>-<hash>/<name> on `branch`, starting from `base_ref`.

    `branch` defaults to `edith/<name>`. Returns (path, branch, base_commit).
    """
    if not NAME.match(name):
        raise WorktreeError(
            f"Worktree name {name!r} must be one folder name of letters, numbers, dots, dashes or underscores."
        )
    branch = (branch or f"edith/{name}").strip()
    if not _branch_ok(branch):
        raise WorktreeError(
            f"Branch {branch!r} must start with 'edith/' and use only letters, numbers, dots, dashes or slashes."
        )
    repo_dir = _repo_path(repo)
    rc, _, _ = await _git(repo_dir, "rev-parse", "--show-toplevel")
    if rc:
        raise WorktreeError("This folder is not a git repo; run git init or use isolation=shared for read-only agents.")
    ref = base_ref or "HEAD"
    rc, out, err = await _git(repo_dir, "rev-parse", "--verify", ref)
    if rc or not out:
        raise WorktreeError(f"{ref!r} is not a commit or branch in {repo_dir}: {_last(err)}")
    base_commit = out.splitlines()[0].strip()
    path = _folder(repo_dir, name)
    if path.exists():
        raise WorktreeError(f"A worktree already exists at {path}; merge or discard that task before starting another.")
    path.parent.mkdir(parents=True, exist_ok=True)
    rc, _, err = await _git(repo_dir, "worktree", "add", "-b", branch, str(path), base_commit)
    if rc:
        raise WorktreeError(f"Could not create branch {branch} at {path}: {_last(err)}")
    await _warm(repo_dir, path)
    return path, branch, base_commit


async def _warm(repo_dir: Path, worktree: Path) -> None:
    """Hardlink-clone the base checkout's heavy, gitignored dependency dirs (node_modules, .venv) into a new worktree so a
    builder starts warm instead of re-installing (docs/34 §2.1). Best-effort: a failure (cross-filesystem, no `cp`) never
    blocks the worktree, it just falls back to a cold install. `cp -al` shares inodes, and npm/pip's replace-on-write
    keeps each worktree isolated, so one builder's changes never reach another's."""
    names = {n.strip() for n in settings.orchestra_warm_dir_names.split(",") if n.strip()}
    if not names:
        return
    found: list[Path] = []
    for root, dirs, _ in os.walk(repo_dir):
        depth = len(Path(root).relative_to(repo_dir).parts)
        hits = [d for d in dirs if d in names]
        for d in hits:
            found.append(Path(root) / d)
        # Never descend into a matched dir, into .git, or past the depth bound.
        dirs[:] = [] if depth >= settings.orchestra_warm_depth else [d for d in dirs if d not in names and d != ".git"]
    for src in found:
        dest = worktree / src.relative_to(repo_dir)
        if dest.exists():
            continue
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            proc = await asyncio.create_subprocess_exec(
                "cp", "-al", str(src), str(dest), stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL
            )
            await proc.wait()
        except Exception:  # noqa: BLE001 — warming is an optimisation; a failure must never block the worktree
            log.debug("warm clone of %s into %s failed", src, dest, exc_info=True)


# Never committed unless a ticket's owns names them: build output and an agent's scratch files.
JUNK = ("*.pyc", "*/__pycache__/*", "__pycache__/*", "*.o", "*.DS_Store", "_scratch/*", "*/_scratch/*", "node_modules/*", "*/node_modules/*")


async def _changed(wt: Path) -> list[str]:
    """Every file the agent changed in its worktree since its last commit: tracked changes (deletions too) and new
    files, as paths from the worktree root. Two path-only listings: nothing to parse that a strip could break."""
    rc, tracked, err = await _git(wt, "diff", "--name-only", "-z", "HEAD")
    if rc:
        raise WorktreeError(f"Could not read the worktree at {wt}: {_last(err)}")
    rc, new, err = await _git(wt, "ls-files", "--others", "--exclude-standard", "-z")
    if rc:
        raise WorktreeError(f"Could not read the worktree at {wt}: {_last(err)}")
    paths = [p for p in (tracked + "\0" + new).split("\0") if p]
    return list(dict.fromkeys(paths))


def keep(path: str, owns: list[str] | tuple[str, ...]) -> bool:
    """Is this changed file part of the attempt's commit? With owns: only what they match. Without: all but junk."""
    if owns:
        return any(fnmatch(path, glob) for glob in owns)
    return not any(fnmatch(path, glob) for glob in JUNK)


async def finalize(path: str | Path, message: str, owns: list[str] | tuple[str, ...] = ()) -> tuple[str, list[str]]:
    """Commit the agent's work in its worktree: only the files its ticket owns (all but junk when it owns nothing).
    Returns (commit id or '', the changed files left out). Left-out files stay in the worktree, uncommitted, so nothing
    is lost, and the attempt's result names them so the lead and the reviewer see what did not go in.

    It runs when an attempt ends whatever its status, so the owned diff is never lost.
    """
    wt = Path(path).expanduser().resolve()
    changed = await _changed(wt)
    chosen = [p for p in changed if keep(p, owns)]
    left_out = [p for p in changed if p not in chosen]
    if not chosen:
        return "", left_out
    rc, _, err = await _git(wt, "--literal-pathspecs", "add", "-A", "--", *chosen)
    if rc:
        raise WorktreeError(f"Could not stage the agent's files in {wt}: {_last(err)}")
    rc, _, err = await _git(wt, *IDENTITY, "commit", "-m", message)
    if rc:
        raise WorktreeError(f"Could not commit the agent's work in {wt}: {_last(err)}")
    rc, out, _ = await _git(wt, "rev-parse", "HEAD")
    return (out.splitlines()[0].strip() if not rc else ""), left_out


async def diff(repo: str | Path, base_commit: str, branch: str) -> dict:
    """What the branch changed since the base commit, as {stat, patch}. The patch is capped at 200 KB."""
    repo_dir = _repo_path(repo)
    rc, stat, err = await _git(repo_dir, "diff", "--stat", f"{base_commit}...{branch}")
    if rc:
        raise WorktreeError(f"Could not diff {branch} against {base_commit}: {_last(err)}")
    rc, patch, err = await _git(repo_dir, "diff", f"{base_commit}...{branch}")
    if rc:
        raise WorktreeError(f"Could not diff {branch} against {base_commit}: {_last(err)}")
    if len(patch.encode()) > DIFF_CAP:
        patch = patch.encode()[:DIFF_CAP].decode(errors="replace") + "\n… diff cut at 200 KB; read the files for the rest."
    return {"stat": stat, "patch": patch}


async def changed_files(repo: str | Path, base_commit: str, branch: str) -> list[str]:
    """The files the branch changed since the base commit, as paths from the repo root."""
    rc, out, err = await _git(_repo_path(repo), "diff", "--name-only", f"{base_commit}...{branch}")
    if rc:
        raise WorktreeError(f"Could not list the files changed on {branch}: {_last(err)}")
    return [line for line in out.splitlines() if line.strip()]


async def current_branch(repo: str | Path) -> str:
    """The branch the main checkout is on now, for a mission's base_ref at its first spawn."""
    rc, out, err = await _git(_repo_path(repo), "rev-parse", "--abbrev-ref", "HEAD")
    if rc:
        raise WorktreeError(f"Could not read the current branch of {repo}: {_last(err)}")
    branch = out.strip()
    if branch == "HEAD":
        raise WorktreeError("The repo is on a detached HEAD; switch to a branch before starting agents.")
    return branch


async def merge(repo: str | Path, base_ref: str, branch: str, message: str) -> dict:
    """Merge `branch` into the main checkout, which must be on `base_ref` and clean.

    `message` is the merge commit's subject (the caller names a task or a ticket). Returns {merged: true, commit} or
    {merged: false, reason, conflicts}. On a conflict the merge is aborted, so the main checkout is exactly as it was.
    Never pushes.
    """
    repo_dir = _repo_path(repo)
    if not _branch_ok(branch):
        raise WorktreeError(f"Refusing to merge {branch!r}: it is not an edith/ branch.")
    rc, _, _ = await _git(repo_dir, "rev-parse", "--verify", branch)
    if rc:
        return {"merged": False, "reason": f"There is no branch {branch}.", "conflicts": []}
    rc, current, err = await _git(repo_dir, "rev-parse", "--abbrev-ref", "HEAD")
    if rc:
        raise WorktreeError(f"Could not read the main checkout's branch: {_last(err)}")
    if current != base_ref:
        return {
            "merged": False,
            "reason": f"The main checkout is on {current or 'a detached HEAD'}, not {base_ref}; switch to {base_ref} first.",
            "conflicts": [],
        }
    rc, dirty, err = await _git(repo_dir, "status", "--porcelain")
    if rc:
        raise WorktreeError(f"Could not read the main checkout: {_last(err)}")
    if dirty:
        return {
            "merged": False,
            "reason": "The main checkout has uncommitted changes; commit or stash them first.",
            "conflicts": [],
        }
    message = message[:200]
    rc, out, err = await _git(repo_dir, "merge", "--no-ff", branch, "-m", message)
    if rc:
        _, conflicting, _ = await _git(repo_dir, "diff", "--name-only", "--diff-filter=U")
        await _git(repo_dir, "merge", "--abort")  # the main checkout must be exactly as it was before the attempt
        files = [line for line in conflicting.splitlines() if line.strip()]
        reason = "The merge conflicts with the main checkout; nothing was merged."
        if files:
            reason += f" Conflicting files: {', '.join(files)}."
        return {"merged": False, "reason": reason, "conflicts": files}
    rc, out, _ = await _git(repo_dir, "rev-parse", "HEAD")
    return {"merged": True, "commit": out.splitlines()[0].strip() if not rc else ""}


async def discard(repo: str | Path, path: str | Path, branch: str) -> None:
    """Delete a worktree and its branch. This loses data, so only the owner's confirmed discard may call it."""
    repo_dir = _repo_path(repo)
    if not _branch_ok(branch):
        raise WorktreeError(f"Refusing to delete {branch!r}: it is not an edith/ branch.")
    if Path(path).expanduser().exists():
        rc, _, err = await _git(repo_dir, "worktree", "remove", "--force", str(Path(path).expanduser()))
        if rc:
            raise WorktreeError(f"Could not remove the worktree at {path}: {_last(err)}")
    await _git(repo_dir, "worktree", "prune")  # the folder may have been deleted by hand
    rc, _, err = await _git(repo_dir, "branch", "-D", branch)
    if rc:
        raise WorktreeError(f"Could not delete branch {branch}: {_last(err)}")


async def cleanup(repo: str | Path, path: str | Path) -> Path | None:
    """After a merge: remove the worktree and keep the branch, so the work stays traceable. Files finalize left out (not
    owned, or junk) are copied first to `<worktree>.left-out/`, so removing the worktree never loses them. Returns that
    folder when something was kept."""
    repo_dir = _repo_path(repo)
    wt = Path(path).expanduser().resolve()
    kept = None
    if wt.exists():
        try:
            leftovers = [p for p in await _changed(wt) if (wt / p).is_file()]
        except WorktreeError:
            leftovers = []
        if leftovers:
            kept = wt.with_name(f"{wt.name}.left-out")
            for rel in leftovers:
                target = kept / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(wt / rel, target)
    # --force only after the leftovers are copied: finalize already committed every owned file.
    rc, _, err = await _git(repo_dir, "worktree", "remove", *(["--force"] if kept else []), str(wt))
    if rc:
        raise WorktreeError(f"Could not remove the worktree at {path}: {_last(err)}")
    return kept
