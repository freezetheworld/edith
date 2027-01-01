"""Every endpoint a provider has that Sanctuary knows about or uses: chat, models, balance, pricing, status, docs.

Known providers have a hand-checked list (DeepSeek first). Every other provider gets one derived from its address
(chat and models) plus wherever its prices come from (app/providers/price_sources.py). The owner can register more
endpoints of their own on a provider. `check()` calls each endpoint safely (never a chat request, which would cost
money) and reports status, time and what it found. `balance()` asks every key of a provider for its balance where the
provider has a balance endpoint.
"""

import time
from collections.abc import Callable
from dataclasses import asdict, dataclass

import httpx

from app.providers import price_sources

TIMEOUT = 15


@dataclass(frozen=True)
class Endpoint:
    id: str
    kind: str  # chat | models | balance | pricing | status | docs | other
    label: str
    url: str
    method: str = "GET"
    auth: bool = False  # sends the provider's key
    purpose: str = ""  # what Sanctuary uses it for, in plain words
    source: str = "known"  # known (registered by hand) | derived (from the address) | yours (added by the owner)
    checkable: bool = True  # chat endpoints are not probed: a real call costs money


def _deepseek(base: str) -> list[Endpoint]:
    return [
        Endpoint("chat", "chat", "Chat completions", f"{base}/chat/completions", "POST", True, "Every message EDITH sends to this provider", checkable=False),
        Endpoint("models", "models", "Models", f"{base}/models", "GET", True, "The model list in the picker, with names and context windows"),
        Endpoint("balance", "balance", "Account balance", f"{base}/user/balance", "GET", True, "The balance of each key, under Keys and accounts"),
        Endpoint("anthropic", "chat", "Anthropic-format API", f"{base}/anthropic", "POST", True, "Not used: the same models in Anthropic's message format", checkable=False),
        Endpoint("pricing", "pricing", "Pricing page", "https://api-docs.deepseek.com/quick_start/pricing/", purpose="Prices per model and the peak hours (Find prices)"),
        Endpoint("limits", "docs", "Rate limits", "https://api-docs.deepseek.com/quick_start/rate_limit/", purpose="Concurrency limits per model"),
        Endpoint("updates", "docs", "Change log", "https://api-docs.deepseek.com/updates/", purpose="New and retired models"),
        Endpoint("status", "status", "Status page", "https://status.deepseek.com/", purpose="Outages, when the provider is down"),
    ]


def _zai(base: str) -> list[Endpoint]:
    host = base.split("/api/")[0]  # the Anthropic face sits beside /api/coding/paas/v4, not under it
    return [
        Endpoint("chat", "chat", "Chat completions", f"{base}/chat/completions", "POST", True, "Every message EDITH sends to this provider", checkable=False),
        Endpoint("models", "models", "Models", f"{base}/models", "GET", True, "The model list in the picker, with names and context windows"),
        Endpoint("anthropic", "chat", "Anthropic-format API", f"{host}/api/anthropic", "POST", True, "Not used: the same models in Anthropic's message format", checkable=False),
        Endpoint("quota", "other", "Session and weekly quota", f"{host}/api/monitor/usage/quota/limit", "GET", True, "Usage left on the Coding Plan, as Z.ai's console shows it (undocumented)"),
        Endpoint("pricing", "pricing", "Pricing page", "https://docs.z.ai/guides/overview/pricing", purpose="Prices per model"),
        Endpoint("plan", "docs", "Coding Plan", "https://docs.z.ai/devpack/overview", purpose="Plan credits, limits and peak hours"),
        Endpoint("limits", "docs", "Rate limits", "https://docs.z.ai/devpack/usage-policy", purpose="Concurrency and fair-use limits"),
        Endpoint("docs", "docs", "API documentation", "https://docs.z.ai/", purpose="API reference, errors and guides"),
    ]


def _opencode(base: str) -> list[Endpoint]:
    """OpenCode's gateway speaks OpenAI, Anthropic and Responses; the plan (Go or pay-as-you-go) is in the base path."""
    root = base.removesuffix("/openai/v1").removesuffix("/anthropic/v1").rstrip("/")
    return [
        Endpoint("chat", "chat", "Chat completions", f"{root}/openai/v1/chat/completions", "POST", True, "Every message EDITH sends to this provider", checkable=False),
        Endpoint("models", "models", "Models", f"{root}/v1/models", "GET", True, "The model list in the picker"),
        Endpoint("anthropic", "chat", "Anthropic-format API", f"{root}/anthropic/v1/messages", "POST", True, "Not used: the same models in Anthropic's message format", checkable=False),
        Endpoint("responses", "chat", "OpenAI Responses API", f"{root}/openai/v1/responses", "POST", True, "Not used: OpenAI's newer Responses format", checkable=False),
        Endpoint("usage", "docs", "Usage limits", "https://opencode.ai/console/go", purpose="Requests and monthly usage left"),
        Endpoint("docs", "docs", "Go documentation", "https://opencode.ai/docs/go", purpose="Endpoints, models and privacy"),
        Endpoint("status", "status", "Status page", "https://status.opencode.ai/", purpose="Outages, when the provider is down"),
    ]


KNOWN: dict[str, Callable[[str], list[Endpoint]]] = {
    "api.deepseek.com": _deepseek,
    "api.z.ai": _zai,
    "opencode.ai": _opencode,
}


