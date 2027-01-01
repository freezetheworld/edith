"""The two tables the phone needs: paired devices, and one-time pairing codes.

`token_hash` and `code_hash` are HMACs (tokens.py), never the secret itself, so a database dump cannot be replayed as a
phone. Both names are unique/indexed because they are how a request and a claim are looked up.
"""

from datetime import UTC, datetime

from sqlmodel import Field, SQLModel


def now() -> datetime:
    return datetime.now(UTC)


class MobileDevice(SQLModel, table=True):
    """One paired iPhone. Revoking sets `revoked_at`; the row is kept so the device list stays an audit trail."""

    id: str = Field(primary_key=True)  # uuid4 hex
    name: str = ""  # what the phone calls itself, sanitized (≤100 characters)
    token_hash: str = Field(unique=True, index=True)
    created_at: datetime = Field(default_factory=now)
    last_seen_at: datetime | None = None
    revoked_at: datetime | None = None


class MobilePairingCode(SQLModel, table=True):
    """A code printed by `python -m app.features.mobile.cli pair`. Single-use, valid for five minutes."""

    code_hash: str = Field(primary_key=True)
    expires_at: datetime
    used_at: datetime | None = None
