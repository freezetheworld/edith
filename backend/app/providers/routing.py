"""Speed-aware provider routing: record every attempt, rank providers by how fast and reliable they have been lately.

Used by providers.stream() to order its fallbacks, and by the speed screen in Settings → AI providers.
"""

import re
import statistics
import time
from datetime import UTC, datetime, timedelta

import httpx
from sqlmodel import Session, func, select

from app.foundation.db import engine
from app.foundation.models import Meta, Provider, ProviderCall
from app.providers import data_policy

WINDOW = 20  # most recent attempts that count
UNKNOWN_TTFT = 4000  # a provider with no history sorts in the middle: worth trying, not worth trusting
COOLDOWN = {
    "quota": timedelta(minutes=30),
    "auth": timedelta(minutes=60),
    "invalid": timedelta(minutes=10),
    "server": timedelta(minutes=3),
    "network": timedelta(minutes=3),
    "slow": timedelta(minutes=5),
}
# A subscription that says it is out of usage is usually out for hours (a rolling window) or days (a weekly cap), so do not
# knock on its door every half hour: try the free providers meanwhile. One success clears it.
PAID_QUOTA_COOLDOWN = timedelta(hours=3)
FAST_MS, SLOW_MS = 1500, 5000


CONTEXT = re.compile(r"context|too long|too large|maximum.{0,20}tokens|token limit|max_tokens", re.I)
STATS_TTL = 30.0  # seconds a provider's stats are reused while it has no new attempt
_STATS: dict[int, tuple[float, int, dict]] = {}  # provider -> (when, its newest attempt id, stats)


def classify(exc: Exception) -> str:
    text = str(exc)
    if "did not answer" in text:
        return "slow"
    if isinstance(exc, httpx.HTTPError):
        return "network"
    m = re.search(r"\((\d{3})\)", text)
    code = int(m.group(1)) if m else 0
    if code in (402, 429):
        return "quota"
    if code == 404:
        return "invalid"  # the model or endpoint is not there: another provider may have it
    if code in (400, 413, 422):
        # The request itself was refused. Another provider may take it (a bigger window, a looser schema), but it says
        # nothing about this provider's health, so it never cools the provider down: one oversized prompt used to mark
        # every provider "down" for ten minutes, for every chat.
        return "context" if CONTEXT.search(text) else "request"
    if code >= 500:
        return "server"
    if "rejected the API key" in text or "sign in" in text.lower() or code in (401, 403):
        return "auth"
    return "other"


def record(
    provider_id: int,
    ok: bool,
    kind: str = "",
    ttft_ms: int = 0,
    total_ms: int = 0,
    out_tokens: int = 0,
    source: str = "chat",
) -> None:
    with Session(engine) as s:
        s.add(
            ProviderCall(
                provider_id=provider_id,
                ok=ok,
                kind=kind,
                ttft_ms=ttft_ms,
                total_ms=total_ms,
                out_tokens=out_tokens,
                source=source,
            )
        )
        s.commit()


def routing_mode(s: Session) -> str:
    row = s.get(Meta, "routing")
    return row.value if row and row.value in ("speed", "order") else "speed"


def set_routing_mode(s: Session, mode: str) -> None:
    row = s.get(Meta, "routing") or Meta(key="routing")
    row.value = mode
    s.add(row)
    s.commit()


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _cooldown_for(kind: str, paid: bool) -> timedelta | None:
    if paid and kind == "quota":
        return PAID_QUOTA_COOLDOWN
    return COOLDOWN.get(kind)