def _derived(base: str) -> list[Endpoint]:
    out = [
        Endpoint("chat", "chat", "Chat completions", f"{base}/chat/completions", "POST", True, "Every message EDITH sends to this provider", "derived", False),
        Endpoint("models", "models", "Models", f"{base}/models", "GET", True, "The model list in the picker, and prices where the list carries them", "derived"),
    ]
    page = next((v for host, v in price_sources.PAGES.items() if host in base), None)
    if page:
        out.append(Endpoint("pricing", "pricing", "Pricing page", page[0], purpose="Prices and peak hours", source="derived"))
    elif "openrouter.ai" not in base:
        out.append(
            Endpoint("estimate", "pricing", "OpenRouter catalogue", "https://openrouter.ai/api/v1/models",
                     purpose="Estimated prices by model name, when the provider lists none", source="derived")
        )  # fmt: skip
    return out


def for_provider(p) -> list[Endpoint]:
    base = (p.base_url or "").rstrip("/")
    known = next((build for host, build in KNOWN.items() if host in base), None)
    listed = known(base) if known else _derived(base)
    yours = [
        Endpoint(str(e.get("id")), str(e.get("kind") or "other"), str(e.get("label") or "Endpoint"), str(e.get("url")),
                 str(e.get("method") or "GET"), bool(e.get("auth")), str(e.get("purpose") or ""), "yours")
        for e in (getattr(p, "endpoints", None) or []) if e.get("url")
    ]  # fmt: skip
    return [*listed, *yours]


def balance_url(p) -> str | None:
    return next((e.url for e in for_provider(p) if e.kind == "balance"), None)


def public(p) -> list[dict]:
    checks = getattr(p, "endpoint_checks", None) or {}
    return [{**asdict(e), "last_check": checks.get(e.id)} for e in for_provider(p)]


def _summary(kind: str, r: httpx.Response, data: object = None) -> str:
    """One line on what the endpoint answered, for the Endpoints tab."""
    if r.status_code >= 400:
        return f"HTTP {r.status_code}"
    if data is None:
        try:
            data = r.json()
        except ValueError:
            return f"{len(r.content) // 1024 or 1} KB page" if kind in ("pricing", "status", "docs") else "answered"
    if isinstance(data, dict) and data.get("success") is False:  # some APIs answer 200 with the error inside
        return str(data.get("msg") or data.get("message") or "refused")[:80]
    if kind == "models":
        items = data.get("data", data) if isinstance(data, dict) else data
        return f"{len(items)} models" if isinstance(items, list) else "answered"
    if kind == "balance" and isinstance(data, dict):
        infos = data.get("balance_infos") or []
        return ", ".join(f"{i.get('total_balance')} {i.get('currency')}" for i in infos) or "no balance listed"
    if kind == "pricing" and isinstance(data, (dict, list)):
        return f"{len(price_sources.parse_model_list(data))} models priced"
    if isinstance(data, dict) and isinstance(data.get("data"), dict):  # Z.ai's quota: one entry per window
        limits = data["data"].get("limits")
        spans = {3: "session", 6: "weekly"}
        used = [
            f"{spans.get(lim.get('unit'), '')} {lim['percentage']}% used".strip()
            for lim in limits or []
            if isinstance(lim, dict) and "percentage" in lim
        ]
        if used:
            return " · ".join(used)
    return "answered"


async def check(p, key: str) -> dict[str, dict]:
    """Call every endpoint that can be called for free. Returns {endpoint id: {ok, status, ms, note, at}}."""
    out: dict[str, dict] = {}
    async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=True, headers=price_sources.UA) as client:
        for e in for_provider(p):
            if not e.checkable:
                continue
            t0 = time.monotonic()
            try:
                r = await client.request(e.method, e.url, headers={**price_sources.UA, **({"Authorization": f"Bearer {key}"} if e.auth and key else {})})
                try:
                    data: object = r.json()
                except ValueError:
                    data = None
                note = _summary(e.kind, r, data)
                if e.kind == "pricing" and r.status_code < 400 and "<table" in r.text:
                    page = next((v for host, v in price_sources.PAGES.items() if host in (p.base_url or "")), None)
                    if page:
                        found = page[1](r.text)
                        note = f"{len(found.models)} models priced" + (", peak hours found" if found.schedule else "")
                refused = isinstance(data, dict) and data.get("success") is False
                out[e.id] = {"ok": r.status_code < 400 and not refused, "status": r.status_code, "ms": int((time.monotonic() - t0) * 1000), "note": note, "at": time.time()}
            except httpx.HTTPError as exc:
                out[e.id] = {"ok": False, "status": None, "ms": int((time.monotonic() - t0) * 1000), "note": str(exc)[:120] or type(exc).__name__, "at": time.time()}
    return out


async def balance(url: str, key: str) -> dict:
    """One key's balance: {ok, available, balances: [{currency, total, granted, topped_up}], note}."""
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            r = await client.get(url, headers={"Authorization": f"Bearer {key}"})
        if r.status_code >= 400:
            return {"ok": False, "available": None, "balances": [], "note": f"HTTP {r.status_code}"}
        data = r.json()
    except (httpx.HTTPError, ValueError) as exc:
        return {"ok": False, "available": None, "balances": [], "note": str(exc)[:120] or "no answer"}
    return {
        "ok": True,
        "available": data.get("is_available"),
        "balances": [
            {"currency": b.get("currency"), "total": b.get("total_balance"), "granted": b.get("granted_balance"), "topped_up": b.get("topped_up_balance")}
            for b in data.get("balance_infos") or []
        ],
        "note": "",
    }
