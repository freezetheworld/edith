"""What every AI account has left: prepaid balances on API keys, and the usage windows of subscriptions you sign in to.

One shape for all of them, so the navbar can show them side by side:

    {id, name, base_url, auth: "key" | "oauth", plan, kind: "balance" | "subscription" | "usage",
     balances: [{currency, total, granted, topped_up, label}], windows: [{label, percent, resets_at, status, detail}],
     spend: [{label, usd, requests, input_tokens, output_tokens}], error, checked_at}

Sources (each called with the account's own key or sign-in, read-only, never a model call):
- DeepSeek and any provider with a balance endpoint: `/user/balance` per key (app/providers/endpoints.py).
- Z.ai Coding Plan: `/api/monitor/usage/quota/limit` (undocumented; what Z.ai's console shows).
- OpenCode Go: `/zen/go/v1/usage` with the OpenCode sign-in (rolling, weekly, monthly).
- Ollama Cloud: `/api/me` (plan) and `/api/usage` (spend per 24h / 7d / 30d).
- Claude subscription: `/api/oauth/usage` with Claude Code's own sign-in in ~/.claude/.credentials.json. The token is
  only read; Sanctuary never refreshes it, because a refresh rotates the token and would sign Claude Code out.

Results are cached for a minute: these are the owner's accounts, and a busy navbar must not hammer them.
"""

import asyncio
import json
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
from sqlmodel import Session, select

from app.foundation.db import engine
from app.foundation.models import Provider
from app.providers import client as svc
from app.providers import endpoints, keys, opencode_auth

TIMEOUT = 10
TTL = 60
CLAUDE_CREDS = Path.home() / ".claude/.credentials.json"
_cache: dict = {"at": 0.0, "data": None}
_lock = asyncio.Lock()


def _iso_ms(ms: int | float | None) -> str | None:
    return datetime.fromtimestamp(ms / 1000, UTC).isoformat() if ms else None


def _status(pct: float | None) -> str:
    if pct is None:
        return "unknown"
    return "limited" if pct >= 100 else "high" if pct >= 80 else "ok"


def _base(p: Provider | None, **kw) -> dict:
    row = {
        "id": f"provider-{p.id}" if p else kw.get("id", ""),
        "name": p.name if p else "",
        "base_url": p.base_url if p else "",
        "auth": "key",
        "plan": "",
        "kind": "usage",
        "balances": [],
        "windows": [],
        "spend": [],
        "error": "",
        "checked_at": datetime.now(UTC).isoformat(),
    }
    row.update(kw)
    return row


async def _get(client: httpx.AsyncClient, url: str, headers: dict) -> dict:
    r = await client.get(url, headers=headers)
    if r.status_code in (401, 403):
        raise RuntimeError("Sign-in or key was refused")
    r.raise_for_status()
    return r.json()


async def _balance(client, p: Provider, url: str) -> dict:
    row = _base(p, kind="balance", plan="Pay as you go")
    for k in keys.all_keys(p):
        b = await endpoints.balance(url, svc.decrypt(k.enc))
        if not b["ok"]:
            row["error"] = b["note"]
            continue
        for x in b["balances"]:
            row["balances"].append({**x, "label": k.label})
    return row


async def _zai(client, p: Provider) -> dict:
    host = p.base_url.split("/api/")[0]
    row = _base(p, kind="subscription", plan="Coding Plan")
    data = (await _get(client, f"{host}/api/monitor/usage/quota/limit", {"Authorization": svc.decrypt(p.api_key_enc)})).get("data") or {}
    if data.get("level"):
        row["plan"] = f"Coding Plan · {str(data['level']).title()}"
    # unit: 3 = hours, 5 = days, 6 = weeks (what the console labels them as); number is how many of them.
    units = {3: "hour", 4: "day", 5: "day", 6: "week"}
    secs = {"hour": 3600, "day": 86400, "week": 604800}
    for lim in data.get("limits") or []:
        unit = units.get(lim.get("unit"))
        n = lim.get("number") or 1
        span = ("Weekly" if n == 1 else f"{n}-week") if unit == "week" else f"{n}-{unit}" if unit else "Quota"
        kind = {"CREDIT_LIMIT": "credits", "TIME_LIMIT": "tool calls", "TOKENS_LIMIT": "tokens"}.get(lim.get("type"), "")
        used, total = lim.get("currentValue"), lim.get("usage")
        pct = float(lim.get("percentage") or 0)
        row["windows"].append({
            "label": f"{span} {kind}".strip(),
            "span_s": secs[unit] * n if unit else None,
            "percent": pct,
            "resets_at": _iso_ms(lim.get("nextResetTime")),
            "status": _status(pct),
            "detail": f"{lim.get('remaining', '?'):,} of {total:,} left" if isinstance(total, int) and isinstance(lim.get("remaining"), int) else (f"{used} used" if used is not None else ""),
        })
    return row


