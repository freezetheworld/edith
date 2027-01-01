"""The three tables the WhatsApp channel needs: the channel, its allow-list, and each sender's chat.

Phase 1 is WhatsApp only, but the rows are shaped so Telegram / SMS / mail can join later without another table: a
`Channel` row says its `kind` and its `status`, and every other table hangs off the channel, not off WhatsApp.
"""

from datetime import UTC, datetime

from sqlmodel import Field, SQLModel


def now() -> datetime:
    return datetime.now(UTC)


# Evolution's CONNECTION_UPDATE maps to these (see gateway.py): "open" means the phone is linked and receiving.
STATUSES = ("unlinked", "qr", "connecting", "open", "logged_out", "error")


class Channel(SQLModel, table=True):
    """One channel. Status is taken from Evolution's `connection.update` webhook; `hook_secret_enc` is the webhook's
    secret, encrypted with the provider-key Fernet so a database dump cannot forge a webhook."""

    id: int | None = Field(default=None, primary_key=True)
    kind: str = "whatsapp"
    instance: str = ""  # the Evolution instance name
    status: str = "unlinked"  # unlinked | qr | connecting | open | logged_out | error
    number: str = ""  # the linked WhatsApp number (JID), once known
    linked_at: datetime | None = None
    enabled: bool = True  # off = webhook ignored, nothing sent, the link stays (PATCH /channels/whatsapp)
    hook_secret_enc: str = ""
    ignored: int = 0  # messages dropped from unknown senders, shown in the window
    last_ignored: str = (
        ""  # the address of the newest ignored sender (a phone JID or a `…@lid`), so the owner can allow it
    )
    last_ignored_name: str = ""  # their WhatsApp display name, to recognise them
    last_in: datetime | None = None
    last_out: datetime | None = None
    created_at: datetime = Field(default_factory=now)


class ChannelSender(SQLModel, table=True):
    """The allow-list. Empty means nobody reaches EDITH. `address` is the number normalised to digits (E.164 without
    +); `lid` is the LID WhatsApp now sends for the same person, learned from a message (docs/53 §4.2)."""

    id: int | None = Field(default=None, primary_key=True)
    channel_id: int = Field(foreign_key="channel.id", index=True)
    address: str = ""
    lid: str = ""
    label: str = ""
    role: str = "owner"


class ChannelThread(SQLModel, table=True):
    """Each sender's EDITH chat, so a reply goes back to the same thread and no other chat ever leaves the machine."""

    id: int | None = Field(default=None, primary_key=True)
    channel_id: int = Field(foreign_key="channel.id", index=True)
    address: str = ""
    session_id: int = Field(foreign_key="agentsession.id", index=True)
