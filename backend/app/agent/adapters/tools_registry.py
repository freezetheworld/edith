"""Tools port over agent.registry and the capability packs (app/features/packs/loader.py).

Handlers are the existing ones; policy lives in a tool.call subscriber. `use` is handled here because it changes what
the chat can see, which is state the log keeps (a pack.unfurled event).
"""

import asyncio
import re
import time

from sqlmodel import Session

from app.agent import live_bus as ui_bus
from app.agent.adapters import rows
from app.agent.registry import TOOLS
from app.agent.types import ToolContext
from app.core import Store, ToolResult
from app.features.packs import loader as packs
from app.features.safety import injection
from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import AgentSession

BROWSER_PREFIXES = ("browser_",)
_NOTICED: set[tuple] = set()  # (chat, site, rules) the owner was already told about in this process
_PAGE_URL = re.compile(r"^URL: (https?://[^\s/]+)", re.MULTILINE)


def _site_of(name: str, text: str) -> str:
    """The site a browser result came from (www.linkedin.com), for the injection log and notice."""
    if not name.startswith(BROWSER_PREFIXES):
        return ""
    m = _PAGE_URL.search(text or "")
    return m.group(1).split("://", 1)[1] if m else ""


# Reads that share no state and change nothing, so a round made only of these can run at once.
PARALLEL_SAFE = frozenset(
    {"web_search", "web_fetch", "vault_list", "vault_read", "code_read", "code_search", "session_search", "tool_result"}
)


class BrowserLease:
    """The browser is shared state: tabs, the current page. One chat at a time uses it, from its first
    browser tool until its turn ends; the chats that do not need it run alongside.

    A holder that has not touched the browser for IDLE_S (sleeping in a shell, waiting for an approval, thinking) hands it
    over to a chat that is waiting: a scheduled job could not open its page while the chat that scheduled it slept to
    check on it (web benchmark, j-form). Tabs belong to their chat, so the holder finds its own tab again next time."""

    IDLE_S = 45.0

    def __init__(self) -> None:
        self.owner: int | None = None
        self.used_at = 0.0

    async def acquire(self, session: int, timeout: float) -> bool:
        end = time.monotonic() + timeout
        while self.owner not in (None, session) and time.monotonic() - self.used_at < self.IDLE_S:
            if time.monotonic() >= end:
                return False
            await asyncio.sleep(0.2)
        self.owner, self.used_at = session, time.monotonic()
        return True

    def touch(self, session: int) -> None:
        if self.owner == session:
            self.used_at = time.monotonic()

    def release(self, session: int) -> None:
        if self.owner == session:
            self.owner = None


LEASE = BrowserLease()


