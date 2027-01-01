"""The numbers beside one attempt: steps, tool calls, tokens, cost, models and the last tool.

Two queries hold the whole answer (the child's messages and its usage rows, plus one read of the provider names), as the
crew endpoint does. Dollars come from `pricing.cost_of`, which always returns a number: a model with no provider price is
costed from the price book (docs/43). The None branches below only guard against older callers.

`mission_agents()` is the canvas's one-pass aggregation (§15.3): every crew member the mission used, its running attempts,
ticket counts, tools, tokens, cost and success rate, plus the handoffs between agents. It reads all attempts, tickets,
sessions, tool rows and usage for the mission in a fixed handful of queries, never per agent.
"""

from collections import Counter, defaultdict
from datetime import UTC, datetime

from sqlmodel import Session, select

from app.agent.registry import PROFILES
from app.features.crew import agents
from app.features.orchestra import progress
from app.features.orchestra.models import AgentTask, TeamMember, Ticket
from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import AgentMessage, AgentSession, Provider, UsageEvent
from app.providers import pricing

RUNNING = ("starting", "running", "waiting")  # an attempt the canvas draws as running; queued has not begun


def _progress_dto(shown: dict) -> dict:
    """Only the canvas's four progress numbers, not the plan/criteria detail behind them."""
    return {
        "work": shown["work"],
        "verified": shown["verified"],
        "reviewed": shown["reviewed"],
        "total": shown["total"],
    }


def _last_tool(messages: list[AgentMessage]) -> str:
    for message in reversed(messages):
        if message.kind != "tool":
            continue
        text = (message.content or "").strip() or str((message.data or {}).get("name") or "")
        return text[:120]
    return ""


def _in_window(row, task: AgentTask) -> bool:
    """A team member's chat holds many tasks: a row belongs to this one when it falls inside the task's own time."""
    at = getattr(row, "created_at", None)
    if at is None or task.started_at is None:
        return task.started_at is None
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    start = task.started_at if task.started_at.tzinfo else task.started_at.replace(tzinfo=UTC)
    end = task.finished_at
    if end is not None and end.tzinfo is None:
        end = end.replace(tzinfo=UTC)
    return at >= start and (end is None or at <= end)


def _mine(by_session: dict, task: AgentTask) -> list:
    """The rows of this task: the whole chat for a one-task chat, the task's time window in a team member's chat."""
    rows_ = by_session.get(task.session_id, [])
    if task.member_id is None:
        return rows_
    return [row for row in rows_ if _in_window(row, task)]


def _members(mission_id: int) -> dict[str, TeamMember]:
    with Session(engine) as s:
        out = {m.name: m for m in s.exec(select(TeamMember).where(TeamMember.mission_id == mission_id)).all()}
        for member in out.values():
            s.expunge(member)
    return out


def _who(roster: dict, name: str, members: dict[str, TeamMember]):
    """(crew agent, label) for a node name: a crew name itself, or a team member's own name (arkhic-2)."""
    member = members.get(name)
    crew = member.agent if member else name
    who = roster.get(crew)
    if who is None:
        return None, name.capitalize()
    if name == crew:
        return who, who.label
    suffix = name[len(crew) + 1 :] if name.startswith(f"{crew}-") else name
    return who, f"{who.label} {suffix}" if name.startswith(f"{crew}-") else suffix.capitalize()


def _mission_rows(mission_id: int):
    """Every row the two canvas endpoints need, in six queries: tasks, tickets, sessions, tool/approval rows, usage, providers."""
    with Session(engine) as s:
        tasks = list(
            s.exec(select(AgentTask).where(AgentTask.mission_id == mission_id).order_by(AgentTask.id)).all()
        )
        ticket_ids = sorted({t.ticket_id for t in tasks if t.ticket_id})
        tickets = (
            {t.id: t for t in s.exec(select(Ticket).where(Ticket.id.in_(ticket_ids))).all()} if ticket_ids else {}
        )
        session_ids = [t.session_id for t in tasks if t.session_id]
        sessions = (
            {a.id: a for a in s.exec(select(AgentSession).where(AgentSession.id.in_(session_ids))).all()}
            if session_ids
            else {}
        )
        messages = (
            list(
                s.exec(
                    select(AgentMessage)
                    .where(AgentMessage.session_id.in_(session_ids), AgentMessage.kind.in_(("tool", "approval")))
                    .order_by(AgentMessage.id)
                ).all()
            )
            if session_ids
            else []
        )
        usage = (
            list(s.exec(select(UsageEvent).where(UsageEvent.session_id.in_(session_ids))).all())
            if session_ids
            else []
        )
        providers = {p.id: p for p in s.exec(select(Provider)).all()}
    return tasks, tickets, sessions, messages, usage, providers


