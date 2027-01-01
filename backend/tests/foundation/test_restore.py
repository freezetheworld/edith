"""docs/53 Phases 1 and 9: a backup restores into an empty install with nothing lost, and never over a live one."""

import pytest
from sqlmodel import Session, create_engine, select

from app.foundation import db, restore
from app.foundation.models import AgentMessage, AgentSession, Memory
from tests.conftest import SERVER, _admin


def test_a_backup_comes_back_whole_and_refuses_a_database_in_use(tmp_path, monkeypatch):
    from app.features.vault import router as vault_router
    from app.foundation.config import settings

    monkeypatch.setattr(settings, "vault_dir", str(tmp_path / "vault"))
    with Session(db.engine) as s:
        s.add(Memory(text="The owner takes tea, not coffee.", kind="preference"))
        chat = AgentSession(title="Restore drill chat")
        s.add(chat)
        s.commit()
        s.add(AgentMessage(session_id=chat.id, kind="user", content="hello"))
        s.add(AgentMessage(session_id=chat.id, kind="assistant", content="hi there"))
        s.commit()
        (vault_router.vault.root() / "notes" / "plan.md").write_text("# plan\n")
        backup = vault_router.export(s).body

    with pytest.raises(restore.NotEmpty):  # the live database is not empty: refused, nothing written
        restore.restore(backup, tmp_path / "other")

    name = f"restore_drill_{id(backup)}"
    _admin(f"CREATE DATABASE {name}")
    scratch = create_engine(f"postgresql+psycopg://{SERVER}/{name}")
    try:
        monkeypatch.setattr(db, "engine", scratch)
        monkeypatch.setattr(restore, "engine", scratch)
        got = restore.restore(backup, tmp_path / "restored")
        assert got["chats"] >= 1 and got["memories"] >= 1 and got["messages"] >= 2
        assert (tmp_path / "restored" / "notes" / "plan.md").read_text() == "# plan\n"
        with Session(scratch) as s:
            back = s.exec(select(AgentSession).where(AgentSession.title == "Restore drill chat")).one()
            texts = [m.content for m in s.exec(select(AgentMessage).where(AgentMessage.session_id == back.id).order_by(AgentMessage.id))]
            assert texts == ["hello", "hi there"]
            assert s.exec(select(Memory).where(Memory.text == "The owner takes tea, not coffee.")).one()
            s.add(Memory(text="new after restore"))  # the id sequence moved past the restored rows
            s.commit()
    finally:
        scratch.dispose()
        _admin(f"DROP DATABASE {name} WITH (FORCE)")
