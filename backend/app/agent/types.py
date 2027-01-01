"""Core harness types. A Tool is a named capability the model can call; a Profile is a kind of agent."""

from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass, field

from app.core.events import ToolResult as CoreToolResult
from app.foundation.models import AgentSession

# The chat whose turn is running in this context: the code tools use it to find a child's worktree (see workspace.root).
RUNNING_CHAT: ContextVar[int | None] = ContextVar("running_chat", default=None)

# read: looks or navigates, safe to run unattended. act: changes something for other people; policy decides.
# danger: can change this machine or anything else irreversibly (shell). Needs approval in ask mode, is refused in read-only, and runs freely in yolo.
READ, ACT, DANGER = "read", "act", "danger"


@dataclass
class ToolContext:
    session: AgentSession
    # Lets a tool tell the dashboard what it is doing while it still runs (web search: the sources as they turn up).
    emit: Callable[[dict], None] | None = None

    def web(self, **payload) -> None:
        if self.emit:
            self.emit({"type": "web", "session_id": self.session.id, **payload})


@dataclass
class ToolResult(CoreToolResult):
    """The core's tool result, plus the fields this app's dashboard shows. The core carries them onto tool.result
    through extras(), so there is one result type from the handler to the log."""

    diff: str = ""  # a unified diff of what a code tool changed, shown on the step
    tab: str = ""  # which browser tab the step happened in, shown as a chip on the step
    path: str = ""  # a file a change tool touched when the path is not in its args (self_edit_apply)
    sources: list[dict] = field(
        default_factory=list
    )  # web sources this step used, numbered per chat; shown in the Sources panel

    def extras(self) -> dict:
        return {
            "tab": self.tab,
            **({"sources": self.sources} if self.sources else {}),
            **({"diff": self.diff} if self.diff else {}),
            **({"path": self.path} if self.path else {}),
            **self.extra,
        }


Handler = Callable[[dict, ToolContext], Awaitable[ToolResult]]
RiskFn = Callable[[dict, ToolContext], Awaitable[str]]
DescribeFn = Callable[[dict, ToolContext], Awaitable[str]]


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict  # JSON schema for the arguments
    handler: Handler
    risk: str | RiskFn = READ
    describe: DescribeFn | None = None  # plain-words description of one call, shown on approval cards
    dynamic: Callable[["Tool"], None] | None = None  # refreshes description/parameters before they are read
    module: str = ""  # the module that registered it, which decides the owning plugin (see registry.caller_module)

    def schema(self) -> dict:
        if self.dynamic:
            self.dynamic(self)  # the registry may have changed since the last call (PANELS, published panels)
        return {
            "type": "function",
            "function": {"name": self.name, "description": self.description, "parameters": self.parameters},
        }

    async def risk_of(self, args: dict, ctx: ToolContext) -> str:
        return self.risk if isinstance(self.risk, str) else await self.risk(args, ctx)


@dataclass
class Profile:
    id: str
    label: str
    description: str
    system: str
    tools: list[str] = field(default_factory=list)  # everything this agent may ever use
    open_packs: list[str] = field(default_factory=list)  # packs unlocked from the start (see app/features/packs/loader.py)
    skills: bool = False  # the owner's playbooks are offered as unlockable packs
    hidden: bool = False  # not offered when starting a chat (the specialists that delegate starts)
    tier: str = ""  # which providers this agent prefers: paid | free | any (empty: paid first, as for every chat)
    max_steps: int = 0  # model/tool rounds per turn (0: settings.agent_max_steps)
    max_seconds: int = 0  # wall-clock budget for one delegated task (0: none)
    max_tokens: int = 0  # tokens one delegated task may spend, ends with a handoff (0: none)