def stats_for(s: Session, provider_id: int) -> dict:
    provider = s.get(Provider, provider_id)
    paid = bool(provider and provider.plan == "paid")
    calls = s.exec(
        select(ProviderCall)
        .where(ProviderCall.provider_id == provider_id)
        .order_by(ProviderCall.id.desc())
        .limit(WINDOW)
    ).all()
    good = [c for c in calls if c.ok and c.ttft_ms > 0]
    ttft = int(statistics.median(c.ttft_ms for c in good)) if good else None
    total = int(statistics.median(c.total_ms for c in good)) if good else None
    rates = [
        c.out_tokens / max((c.total_ms - c.ttft_ms) / 1000, 0.05)
        for c in good
        if c.out_tokens >= 20 and c.total_ms > c.ttft_ms
    ]
    tok_s = round(statistics.median(rates), 1) if rates else None
    bad = next((c for c in calls if not c.ok), None)
    cooldown_until = None
    wait = _cooldown_for(bad.kind, paid) if bad else None
    if bad and wait and not any(c.ok and c.id > bad.id for c in calls):  # a later success clears it
        until = _aware(bad.created_at) + wait
        if until > _now():
            cooldown_until = until
    if cooldown_until:
        tier = "down"
    elif ttft is None:
        tier = "unknown"
    elif ttft < FAST_MS:
        tier = "fast"
    elif ttft < SLOW_MS:
        tier = "ok"
    else:
        tier = "slow"
    return {
        "provider_id": provider_id,
        "plan": provider.plan if provider else "free",
        "tier": tier,
        "ttft_ms": ttft,
        "total_ms": total,
        "tokens_per_s": tok_s,
        "success_rate": round(sum(c.ok for c in calls) / len(calls), 2) if calls else None,
        "samples": len(calls),
        "last_error": {"kind": bad.kind, "at": _aware(bad.created_at).isoformat()} if bad else None,
        "cooldown_until": cooldown_until.isoformat() if cooldown_until else None,
    }


def _cached_stats(s: Session, ids: list[int]) -> dict[int, dict]:
    """stats_for every provider, reusing a result for STATS_TTL seconds unless that provider has a newer attempt.
    One query finds the newest attempt per provider, instead of two queries per provider on every model call."""
    newest = dict(
        s.exec(
            select(ProviderCall.provider_id, func.max(ProviderCall.id))
            .where(ProviderCall.provider_id.in_(ids))
            .group_by(ProviderCall.provider_id)
        ).all()
    )
    now = time.monotonic()
    out: dict[int, dict] = {}
    for pid in ids:
        hit = _STATS.get(pid)
        last = newest.get(pid, 0)
        if hit and hit[1] == last and now - hit[0] < STATS_TTL:
            out[pid] = hit[2]
            continue
        out[pid] = stats_for(s, pid)
        _STATS[pid] = (now, last, out[pid])
    return out


def _rank(st: dict) -> tuple:
    """Lower is tried sooner: healthy before cooling down, then fastest first token, flaky ones a little later."""
    penalty = (1 - (st["success_rate"] if st["success_rate"] is not None else 1)) * 4000
    return (st["tier"] == "down", (st["ttft_ms"] if st["ttft_ms"] is not None else UNKNOWN_TTFT) + penalty)


def plan(s: Session, usable: list[Provider], requested: Provider, pinned: bool, prefer: str = "paid") -> list[int]:
    """The order to try providers in.

    Paid subscriptions come before free providers (prefer="paid", the default): the free ones are for when the paid ones are out of
    usage or down. prefer="free" turns that around for cheap work (a worker agent); prefer="any" ignores the plan and goes by speed.
    Providers cooling down (out of usage, bad key, failing) go after every healthy one, and those that may train on your prompts
    (app/providers/data_policy.py) after every clean one, so they run only when the clean ones are unavailable. Inside each group:
      pinned (the chat picked a provider): that one first unless it is cooling down, then the rest fastest first.
      mode "speed": fastest first token first.  mode "order": your default first, then list order.
    """
    pool = [p for p in usable if p.id != requested.id]
    pool.insert(0, requested)  # even when it is not "usable" (no key) it is still the one that was asked for
    st = _cached_stats(s, [p.id for p in pool])
    by_speed = routing_mode(s) == "speed" or pinned
    position = {p.id: i for i, p in enumerate(pool)}

    def key(p: Provider) -> tuple:
        within = _rank(st[p.id])[1] if by_speed else position[p.id]
        may_train = data_policy.rule_for(p.base_url, p.default_model) is not None
        return (st[p.id]["tier"] == "down", may_train, 0 if prefer == "any" else p.plan != prefer, within)

    others = sorted((p for p in pool if p.id != requested.id), key=key)
    if pinned:
        rest = [p.id for p in others]
        return [*rest, requested.id] if st[requested.id]["tier"] == "down" else [requested.id, *rest]
    return [p.id for p in sorted(pool, key=key)]
