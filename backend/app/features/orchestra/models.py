"""The orchestra's rows: a mission led by Claude, and the attempts (AgentTask) that do its work.

A mission is one lead conversation with Claude (`profile="claude-lead"`). Each attempt is one EDITH crew member working on
one task in a role, with its own child chat. A writing attempt also gets a git worktree, remembered here so a message or a
resume still lands in the same checkout after a restart.
"""

from datetime import datetime

from sqlalchemy import JSON, Column
from sqlmodel import Field, SQLModel

from app.foundation.models import now


class Mission(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    session_id: int = Field(foreign_key="agentsession.id", index=True, unique=True, ondelete="CASCADE")  # the claude-lead chat
    title: str = "New mission"
    origin: str = "page"  # page | terminal
    repo: str = ""  # absolute path of the git repo agents work on ("" = the workspace root)
    base_ref: str = ""  # branch agents fork from (resolved at the first spawn: the repo's current branch)
    key_prefix: str = ""  # ticket keys: "SAN" -> SAN-1, SAN-2 (from the repo folder, editable)
    status: str = "active"  # active | archived
    held: bool = False  # the owner pressed Stop: nothing re-wakes the lead until the owner speaks to it (docs/33)
    nodes: list = Field(default_factory=list, sa_column=Column(JSON))  # node kinds the owner added (orchestra/models.py node_kinds, declared in FEATURE.toml)
    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now, index=True)


class Ticket(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    mission_id: int = Field(foreign_key="mission.id", index=True, ondelete="CASCADE")
    key: str = Field(index=True, unique=True)  # SAN-12
    title: str = ""
    description: str = ""  # markdown, the goal an attempt gets
    kind: str = "feature"  # feature | bug | chore | research | spike
    size: str = "M"  # S | M | L | XL -> 1 | 2 | 4 | 8 points
    priority: int = 0  # order inside a column; lower is higher
    state: str = Field(default="proposed", index=True)  # see orchestra/tickets.py
    owns: list = Field(default_factory=list, sa_column=Column(JSON))  # path globs this ticket may change
    criteria: list = Field(default_factory=list, sa_column=Column(JSON))  # [{id, text, check, run?, result?}]
    depends_on: list = Field(default_factory=list, sa_column=Column(JSON))  # ticket ids
    parent_id: int | None = Field(default=None, foreign_key="ticket.id", ondelete="SET NULL")  # one level of sub-tickets
    branch: str = ""  # edith/SAN-12, set by the first writing attempt
    worktree: str = ""
    base_commit: str = ""
    review: dict = Field(default_factory=dict, sa_column=Column(JSON))  # last verdict {verdict, findings, by_task, at}
    created_by: str = "claude"  # claude | owner
    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now, index=True)
    started_at: datetime | None = None
    done_at: datetime | None = None


class TicketCounter(SQLModel, table=True):
    """The next number for a ticket prefix. One row per prefix, so SAN-12 is never handed out twice."""

    prefix: str = Field(primary_key=True)
    next_number: int = 1


class TicketEvent(SQLModel, table=True):
    """One line in a ticket's activity log: a state change, an attempt, a note, a check, a verdict, a merge."""

    id: int | None = Field(default=None, primary_key=True)
    ticket_id: int = Field(foreign_key="ticket.id", index=True, ondelete="CASCADE")
    at: datetime = Field(default_factory=now, index=True)
    kind: str = "state"  # state | attempt | note | blocker | answer | commit | criteria | verdict | merged | edited
    actor: str = ""  # claude | owner | the agent name
    data: dict = Field(default_factory=dict, sa_column=Column(JSON))


class AgentTask(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    mission_id: int = Field(foreign_key="mission.id", index=True, ondelete="CASCADE")
    session_id: int | None = Field(
        default=None, foreign_key="agentsession.id", index=True, ondelete="SET NULL"
    )  # the child chat; deleting that chat keeps the task and its result
    ticket_id: int | None = Field(default=None, foreign_key="ticket.id", index=True, ondelete="CASCADE")
    role: str = "build"  # build | fix | review | research
    agent: str = "worker"  # a crew name, or "worker"; a team member's own name (arkhic-2) when member_id is set
    member_id: int | None = Field(default=None, index=True)  # the TeamMember whose chat this task continued
    title: str = ""  # the short label on the node (at most 60 chars)
    spec: dict = Field(default_factory=dict, sa_column=Column(JSON))  # what Claude asked for (§6.1)
    status: str = Field(default="queued", index=True)  # queued | starting | running | waiting | done | failed | stopped | interrupted
    review: str = ""  # "" | review | merged | discarded (ticket attempts keep the review on the ticket)
    stalled: bool = False
    depends_on: list = Field(default_factory=list, sa_column=Column(JSON))  # task ids that must be done first
    isolation: str = "worktree"  # worktree | shared | task:<id>
    worktree: str = ""
    branch: str = ""
    base_commit: str = ""
    result: dict = Field(default_factory=dict, sa_column=Column(JSON))  # what the agent did (§6.2)
    created_at: datetime = Field(default_factory=now)
    started_at: datetime | None = None
    finished_at: datetime | None = None


class LeadNote(SQLModel, table=True):
    """Something the owner said to the mission's lead (Claude) while it was working. It is never refused: it waits here
    unread, rides along at the top of the lead's next sanctuary tool result (that marks it read), and a turn that ends
    with notes still unread starts a new turn with them."""

    id: int | None = Field(default=None, primary_key=True)
    mission_id: int = Field(foreign_key="mission.id", index=True, ondelete="CASCADE")
    text: str
    # Who wrote it: "page" = the owner typed it on the /claude page (a browser request through the frontend proxy);
    # "api" = anything else with the token (a script, a terminal, another agent). Only "page" notes are the owner's words.
    source: str = "page"
    created_at: datetime = Field(default_factory=now)
    read_at: datetime | None = None


class TeamMember(SQLModel, table=True):
    """One agent Claude spawned for the whole mission (team mode). It keeps one chat across every task it is given, so
    what it learned on SNK-1 is still there for SNK-4; each task still gets its own ticket branch and worktree."""

    id: int | None = Field(default=None, primary_key=True)
    mission_id: int = Field(foreign_key="mission.id", index=True, ondelete="CASCADE")
    name: str  # unique in the mission: arkhic, arkhic-2, kritarch
    agent: str  # the crew profile it runs as (arkhic, kritarch, argonaut, …)
    session_id: int | None = Field(default=None, foreign_key="agentsession.id", ondelete="SET NULL")
    status: str = "idle"  # idle | working | released
    task_id: int | None = None  # the task it is on while working
    tasks_done: int = 0
    created_at: datetime = Field(default_factory=now)


def node_kinds() -> list[dict]:
    """The mission nodes plugins declare in FEATURE.toml (`[[plugins.nodes]]`), e.g. Claude Code's lead node."""
    from app.features import manifest

    return [
        {"kind": n.kind, "label": n.label, "description": n.description, "icon": n.icon, "singleton": n.singleton, "source": n.source}
        for n in manifest.nodes()
    ]


def clean_nodes(kinds: list[str]) -> list[str]:
    """Known kinds only, each once, in the order given. Raises ValueError naming the first unknown kind."""
    known = {node["kind"] for node in node_kinds()}
    out: list[str] = []
    for kind in kinds:
        if kind not in known:
            raise ValueError(f"There is no '{kind}' node. Known nodes: {', '.join(sorted(known)) or 'none'}.")
        if kind not in out:
            out.append(kind)
    return out