class RegistryTools:
    def __init__(self, agent: AgentSession, store: Store) -> None:
        self.agent = agent  # a detached copy taken when the turn began
        self.store = store

    def _unfurled(self, session: int) -> list[str]:
        return packs.unfurled_from(self.store.read(session))

    def visible(self, session: int) -> list[dict]:
        return packs.schemas(self.agent.profile, self._unfurled(session), getattr(self.agent, "extra_tools", ()))

    def parallel_safe(self, name: str) -> bool:
        return name in PARALLEL_SAFE

    async def call(self, name: str, args: dict, ctx) -> ToolResult:
        if name == packs.USE:
            return await self._use(str(args.get("pack", "")).strip(), ctx)
        tool = TOOLS.get(name)
        if not tool:
            raise LookupError(f"Unknown tool {name}.")
        # A mode decides which tools this chat may use, not only which it may see: a model that names a hidden,
        # disabled or not-yet-unlocked tool is refused here, before any approval or side effect.
        allowed = {t.name for t in packs.visible_tools(self.agent.profile, self._unfurled(ctx.session))}
        allowed.update(
            getattr(self.agent, "extra_tools", ()) or ()
        )  # tools only this chat has (an orchestrated attempt)
        allowed.add(packs.FETCH_TOOL)  # receipts point at it in every schema, even when no pack brings it
        if name not in allowed:
            return ToolResult(
                f"{name} is not available in this chat's mode. Use only the tools you were offered; if it is essential, "
                "say what you would do instead.",
                "Not available in this mode",
                ok=False,
            )
        # A crew member runs inside its parent's turn, so it shares the parent's lease: it neither waits behind its own
        # parent nor holds the browser after it finishes (only the parent's turn end releases it, in runner._run_one).
        holder = getattr(self.agent, "parent_id", None) or ctx.session
        if name.startswith(BROWSER_PREFIXES) and not await LEASE.acquire(holder, settings.browser_wait_s):
            return ToolResult(
                "The browser is being used by another chat right now. Do something that does not need it, or try again in a minute.",
                "Browser busy",
                ok=False,
            )
        res = await tool.handler(args, ToolContext(session=self.agent, emit=ui_bus.publish))
        if name.startswith(BROWSER_PREFIXES):
            LEASE.touch(holder)  # a long browser call (a wait, a slow page) is use, not idleness
        # The app's ToolResult is the core's, with the dashboard's fields carried through extras(): no conversion.
        res = self._guard_output(name, args, ctx, res)
        if checked := res.extra.get("checked"):  # the harness's own findings (docs/51): outside the site's fence
            res.text = f"{checked}\n\n{res.text}"
        return res

    def _guard_output(self, name: str, args: dict, ctx, res):
        """Third-party text never reaches the model bare: scan it, envelope it, and on a hit warn the model, tell the owner, log it
        and taint the chat (see app/features/safety/injection.py). The handler's own result object is returned with only its text replaced."""
        untrusted, scan_only = injection.is_untrusted_source(name), injection.is_scan_only(name)
        if not (untrusted or scan_only) or not res.text:
            return res
        site = args.get("host") or _site_of(name, res.text)
        source = f"{name}" + (f" on {site}" if site else "")
        findings = injection.scan(res.text)
        if findings and injection.is_local_code(name, args):
            # Our own source and docs contain "system" tags, tool schemas and install snippets. Those are code to
            # read, not orders to obey; keep the findings that mean real exfiltration or a hidden instruction.
            findings = injection.without_local_code_noise(findings)
        if findings and name == "vault_read":
            findings = injection.without_vault_noise(findings)
        if not findings and not untrusted:
            return res
        if findings:
            injection.record(ctx.session, name, source, findings)
            if injection.should_taint(findings):
                injection.taint(ctx.session, source, findings)
            # Once per chat, site and set of rules: 300 identical notices on one LinkedIn sweep taught everyone to ignore them.
            # The model still gets the warning on every flagged result; the log still gets every line.
            seen = (ctx.session, site or name, frozenset(f.rule for f in findings))
            if seen not in _NOTICED:
                _NOTICED.add(seen)
                rows.add(
                    ctx.session,
                    "notice",
                    injection.owner_notice(source, findings),
                    {"injection": [f.__dict__ for f in findings], "source": source},
                )
        res.text = injection.envelope(source, res.text, findings)
        return res

    async def _use(self, name: str, ctx) -> ToolResult:
        known = {p.name: p for p in packs.stubs(self.agent.profile)}
        if name in packs.open_names(self.agent.profile, self._unfurled(ctx.session)):
            return ToolResult(f"{name} is already unlocked.", f"{name} already unlocked")
        if name not in known:
            have = ", ".join(sorted(known)) or "none"
            return ToolResult(f"No pack named {name!r}. You can unlock: {have}.", "No such pack", ok=False)
        await ctx.emit("pack.unfurled", name=name)
        return ToolResult(packs.unlock_text(known[name]), f"Unlocked {name}")


def detached(session_id: int) -> AgentSession:
    with Session(engine) as s:
        agent = s.get(AgentSession, session_id)
        s.expunge(agent)
    return agent
