from datetime import UTC, datetime

from sqlalchemy import JSON, Column
from sqlmodel import Field, SQLModel


def now() -> datetime:
    return datetime.now(UTC)


class Project(SQLModel, table=True):
    """A group of chats that share context: its instructions are given to the agent in every chat inside it."""

    id: int | None = Field(default=None, primary_key=True)
    name: str
    instructions: str = ""
    created_at: datetime = Field(default_factory=now)


class ProjectCreate(SQLModel):
    name: str
    instructions: str = ""


class ProjectUpdate(SQLModel):
    name: str | None = None
    instructions: str | None = None


class AgentSession(SQLModel, table=True):
    """One conversation with an agent. The profile decides its tools and instructions (app/agent/profiles.py)."""

    id: int | None = Field(default=None, primary_key=True)
    title: str = "New chat"
    profile: str = "assistant"
    # The agent mode this chat runs in. mode_id is the UI/management link; `profile` is still the runtime key.
    mode_id: int | None = Field(default=None, foreign_key="agentmode.id")
    # Let a task switch this chat to a matching custom mode. Rules only (no model call); a manual mode choice pins it.
    auto_mode: bool = True
    # Empty provider/model means the default provider and its default model.
    provider_id: int | None = Field(default=None, foreign_key="provider.id")
    model: str = ""
    # read_only: no actions that change things for others. ask: each one needs your approval. yolo: no approvals at all, the agent just does it.
    autonomy: str = "ask"
    # How hard this chat's model should think, when the provider lets us choose: "" (its default), on/off, or low/medium/high.
    reasoning: str = ""
    # How many specialist agents one delegate call may start at once (2, 4, 6 or 8). See app/features/crew/delegate.py.
    crew_size: int = 4
    status: str = Field(default="idle", index=True)  # idle | running | waiting | error
    # A goal keeps the agent working across turns until it calls goal_complete, asks you, or hits the cycle cap.
    goal: str = ""
    goal_state: str = ""  # "" | active | paused | blocked | done
    goal_cycles: int = 0
    goal_cycle_cap: int = 0  # 0 = settings.goal_max_cycles; an orchestrated attempt gets the orchestra's larger cap
    extra_tools: list = Field(default_factory=list, sa_column=Column(JSON))  # tools this chat has beyond its profile
    plan: list = Field(default_factory=list, sa_column=Column(JSON))  # [{"text", "done"}], set by the agent
    title_set: bool = False  # false until a short title has been written for the chat
    pinned: bool = False
    # Reached the chat's billable token ceiling: the handoff is written, the chat stays readable, new messages are refused.
    sealed: bool = False
    project_id: int | None = Field(default=None, foreign_key="project.id")
    parent_id: int | None = Field(
        default=None, index=True
    )  # the chat that delegated this one (a specialist agent's chat)
    job_id: int | None = Field(default=None, index=True)  # the scheduled job that started this chat (a run, docs/41)
    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)


class AgentMode(SQLModel, table=True):
    """A named preset for a chat: prompt addendum, packs/tools, model preferences and safety limits.
    Each custom mode becomes a generated profile `mode-<slug>`; EDITH points at the existing `assistant` profile."""

    id: int | None = Field(default=None, primary_key=True)
    slug: str = Field(unique=True, index=True)
    name: str
    emoji: str = "🧠"
    description: str = ""
    instructions: str = ""  # appended to the base persona; never replaces it
    profile_id: str = ""  # assistant for EDITH, mode-<slug> for custom modes
    packs_start: list = Field(default_factory=list, sa_column=Column(JSON))  # opened from step one
    packs_allowed: list = Field(default_factory=list, sa_column=Column(JSON))  # unlockable with use(pack)
    core_tools: list = Field(default_factory=list, sa_column=Column(JSON))  # tools not owned by a pack
    disabled_tools: list = Field(default_factory=list, sa_column=Column(JSON))
    tier: str = "paid"  # paid | free | any
    autonomy_default: str = "ask"
    autonomy_ceiling: str = "ask"  # read_only | ask | yolo
    reasoning_default: str = ""
    provider_id: int | None = None
    model: str = ""
    crew_default: int = 4
    crew_max: int = 4
    max_steps: int = 0
    temperature: float | None = None
    is_builtin: bool = False
    is_default: bool = False
    version: int = 1
    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)