def _indices(tasks, tickets, sessions, messages, usage):
    """The in-memory groupings both endpoints share; no database work."""
    by_message: dict[int, list[AgentMessage]] = defaultdict(list)
    for message in messages:
        by_message[message.session_id].append(message)
    by_usage: dict[int, list[UsageEvent]] = defaultdict(list)
    for event in usage:
        by_usage[event.session_id].append(event)
    plans: dict[int, list] = {}
    latest = {task.session_id: task.id for task in tasks if task.session_id}  # a team member's chat plan is its newest task's
    for task in tasks:  # in id order: the latest build/fix attempt's plan wins for its ticket
        if task.ticket_id and task.role in ("build", "fix") and task.session_id in sessions and latest.get(task.session_id) == task.id:
            plans[task.ticket_id] = list(sessions[task.session_id].plan or [])
    return by_message, by_usage, plans


def _cost(events, providers) -> tuple[float, bool]:
    """(sum, every call priced). cost_of always prices now (docs/43), so the flag stays True."""
    total, priced = 0.0, True
    for event in events:
        one = pricing.cost_of(
            providers.get(event.provider_id),
            event.model,
            event.prompt_tokens,
            event.cached_prompt_tokens,
            event.completion_tokens,
            event.created_at,
        )
        if one is None:
            priced = False
        else:
            total += one
    return total, priced


def _tokens(events) -> dict:
    return {
        "prompt": sum(e.prompt_tokens for e in events),
        "cached": sum(e.cached_prompt_tokens for e in events),
        "completion": sum(e.completion_tokens for e in events),
    }


def _models(events, providers) -> list[str]:
    return sorted(
        {
            f"{event.model or (providers[event.provider_id].default_model if event.provider_id in providers else '')}"
            f" · {providers[event.provider_id].name}"
            for event in events
            if event.provider_id in providers
        }
    )


