"""docs/53 Phase 4: the activity journal is hash-chained, so an edited or deleted entry is found."""

from sqlmodel import Session

from app.foundation import journal
from app.foundation.db import engine
from app.foundation.models import ActivityEntry


def test_an_edited_or_deleted_entry_breaks_the_chain_and_an_undo_does_not():
    ids = [journal.record("memory", "added", f"fact {i}", after=f"fact {i}") for i in range(3)]
    assert journal.verify()["ok"]
    with Session(engine) as s:
        s.get(ActivityEntry, ids[0]).undone_at = journal.now()  # undoing is allowed
        s.commit()
    assert journal.verify()["ok"]
    with Session(engine) as s:
        row = s.get(ActivityEntry, ids[1])
        row.after, kept = "a quietly rewritten fact", row.after
        s.commit()
    assert journal.verify() == {"ok": False, "broken_at": ids[1], "why": "this entry was changed after it was written"}
    with Session(engine) as s:
        s.get(ActivityEntry, ids[1]).after = kept
        s.commit()
        s.delete(s.get(ActivityEntry, ids[1]))
        s.commit()
    assert journal.verify()["broken_at"] == ids[2]