class AgentModeVersion(SQLModel, table=True):
    """A previous configuration of a mode. Restoring one writes a new version; history is never rewritten."""

    id: int | None = Field(default=None, primary_key=True)
    mode_id: int = Field(foreign_key="agentmode.id", index=True)
    version: int
    config: dict = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=now)


class AgentMessage(SQLModel, table=True):
    """The transcript. kind: user | assistant | tool | approval | notice | error. Tool rows carry call id, args and result."""

    id: int | None = Field(default=None, primary_key=True)
    session_id: int = Field(foreign_key="agentsession.id", index=True)
    kind: str
    content: str = ""
    data: dict = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=now)


class AgentEvent(SQLModel, table=True):
    """The agent core's append-only log (app/core). AgentMessage rows are a projection of it for the dashboard.

    msg_id is the AgentMessage row this event is shown as, so imports never double-count a message.
    """

    id: int | None = Field(default=None, primary_key=True)
    session_id: int = Field(foreign_key="agentsession.id", index=True)
    type: str
    data: dict = Field(default_factory=dict, sa_column=Column(JSON))
    msg_id: int | None = Field(default=None, index=True)
    ts: float = 0.0


class ScheduledJob(SQLModel, table=True):
    """A prompt the agent runs by itself later (once, or every so often). Each run is a new chat."""

    id: int | None = Field(default=None, primary_key=True)
    prompt: str
    next_run: datetime
    every_s: int | None = None
    enabled: bool = True  # false once a one-off job has run, or when the job is cancelled
    paused: bool = False  # skipped by the scheduler until resumed; still listed as scheduled
    paused_until: datetime | None = None  # a chat's pause ends by itself then (docs/46); None = until resumed
    hours: str = ""  # a repeating job's active window in the owner's time zone, "08:55-21:45"; outside it no run starts
    cancelled_at: datetime | None = None
    autonomy: str = "yolo"  # the owner's rule: unattended runs act without asking, since nobody is there to approve
    # What a run may use (docs/53 Phase 4): {"tools": [...]}. Inside it nothing asks; any other tool is refused. Empty = no
    # limit, as before. EDITH can only narrow it when she schedules a job; widening it is the owner's (PATCH /schedule/N).
    scope: dict = Field(default_factory=dict, sa_column=Column(JSON))
    created_by: int | None = None  # the chat that scheduled it
    last_run: datetime | None = None
    created_at: datetime = Field(default_factory=now)


class SessionCreate(SQLModel):
    title: str = "New chat"
    profile: str = "assistant"
    mode_id: int | None = None
    auto_mode: bool = True  # let a task switch to a matching custom mode (rules only)
    provider_id: int | None = None
    model: str = ""
    autonomy: str | None = None  # None = the mode you last chose (see api/agent.py)
    reasoning: str | None = None  # None = the model's own default
    crew_size: int | None = None  # None = the size you last chose
    project_id: int | None = None


class SessionUpdate(SQLModel):
    title: str | None = None
    pinned: bool | None = None
    project_id: int | None = None  # send null to take a chat out of its project
    provider_id: int | None = None
    model: str | None = None
    autonomy: str | None = None
    reasoning: str | None = None
    crew_size: int | None = None
    mode_id: int | None = None
    auto_mode: bool | None = None  # False pins the mode; True lets the next task switch it again


class MessageCreate(SQLModel):
    text: str
    lane: str = "steer"  # sent while the agent works: steer (next safe moment) | redirect (cut in now) | queue (after it finishes)
    via: dict | None = None  # where it came from ({"channel": "whatsapp", "from": label}); shown as a chip on the message


class Provider(SQLModel, table=True):
    """An OpenAI-compatible chat endpoint any agent in Sanctuary can use. The key is stored encrypted."""

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(unique=True)
    base_url: str
    api_key_enc: str = ""
    key_hint: str = ""  # last four characters, for display only
    default_model: str = ""
    is_default: bool = False
    # "paid" = a subscription you pay for: tried first. "free" = a free tier: used when the paid ones are out of usage or down.
    plan: str = "free"
    # Optional prices in US dollars per million tokens. Without them, costs are estimated from the price book (docs/43).
    # model_prices overrides these for named models, e.g. {"glm-5.3": {"input": 1.4, "cached_input": 0.26, "output": 4.4}}.
    input_per_mtok: float | None = None
    cached_input_per_mtok: float | None = None
    output_per_mtok: float | None = None
    model_prices: dict = Field(default_factory=dict, sa_column=Column(JSON))
    # Optional time-of-day pricing (app/providers/pricing.py). With it, the prices above are the peak prices.
    price_schedule: dict = Field(default_factory=dict, sa_column=Column(JSON))
    # More keys or subscription accounts for this provider, tried in order after the main one (app/providers/keys.py).
    # Each: {"id", "label", "enc" (encrypted key), "hint" (last four), "enabled"}.
    extra_keys: list = Field(default_factory=list, sa_column=Column(JSON))
    # Endpoints the owner registered on this provider, beside the known ones (app/providers/endpoints.py).
    endpoints: list = Field(default_factory=list, sa_column=Column(JSON))
    endpoint_checks: dict = Field(default_factory=dict, sa_column=Column(JSON))  # endpoint id -> last check result
    # Where the saved prices came from: {"source", "url", "at", "estimate", "models"} (set by Refresh prices).
    pricing_source: dict = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=now)


