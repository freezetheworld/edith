from collections.abc import Iterator

from sqlalchemy import inspect, text
from sqlmodel import Session, SQLModel, create_engine

from app.foundation.config import settings

# pre_ping stays (a local round trip, and it survives a Postgres restart); a bigger pool lets parallel turns and the
# routes' thread pool share connections without waiting.
engine = create_engine(settings.database_url, pool_pre_ping=True, pool_recycle=1800, pool_size=10, max_overflow=20)


# create_all adds tables but never columns; these keep an existing database current until Alembic is worth it.
# Each step is checked first, so a normal start touches nothing (ALTER TABLE takes an exclusive lock, even when it
# changes nothing, and would wait forever behind any open transaction).
# Chats the scheduler started before `job_id` existed: their first notice reads "Scheduled run of job N." (docs/41).
MARK_RUNS = """
UPDATE agentsession SET job_id = CAST(substring(m.content from 'job ([0-9]+)') AS INTEGER)
FROM agentmessage m
WHERE m.session_id = agentsession.id AND m.kind = 'notice' AND m.content LIKE 'Scheduled run of job %'
"""

ADD_COLUMNS = (
    ("agentsession", "plan", "JSON NOT NULL DEFAULT '[]'"),
    ("agentsession", "title_set", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("agentsession", "pinned", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("agentsession", "sealed", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("agentsession", "goal", "VARCHAR NOT NULL DEFAULT ''"),
    ("agentsession", "goal_state", "VARCHAR NOT NULL DEFAULT ''"),
    ("agentsession", "goal_cycles", "INTEGER NOT NULL DEFAULT 0"),
    ("agentsession", "project_id", "INTEGER REFERENCES project(id) ON DELETE SET NULL"),
    ("agentsession", "parent_id", "INTEGER"),
    ("agentsession", "crew_size", "INTEGER NOT NULL DEFAULT 4"),
    ("agentsession", "reasoning", "VARCHAR NOT NULL DEFAULT ''"),
    ("agentsession", "mode_id", "INTEGER"),
    ("agentsession", "auto_mode", "BOOLEAN NOT NULL DEFAULT TRUE"),
    ("agentsession", "job_id", "INTEGER"),
    ("channel", "last_ignored", "VARCHAR NOT NULL DEFAULT ''"),  # docs/55: allow a sender WhatsApp gave as a LID
    ("channel", "last_ignored_name", "VARCHAR NOT NULL DEFAULT ''"),
    ("scheduledjob", "paused", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("scheduledjob", "cancelled_at", "TIMESTAMP WITH TIME ZONE"),
    ("scheduledjob", "hours", "VARCHAR NOT NULL DEFAULT ''"),
    ("scheduledjob", "paused_until", "TIMESTAMP WITH TIME ZONE"),
    ("scheduledjob", "scope", "JSON NOT NULL DEFAULT '{}'"),
    ("activityentry", "prev_hash", "VARCHAR NOT NULL DEFAULT ''"),
    ("activityentry", "hash", "VARCHAR NOT NULL DEFAULT ''"),
    ("mission", "held", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("usageevent", "cached_prompt_tokens", "INTEGER NOT NULL DEFAULT 0"),
    ("usageevent", "purpose", "VARCHAR NOT NULL DEFAULT 'chat'"),
    ("provider", "plan", "VARCHAR NOT NULL DEFAULT 'free'"),
    ("provider", "input_per_mtok", "DOUBLE PRECISION"),
    ("provider", "cached_input_per_mtok", "DOUBLE PRECISION"),
    ("provider", "output_per_mtok", "DOUBLE PRECISION"),
    ("provider", "model_prices", "JSON NOT NULL DEFAULT '{}'"),
    ("provider", "price_schedule", "JSON NOT NULL DEFAULT '{}'"),
    ("provider", "extra_keys", "JSON NOT NULL DEFAULT '[]'"),
    ("provider", "endpoints", "JSON NOT NULL DEFAULT '[]'"),
    ("provider", "endpoint_checks", "JSON NOT NULL DEFAULT '{}'"),
    ("provider", "pricing_source", "JSON NOT NULL DEFAULT '{}'"),
    ("memory", "scope", "VARCHAR NOT NULL DEFAULT 'environment'"),
    ("memory", "source_session_id", "INTEGER"),
    ("memory", "review_at", "TIMESTAMP WITH TIME ZONE"),
    ("agentsession", "goal_cycle_cap", "INTEGER NOT NULL DEFAULT 0"),
    ("agentsession", "extra_tools", "JSON NOT NULL DEFAULT '[]'"),
    ("mission", "key_prefix", "VARCHAR NOT NULL DEFAULT ''"),
    ("agenttask", "ticket_id", "INTEGER REFERENCES ticket(id) ON DELETE CASCADE"),
    ("agenttask", "role", "VARCHAR NOT NULL DEFAULT 'build'"),
    ("mission", "nodes", "JSON NOT NULL DEFAULT '[]'"),
    ("agenttask", "member_id", "INTEGER"),
    ("leadnote", "source", "VARCHAR NOT NULL DEFAULT 'page'"),
)
DROP_TABLES = ("jobevent", "job", "task")  # the one-shot Jobs feature and the unused starter tasks API


def init_db() -> None:
    SQLModel.metadata.create_all(engine)
    with engine.begin() as conn:
        inspector = inspect(conn)
        tables = set(inspector.get_table_names())
        for table, column, ddl in ADD_COLUMNS:
            if table in tables and column not in {c["name"] for c in inspector.get_columns(table)}:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))
                if (table, column) == ("agentsession", "job_id"):
                    conn.execute(text(MARK_RUNS))
        for table in DROP_TABLES:
            if table in tables:
                conn.execute(text(f"DROP TABLE {table}"))


def get_session() -> Iterator[Session]:
    with Session(engine) as session:
        yield session
