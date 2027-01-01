"""The Changes panel's fold: one entry per file, the latest diff, and only calls that really changed something."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from app.features.code import changes

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def message(i, name, path, diff="", content="", status="ok", chat=1, seconds=0):
    return SimpleNamespace(
        id=i,
        kind="tool",
        session_id=chat,
        content=content,
        data={"name": name, "status": status, "args": {"path": path}, "diff": diff},
        created_at=T0 + timedelta(seconds=seconds),
    )


def test_one_entry_per_file_with_the_latest_diff_and_every_edit_counted():
    rows = [
        message(1, "code_write", "/w/a.py", "--- a\n+++ b\n+hello\n", "Created a.py (1 lines).", seconds=1),
        message(2, "code_patch", "/w/a.py", "--- a\n+++ b\n-hello\n+bye\n+more\n", "Edited a.py (+2 −1)", seconds=2),
        message(3, "code_patch", "/w/b.py", "--- a\n+++ b\n+x\n", "Edited b.py (+1 −0)", seconds=3),
        message(4, "code_patch", "/w/b.py", "ignored", "Edited b.py", status="denied", seconds=4),
    ]
    out = changes.of(rows)
    assert [c["path"] for c in out] == ["/w/b.py", "/w/a.py"]
    a = next(c for c in out if c["path"] == "/w/a.py")
    assert a["kind"] == "modified" and a["edits"] == 2
    assert (a["additions"], a["removals"]) == (2, 1)
    assert a["message_id"] == 2 and a["session_id"] == 1
    assert next(c for c in out if c["path"] == "/w/b.py")["edits"] == 1


def test_an_undo_is_the_files_latest_state_and_error_calls_are_not_listed():
    rows = [
        message(1, "code_patch", "/w/a.py", "-old\n+new\n", "Edited a.py", seconds=1),
        message(2, "code_undo", "/w/a.py", "-new\n+old\n", "Undid the last change to /w/a.py.", seconds=2),
        message(3, "code_patch", "/w/a.py", "", "Edited a.py", status="error", seconds=3),
    ]
    out = changes.of(rows)
    assert len(out) == 1
    assert out[0]["kind"] == "undone" and out[0]["edits"] == 2
    assert out[0]["diff"] == "-new\n+old\n"


def test_a_crew_chat_is_attributed_to_its_own_session():
    rows = [
        message(1, "code_patch", "/w/a.py", "+x\n", "Edited a.py", chat=1),
        message(2, "code_patch", "/w/b.py", "+y\n", "Edited b.py", chat=2),
    ]
    out = {c["path"]: c for c in changes.of(rows)}
    assert out["/w/a.py"]["session_id"] == 1 and out["/w/b.py"]["session_id"] == 2


def test_a_self_edit_apply_is_a_change_too():
    row = message(9, "self_edit_apply", "/w/a.py", "+new\n", "Applied +1 −0")
    row.data["path"] = "/w/a.py"  # the self-edit result carries the path as a result field, not in args
    out = changes.of([row])
    assert len(out) == 1 and out[0]["path"] == "/w/a.py" and out[0]["kind"] == "modified"