class ProviderCreate(SQLModel):
    name: str
    base_url: str
    api_key: str = ""
    default_model: str = ""
    is_default: bool = False
    plan: str = "free"
    input_per_mtok: float | None = None
    cached_input_per_mtok: float | None = None
    output_per_mtok: float | None = None
    model_prices: dict = Field(default_factory=dict)
    price_schedule: dict = Field(default_factory=dict)
    extra_keys: list[dict] = Field(default_factory=list)  # [{"label", "api_key", "enabled"}]


class ProviderUpdate(SQLModel):
    name: str | None = None
    base_url: str | None = None
    api_key: str | None = None  # omitted or empty keeps the stored key
    default_model: str | None = None
    plan: str | None = None
    input_per_mtok: float | None = None
    cached_input_per_mtok: float | None = None
    output_per_mtok: float | None = None
    model_prices: dict | None = None
    price_schedule: dict | None = None  # {} clears it
    # The full list of extra keys: an entry with an existing id keeps its stored key unless api_key is sent;
    # an entry without an id is new and needs api_key; a stored key missing from the list is removed.
    extra_keys: list[dict] | None = None
    endpoints: list[dict] | None = (
        None  # the owner's own endpoints, the full list: [{"id"?, "label", "url", "method", "kind", "purpose", "auth"}]
    )


class Memory(SQLModel, table=True):
    """A durable fact the agent carries into every conversation: preferences, people, lessons learned."""

    id: int | None = Field(default=None, primary_key=True)
    text: str
    kind: str = "fact"  # fact | preference | person | lesson
    # owner: who the owner is, how they like things, their people. environment: this machine, its setup and standing
    # conventions with no task of their own. Task know-how (procedures, fixes, pitfalls) belongs in vault skills.
    scope: str = "environment"
    source: str = "user"  # user | agent
    created_at: datetime = Field(default_factory=now)
    # docs/53 Phase 6: where it came from, and when it should be checked again. A memory past its review date is shown to
    # the agent as "not checked since", so an old fact is weighed as old instead of taken as today's truth.
    source_session_id: int | None = None
    review_at: datetime | None = None


class ActivityEntry(SQLModel, table=True):
    """One thing EDITH did by herself that changed what she is (a memory, a skill, a pack, a lesson), with what it was
    before and how to undo it. The cross-chat index behind the Activity page; each chat's own events stay in AgentEvent."""

    id: int | None = Field(default=None, primary_key=True)
    at: datetime = Field(default_factory=now, index=True)
    kind: str = Field(index=True)  # memory | skill | pack | lesson | vault
    action: str  # added | replaced | forgot | wrote | removed | grew | trial | kept | retired
    subject: str = ""  # what it touched: memory:12, vault:skills/x.md, pack:x, lesson:3
    title: str = ""  # one line for the timeline
    before: str | None = None
    after: str | None = None
    reason: str = ""
    session_id: int | None = Field(default=None, index=True)
    mode_id: int | None = None
    origin: str = "agent"  # agent (a tool call) | growth | learning | schedule
    undo: dict = Field(default_factory=dict, sa_column=Column(JSON))  # what the owning feature needs to reverse it
    undone_at: datetime | None = None
    # docs/53 Phase 4: each entry carries the hash of the one before it, so an edited or deleted row breaks the chain.
    prev_hash: str = ""
    hash: str = ""


class MemoryCreate(SQLModel):
    text: str
    kind: str = "fact"
    scope: str = "owner"


class MemoryUpdate(SQLModel):
    text: str | None = None
    kind: str | None = None
    scope: str | None = None