def mission_agents(mission_id: int) -> dict:
    """The canvas's agents and handoffs for one mission (§15.3) in a fixed number of queries, never per agent."""
    tasks, tickets, sessions, messages, usage, providers = _mission_rows(mission_id)
    by_message, by_usage, plans = _indices(tasks, tickets, sessions, messages, usage)

    roster = agents.sync()
    members = _members(mission_id)
    by_agent: dict[str, list[AgentTask]] = defaultdict(list)
    for member in members.values():  # a spawned team member is on the canvas from the start, idle until its first task
        if member.status != "released":
            by_agent[member.name] = []
    for task in tasks:
        by_agent[task.agent].append(task)

    rows = []
    for name, group in by_agent.items():
        who, label = _who(roster, name, members)
        member = members.get(name)
        first = (
            min((t.started_at or t.created_at) for t in group) if group else member.created_at  # type: ignore[union-attr]
        ).isoformat()
        running = []
        for task in group:
            if task.status not in RUNNING:
                continue
            ticket = tickets.get(task.ticket_id) if task.ticket_id else None
            if ticket is not None:
                shown = progress.progress(ticket, plans.get(ticket.id))
            else:
                plan = list(sessions[task.session_id].plan or []) if task.session_id in sessions else []
                total = len(plan)
                done = sum(1 for item in plan if isinstance(item, dict) and item.get("done"))
                work = round(progress.WORK * done / total) if total else 0
                shown = {"work": work, "verified": 0, "reviewed": 0, "total": work}
            running.append(
                {
                    "task_id": task.id,
                    "ticket_key": ticket.key if ticket is not None else "",
                    "role": task.role,
                    "progress": _progress_dto(shown),
                    "last_tool": _last_tool(_mine(by_message, task)),
                }
            )
        worked = sorted({t.ticket_id for t in group if t.ticket_id in tickets})
        states = [tickets[tid].state for tid in worked]
        done = sum(1 for state in states if state == "done")
        failed = sum(1 for state in states if state == "changes_requested")
        active = sum(1 for state in states if state not in ("done", "changes_requested", "wont_do"))
        calls: Counter = Counter()
        for task in group:
            for message in _mine(by_message, task):
                tool = (message.data or {}).get("name")
                if tool:
                    calls[str(tool)] += 1
        events = [event for task in group for event in _mine(by_usage, task)]
        cost = 0.0
        priced = True
        for event in events:
            one = pricing.cost_of(
                providers.get(event.provider_id),
                event.model,
                event.prompt_tokens,
                event.cached_prompt_tokens,
                event.completion_tokens,
                event.created_at,
            )
            if one is None:
                priced = False
            else:
                cost += one
        models = sorted(
            {
                f"{event.model or (providers[event.provider_id].default_model if event.provider_id in providers else '')}"
                f" · {providers[event.provider_id].name}"
                for event in events
                if event.provider_id in providers
            }
        )
        success = round(done / (done + failed), 4) if done + failed else None  # a fraction, as the canvas draws it
        rows.append(
            {
                "agent": name,
                "emoji": "",
                "label": label if who else "Worker",
                "role": who.role if who else "a general worker",
                "first_at": first,
                "running": running,
                "tickets": {"total": done + active + failed, "done": done, "active": active, "failed": failed},
                "tool_calls": dict(sorted(calls.items())),
                "tokens": {
                    "prompt": sum(e.prompt_tokens for e in events),
                    "cached": sum(e.cached_prompt_tokens for e in events),
                    "completion": sum(e.completion_tokens for e in events),
                },
                "cost_usd": round(cost, 6) if priced else None,
                "models": models,
                "success_rate": success,
            }
        )

    rows.sort(key=lambda row: (row["first_at"], row["agent"]))
    handoffs: Counter = Counter()
    per_ticket: dict[int, list[AgentTask]] = defaultdict(list)
    for task in tasks:
        if task.ticket_id in tickets:
            per_ticket[task.ticket_id].append(task)
    for ticket_id, attempts in per_ticket.items():
        attempts.sort(key=lambda t: t.id)
        for previous, current in zip(attempts, attempts[1:], strict=False):
            if previous.agent != current.agent:
                handoffs[(previous.agent, current.agent, tickets[ticket_id].key)] += 1
    return {
        "agents": rows,
        "handoffs": [
            {"from": pair[0], "to": pair[1], "ticket_key": pair[2], "count": count}
            for pair, count in sorted(handoffs.items(), key=lambda item: (-item[1], item[0]))
        ],
    }