async def _opencode(client, p: Provider) -> dict:
    row = _base(p, auth="oauth", kind="subscription", plan="OpenCode Go")
    st = opencode_auth.status()
    if not st["signed_in"]:
        row["error"] = "Signed out of OpenCode" if not st["expired"] else "OpenCode sign-in expired"
        return row
    root = p.base_url.split("/inference/")[0] if "/inference/" in p.base_url else "https://opencode.ai"
    usage = (await _get(client, f"{root}/zen/go/v1/usage", {"Authorization": f"Bearer {opencode_auth.token()}"})).get("usage") or {}
    labels = {"rolling": ("5-hour", 5 * 3600), "weekly": ("Weekly", 7 * 86400), "monthly": ("Monthly", 30 * 86400)}
    for key, (label, span) in labels.items():
        w = usage.get(key)
        if not w:
            continue
        pct = float(w.get("percent") or 0)
        limited = w.get("status") == "rate-limited"
        row["windows"].append({
            "label": label,
            "span_s": span,
            "percent": 100.0 if limited else pct,
            "resets_at": w.get("resetsAt"),
            "status": "limited" if limited else _status(pct),
            "detail": "Out until reset" if limited else "",
        })
    return row


async def _ollama(client, p: Provider) -> dict:
    key = svc.decrypt(p.api_key_enc)
    head = {"Authorization": f"Bearer {key}"}
    row = _base(p, kind="usage", plan="Ollama Cloud")
    me = await client.post("https://ollama.com/api/me", headers=head)
    if me.status_code == 200:
        plan = (me.json().get("Plan") or "").title()
        row["plan"] = f"Ollama {plan}" if plan else row["plan"]
    for rng, label in (("24h", "24 hours"), ("7d", "7 days"), ("30d", "30 days")):
        t = (await _get(client, f"https://ollama.com/api/usage?range={rng}", head)).get("totals") or {}
        row["spend"].append({
            "label": label,
            "usd": t.get("usage_usd") or 0,
            "requests": t.get("request_count") or 0,
            "input_tokens": t.get("input_tokens") or 0,
            "cached_tokens": t.get("cached_input_tokens") or 0,
            "output_tokens": t.get("output_tokens") or 0,
        })
    # /api/balance: the plan's included credit for this billing period, plus credit bought on top.
    bal = await _get(client, "https://ollama.com/api/balance", head)
    inc, bought = bal.get("included") or {}, (bal.get("purchased") or {}).get("balance_usd") or 0
    left, allowance = inc.get("balance_usd"), inc.get("allowance_usd")
    if left is not None:
        row["kind"] = "balance"
        row["balances"].append({"currency": "USD", "total": f"{left + bought:.2f}", "granted": f"{left:.2f}", "topped_up": f"{bought:.2f}", "label": "Plan credit", "granted_label": "Included", "topped_up_label": "Purchased"})
    if left is not None and allowance:
        period = inc.get("period") or {}
        start, end = period.get("from"), period.get("until")
        span = (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds() if start and end else None
        pct = round(max(0.0, (allowance - left) / allowance * 100), 1)
        row["windows"].append({"label": "Monthly allowance", "span_s": span, "percent": pct, "resets_at": end, "status": _status(pct), "detail": f"${allowance - left:.2f} of ${allowance:.0f} used"})
    return row


def _claude_accounts() -> list[tuple[str, Path, str, bool]]:
    """(id, credentials file, row name, active) per Claude Code account (docs/49): `default` is ~/.claude, the others
    live in ~/.claude-accounts/<name>/. One account shows as plain "Claude", as before."""
    try:
        from app.features.claude import accounts  # the Claude plugin owns the accounts; without it, ~/.claude only
    except ImportError:
        return [("claude-subscription", CLAUDE_CREDS, "Claude", True)]
    names, active = accounts.names(), accounts.active()
    if len(names) == 1:
        return [("claude-subscription", accounts.config_dir(names[0]) / ".credentials.json", "Claude", True)]
    return [
        (
            "claude-subscription" if n == accounts.DEFAULT else f"claude-subscription-{n}",
            accounts.config_dir(n) / ".credentials.json",
            f"Claude · {n}{' (active)' if n == active else ''}",
            n == active,
        )
        for n in names
    ]


async def _claude(client, row_id: str = "claude-subscription", creds: Path = CLAUDE_CREDS, name: str = "Claude", active: bool = True) -> dict | None:
    if not creds.exists():
        return None
    try:
        cred = json.loads(creds.read_text()).get("claudeAiOauth") or {}
    except (OSError, ValueError):
        return None
    if not cred.get("accessToken"):
        return None
    plan = str(cred.get("subscriptionType") or "").title()
    row = _base(None, id=row_id, name=name, base_url="https://claude.ai", auth="oauth", kind="subscription", plan=f"Claude {plan}".strip())
    row["active"] = active
    if cred.get("expiresAt") and cred["expiresAt"] / 1000 < time.time():
        row["error"] = "Sign-in expired. Run Claude Code once, or log in again in Settings → Claude accounts."
        return row
    data = await _get(client, "https://api.anthropic.com/api/oauth/usage", {"Authorization": f"Bearer {cred['accessToken']}", "anthropic-beta": "oauth-2025-04-20"})
    week = 7 * 86400
    names = {"five_hour": ("5-hour session", 5 * 3600), "seven_day": ("Weekly", week), "seven_day_opus": ("Weekly · Opus", week), "seven_day_sonnet": ("Weekly · Sonnet", week)}
    for key, (label, span) in names.items():
        w = data.get(key)
        if not isinstance(w, dict) or w.get("utilization") is None:
            continue
        pct = float(w["utilization"])
        row["windows"].append({
            "label": label,
            "span_s": span,
            "percent": pct,
            "resets_at": w.get("resets_at"),
            "status": "limited" if w.get("locked_reason") else _status(pct),
            "detail": w.get("locked_reason") or "",
        })
    extra = data.get("extra_usage")
    if isinstance(extra, dict) and extra.get("is_enabled"):
        used, limit = extra.get("used_credits"), extra.get("monthly_limit")
        if used is not None and limit:
            pct = float(extra.get("utilization") or used / limit * 100)
            row["windows"].append({"label": "Extra usage", "percent": pct, "resets_at": None, "status": _status(pct), "detail": f"${used / 100:.2f} of ${limit / 100:.2f}"})
    return row


async def _one(client, coro, fallback: dict) -> dict | None:
    try:
        return await coro
    except Exception as exc:  # one account failing must not hide the others
        fallback["error"] = str(exc)[:160] or type(exc).__name__
        return fallback


async def collect(refresh: bool = False) -> dict:
    async with _lock:
        if not refresh and _cache["data"] and time.time() - _cache["at"] < TTL:
            return _cache["data"]
        with Session(engine) as s:
            providers = s.exec(select(Provider).order_by(Provider.id)).all()
        jobs = []
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            for p in providers:
                url = p.base_url
                if opencode_auth.uses_login(url):
                    jobs.append(_one(client, _opencode(client, p), _base(p, auth="oauth", kind="subscription", plan="OpenCode Go")))
                elif not p.api_key_enc:
                    continue
                elif "z.ai" in url or "bigmodel.cn" in url:
                    jobs.append(_one(client, _zai(client, p), _base(p, kind="subscription", plan="Coding Plan")))
                elif "ollama.com" in url:
                    jobs.append(_one(client, _ollama(client, p), _base(p, plan="Ollama Cloud")))
                elif bal := endpoints.balance_url(p):
                    jobs.append(_one(client, _balance(client, p, bal), _base(p, kind="balance")))
            for row_id, creds, name, active in _claude_accounts():
                jobs.append(_one(client, _claude(client, row_id, creds, name, active), _base(None, id=row_id, name=name, base_url="https://claude.ai", auth="oauth", kind="subscription")))
            rows = [r for r in await asyncio.gather(*jobs) if r]
        order = {"subscription": 0, "balance": 1, "usage": 2}
        rows.sort(key=lambda r: (order.get(r["kind"], 9), r["name"]))
        _cache.update(at=time.time(), data={"accounts": rows, "checked_at": datetime.now(UTC).isoformat()})
        return _cache["data"]