class Incident(SQLModel, table=True):
    """A failure, denial or correction worth a look, recorded by the harness and never by the model.

    Trust decides what may become a lesson: `owner` words outrank everything, `trusted` is harness fact plus local tool
    output, `local` is a model claim or local text, and `untrusted` means third-party text was involved.
    """

    id: int | None = Field(default=None, primary_key=True)
    session_id: int = Field(index=True)
    kind: str = "failure"  # failure | denied | correction | stop | budget | error
    failure_class: str = ""  # blocked | missing | timeout | bad_args | denied | crash | empty | quota | unknown
    tool: str = ""
    signature: str = Field(default="", index=True)
    evidence: list = Field(default_factory=list, sa_column=Column(JSON))  # call ids and harness facts, never page text
    trust: str = "trusted"  # owner | trusted | local | untrusted
    text: str = ""  # a short excerpt, scanned before it is stored
    reviewed_at: datetime | None = None
    lesson_id: int | None = None
    created_at: datetime = Field(default_factory=now, index=True)


class Lesson(SQLModel, table=True):
    """A small rule or playbook that earned its place: the file holds the words, this row holds state and counters."""

    id: int | None = Field(default=None, primary_key=True)
    slug: str = Field(unique=True, index=True)
    kind: str = "rule"  # rule | playbook
    origin: str = "review"  # owner | review
    state: str = "candidate"  # candidate | trial | active | retired | rejected
    locked: bool = False  # an owner-written lesson: the agent may propose, never edit
    pinned: bool = False
    trigger: dict = Field(default_factory=dict, sa_column=Column(JSON))  # {"on": always|input|tool|failure, ...}
    file: str = ""  # vault/learned/<slug>.md
    content_hash: str = ""
    version: int = 1
    why: str = ""
    provenance: dict = Field(default_factory=dict, sa_column=Column(JSON))
    incident_ids: list = Field(default_factory=list, sa_column=Column(JSON))
    applied: int = 0
    withheld: int = 0
    recurred: int = 0
    recurred_withheld: int = 0
    owner_rejects: int = 0
    last_applied_at: datetime | None = None
    last_outcome_at: datetime | None = None
    created_at: datetime = Field(default_factory=now)
    expires_at: datetime | None = None


class Meta(SQLModel, table=True):
    """Small key/value facts about this installation, e.g. when the last backup was made."""

    key: str = Field(primary_key=True)
    value: str = ""


class SshHost(SQLModel, table=True):
    """A machine EDITH may log in to over SSH. The password (if any) is stored encrypted and never shown to the model."""

    id: int | None = Field(default=None, primary_key=True)
    alias: str = Field(unique=True, index=True)  # what the agent calls it: "nas", "vm-dev"
    host: str
    port: int = 22
    username: str
    auth: str = "key"  # key = EDITH's own key (see the Devices page) | password
    password_enc: str = ""
    identity_file: str = ""  # optional: a different private key than EDITH's own
    jump: str = ""  # alias or user@host[:port] to hop through (ProxyJump)
    auto_approve: bool = False  # run commands here without asking, even in ask mode (never in read-only)
    note: str = ""
    last_used: datetime | None = None
    created_at: datetime = Field(default_factory=now)


class ProviderCall(SQLModel, table=True):
    """Every attempt at a provider, good or bad. What speed ranking, cooldowns and the speed screen are built from."""

    id: int | None = Field(default=None, primary_key=True)
    provider_id: int = Field(index=True)
    ok: bool = True
    kind: str = ""  # failures: quota | auth | server | network | other
    ttft_ms: int = 0  # until the first output arrived
    total_ms: int = 0
    out_tokens: int = 0
    source: str = "chat"  # chat | bench
    created_at: datetime = Field(default_factory=now, index=True)


class UsageEvent(SQLModel, table=True):
    """One call to a model: how many tokens went in and out, how long it took. The source of the usage and cost reports."""

    id: int | None = Field(default=None, primary_key=True)
    session_id: int | None = Field(default=None, index=True)
    provider_id: int | None = Field(default=None, index=True)
    model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_prompt_tokens: int = 0  # part of prompt_tokens served from the provider's cache
    latency_ms: int = 0
    estimated: bool = False  # the provider sent no usage numbers, so these are about four characters per token
    purpose: str = "chat"  # a chat turn, or a side call: title, critic, media, compression
    created_at: datetime = Field(default_factory=now, index=True)