def mission_agent_detail(mission_id: int, agent: str, autonomy: str) -> dict | None:
    """Everything the §15.4 agent panels need for one crew member, in the same batched queries as /agents."""
    tasks, tickets, sessions, messages, usage, providers = _mission_rows(mission_id)
    by_message, by_usage, plans = _indices(tasks, tickets, sessions, messages, usage)
    group = [t for t in tasks if t.agent == agent]
    members = _members(mission_id)
    member = members.get(agent)
    if not group and member is None:
        return None
    roster = agents.sync()
    who, label = _who(roster, agent, members)
    now = datetime.now(UTC)

    by_ticket: dict[int, list[AgentTask]] = defaultdict(list)
    for task in group:
        if task.ticket_id in tickets:
            by_ticket[task.ticket_id].append(task)
    worked = sorted(by_ticket)
    states = [tickets[tid].state for tid in worked]
    done = sum(1 for state in states if state == "done")
    failed = sum(1 for state in states if state == "changes_requested")
    active = sum(1 for state in states if state not in ("done", "changes_requested", "wont_do"))
    agent_usage = [event for task in group for event in _mine(by_usage, task)]
    cost, priced = _cost(agent_usage, providers)
    tokens = _tokens(agent_usage)
    seconds = sum(
        max(0.0, ((task.finished_at or now) - task.started_at).total_seconds())
        for task in group
        if task.started_at is not None
    )
    first = (min((t.started_at or t.created_at) for t in group) if group else member.created_at).isoformat()  # type: ignore[union-attr]
    running = [t for t in group if t.status in RUNNING]
    if any(t.status == "waiting" for t in running):
        status = "waiting"
    elif any(t.stalled for t in running):
        status = "stalled"
    elif running:
        status = "running"
    else:
        status = "idle"

    budget = []
    for task in running:
        spec_budget = (task.spec or {}).get("budget") or {}
        minutes = int(spec_budget.get("minutes") or settings.orchestra_task_minutes)
        token_budget = int(spec_budget.get("tokens") or 0)
        events = _mine(by_usage, task)
        used = sum(e.prompt_tokens + e.completion_tokens for e in events)
        elapsed = int((now - task.started_at).total_seconds()) if task.started_at else 0
        shares = [elapsed / (minutes * 60)] if minutes else []
        if token_budget:
            shares.append(used / token_budget)
        burn = round(max(shares), 3) if shares else 0.0
        budget.append(
            {
                "task_id": task.id,
                "ticket_key": tickets[task.ticket_id].key if task.ticket_id in tickets else "",
                "elapsed_s": elapsed,
                "budget_s": minutes * 60,
                "tokens_used": used,
                "tokens_budget": token_budget,
                "burn": burn,
                "at_risk": burn >= 0.9,
            }
        )

    ticket_rows = []
    for ticket_id in worked:
        ticket = tickets[ticket_id]
        attempts = sorted(by_ticket[ticket_id], key=lambda t: t.id)
        events = [event for task in attempts for event in _mine(by_usage, task)]
        ticket_cost, ticket_priced = _cost(events, providers)
        ticket_rows.append(
            {
                "key": ticket.key,
                "title": ticket.title,
                "state": ticket.state,
                "role": attempts[-1].role,
                "progress": _progress_dto(progress.progress(ticket, plans.get(ticket.id))),
                "points": progress.points(ticket),
                "cost_usd": round(ticket_cost, 6) if ticket_priced else None,
                "tokens": _tokens(events),
                "attempts": len(attempts),
                "updated_at": ticket.updated_at.isoformat(),
            }
        )

    live = []
    for task in running:
        session = sessions.get(task.session_id)
        plan = list(session.plan or []) if session else []
        done_steps = sum(1 for item in plan if isinstance(item, dict) and item.get("done"))
        pending = [str(item.get("text") or "") for item in plan if isinstance(item, dict) and not item.get("done")]
        current = pending[0] if pending else (str(plan[-1].get("text") or "") if plan else "")
        events = _mine(by_usage, task)
        spec_budget = (task.spec or {}).get("budget") or {}
        minutes = int(spec_budget.get("minutes") or settings.orchestra_task_minutes)
        token_budget = int(spec_budget.get("tokens") or 0)
        approvals = sum(
            1
            for message in _mine(by_message, task)
            if message.kind == "approval" and (message.data or {}).get("state") == "pending"
        )
        live.append(
            {
                "task_id": task.id,
                "session_id": task.session_id,
                "ticket_key": tickets[task.ticket_id].key if task.ticket_id in tickets else "",
                "role": task.role,
                "status": task.status,
                "plan": plan,
                "plan_done": done_steps,
                "plan_total": len(plan),
                "current_step": current,
                "elapsed_s": int((now - task.started_at).total_seconds()) if task.started_at else 0,
                "budget_s": minutes * 60,
                "tokens_used": sum(e.prompt_tokens + e.completion_tokens for e in events),
                "tokens_budget": token_budget,
                "last_tool": _last_tool(_mine(by_message, task)),
                "stalled": task.stalled,
                "approvals_pending": approvals,
            }
        )

    timeline, by_tool = [], {}
    for task in group:
        for message in _mine(by_message, task):
            if message.kind != "tool":
                continue
            data = message.data or {}
            ok = bool(data.get("ok", data.get("status") == "ok"))
            name = str(data.get("name") or "")
            if not name:
                continue
            timeline.append(
                {
                    "id": message.id,
                    "at": message.created_at.isoformat(),
                    "name": name,
                    "summary": (message.content or "")[:300],  # the Activity panel's one-line summary
                    "status": str(data.get("status") or ("ok" if ok else "error")),
                    "ok": ok,
                    "ms": int(data.get("ms") or 0),
                    "ticket_key": tickets[task.ticket_id].key if task.ticket_id in tickets else "",
                    "task_id": task.id,
                    "role": task.role,
                }
            )
            entry = by_tool.setdefault(name, {"calls": 0, "failures": 0, "ms": []})
            entry["calls"] += 1
            entry["failures"] += 0 if ok else 1
            entry["ms"].append(int(data.get("ms") or 0))
    by_tool_out = {
        name: {
            "calls": entry["calls"],
            "failures": entry["failures"],
            "avg_ms": round(sum(entry["ms"]) / len(entry["ms"])) if entry["ms"] else None,
        }
        for name, entry in sorted(by_tool.items())
    }
    timeline.sort(key=lambda row: (row["at"], row["id"]), reverse=True)
    timeline = timeline[:300]

    from app.features.terminals import recorder  # late: the terminals plugin is not needed to import this module

    session_ids = [task.session_id for task in group if task.session_id]
    terminal = recorder.read(session_ids) if session_ids else []

    per_model: dict[str, dict] = {}
    buckets: dict[datetime, dict] = {}
    for event in agent_usage:
        model = (
            f"{event.model or (providers[event.provider_id].default_model if event.provider_id in providers else '')}"
            f" · {providers[event.provider_id].name}"
            if event.provider_id in providers
            else event.model or "unknown"
        )
        slot = per_model.setdefault(model, {"calls": 0, "tokens": {"prompt": 0, "cached": 0, "completion": 0}, "cost": 0.0, "priced": True})
        slot["calls"] += 1
        slot["tokens"]["prompt"] += event.prompt_tokens
        slot["tokens"]["cached"] += event.cached_prompt_tokens
        slot["tokens"]["completion"] += event.completion_tokens
        one = pricing.cost_of(
            providers.get(event.provider_id),
            event.model,
            event.prompt_tokens,
            event.cached_prompt_tokens,
            event.completion_tokens,
            event.created_at,
        )
        if one is None:
            slot["priced"] = False
        else:
            slot["cost"] += one
        bucket = event.created_at.replace(minute=0, second=0, microsecond=0)
        point = buckets.setdefault(bucket, {"prompt": 0, "cached": 0, "completion": 0, "cost": 0.0, "priced": True})
        point["prompt"] += event.prompt_tokens
        point["cached"] += event.cached_prompt_tokens
        point["completion"] += event.completion_tokens
        if one is None:
            point["priced"] = False
        else:
            point["cost"] += one

    return {
        "agent": agent,
        "overview": {
            "emoji": "",
            "label": label if who else "Worker",
            "role": who.role if who else "a general worker",
            "autonomy": autonomy,
            "models": _models(agent_usage, providers),
            "status": status,
            "first_at": first,
            "totals": {
                "tickets": {"total": done + active + failed, "done": done, "active": active, "failed": failed},
                "tokens": tokens,
                "cost_usd": round(cost, 6) if priced else None,
                "seconds": round(seconds),
            },
            "success_rate": round(done / (done + failed), 4) if done + failed else None,
            "budget": budget,
        },
        "tickets": ticket_rows,
        "live": live,
        "tools": {"timeline": timeline, "by_tool": by_tool_out},
        "terminal": terminal,
        "cost": {
            "per_ticket": [
                {
                    "ticket_key": row["key"],
                    "tokens": row["tokens"],
                    "cost_usd": row["cost_usd"],
                    "attempts": row["attempts"],
                }
                for row in ticket_rows
            ],
            "per_model": [
                {
                    "model": model,
                    "calls": slot["calls"],
                    "tokens": slot["tokens"],
                    "cost_usd": round(slot["cost"], 6) if slot["priced"] else None,
                }
                for model, slot in sorted(per_model.items())
            ],
            "series": [
                {
                    "at": at.isoformat(),
                    "tokens": {"prompt": point["prompt"], "cached": point["cached"], "completion": point["completion"]},
                    "cost_usd": round(point["cost"], 6) if point["priced"] else None,
                }
                for at, point in sorted(buckets.items())
            ],
        },
    }


def attempt_numbers(tasks) -> dict[int, dict]:
    """tokens, cost and models for a set of attempts in two queries, for the ticket inspector's Attempts list."""
    session_ids = [t.session_id for t in tasks if t.session_id]
    if not session_ids:
        return {}
    with Session(engine) as s:
        usage = list(s.exec(select(UsageEvent).where(UsageEvent.session_id.in_(session_ids))).all())
        providers = {p.id: p for p in s.exec(select(Provider)).all()}
    by_session: dict[int, list[UsageEvent]] = defaultdict(list)
    for event in usage:
        by_session[event.session_id].append(event)
    out = {}
    for task in tasks:
        events = _mine(by_session, task)
        cost, priced = _cost(events, providers)
        out[task.id] = {
            "tokens": _tokens(events),
            "cost_usd": round(cost, 6) if priced else None,
            "models": _models(events, providers),
        }
    return out


def for_task(task: AgentTask) -> dict:
    """for_session for one task: a team member's chat holds many tasks, so its numbers are cut to this task's time."""
    if task.member_id is None:
        return for_session(task.session_id)
    if task.started_at is None:
        return for_session(None)
    return for_session(task.session_id, since=task.started_at, until=task.finished_at)


def for_session(session_id: int | None, since: datetime | None = None, until: datetime | None = None) -> dict:
    """Everything the viewport and the board show about one child chat. Zeroes for a task that has not started.

    `since`/`until` cut a team member's chat down to one task's rows (see for_task)."""
    zeros = {
        "steps": 0,
        "tool_calls": {},
        "tokens": {"prompt": 0, "cached": 0, "completion": 0},
        "cost_usd": 0.0,
        "models": [],
        "last_tool": "",
        "last_tool_name": "",
        "approvals_pending": 0,
        "max_steps": 0,
        "needs_you": False,
    }
    if not session_id:
        return zeros
    with Session(engine) as s:
        child = s.get(AgentSession, session_id)
        msg_query = select(AgentMessage).where(AgentMessage.session_id == session_id)
        use_query = select(UsageEvent).where(UsageEvent.session_id == session_id)
        if since is not None:
            msg_query = msg_query.where(AgentMessage.created_at >= since)
            use_query = use_query.where(UsageEvent.created_at >= since)
        if until is not None:
            msg_query = msg_query.where(AgentMessage.created_at <= until)
            use_query = use_query.where(UsageEvent.created_at <= until)
        msgs = s.exec(msg_query.order_by(AgentMessage.id)).all()
        usage = s.exec(use_query.order_by(UsageEvent.id)).all()
        names = {p.id: p for p in s.exec(select(Provider)).all()}

    tools = [m for m in msgs if m.kind == "tool" and m.data.get("name")]
    steps = sum(1 for m in msgs if m.kind == "assistant" and m.data.get("tool_calls"))
    last = tools[-1] if tools else None
    prompt = sum(u.prompt_tokens for u in usage)
    cached = sum(u.cached_prompt_tokens for u in usage)
    completion = sum(u.completion_tokens for u in usage)
    total, priced = 0.0, True
    for u in usage:
        cost = pricing.cost_of(names.get(u.provider_id), u.model, u.prompt_tokens, u.cached_prompt_tokens, u.completion_tokens, u.created_at)
        if cost is None:
            priced = False
        else:
            total += cost
    models = sorted({f"{u.model or (names[u.provider_id].default_model if u.provider_id in names else '')} · {names[u.provider_id].name}"
                     for u in usage if u.provider_id in names})
    pending = sum(1 for m in msgs if m.kind == "approval" and m.data.get("state") == "pending")
    profile = PROFILES.get(child.profile) if child else None
    return {
        "steps": steps,
        "tool_calls": dict(Counter(m.data["name"] for m in tools)),
        "tokens": {"prompt": prompt, "cached": cached, "completion": completion},
        "cost_usd": round(total, 6) if priced else None,
        "models": models,
        "last_tool": (last.content if last else "")[:200],
        "last_tool_name": str(last.data["name"]) if last else "",
        "approvals_pending": pending,
        "max_steps": (profile.max_steps if profile else 0) or settings.agent_max_steps,
        "needs_you": pending > 0,
    }
