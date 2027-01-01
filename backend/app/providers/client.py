"""AI providers: the one place any Sanctuary agent gets a model from.

    from app.providers import chat
    reply = await chat(messages, provider_id=job.provider_id, model=job.model)

`provider_id=None` means the default provider. Keys are encrypted at rest and never leave this module in plain text
except in the request to the provider itself.
"""

import asyncio
import contextlib
import json
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlparse

import httpx
from cryptography.fernet import Fernet, InvalidToken
from sqlmodel import Session, col, func, select

from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import Meta, Provider, UsageEvent
from app.providers import catalog, data_policy, keys, opencode_auth, pricing, routing

KEY_FILE = Path(".secret.key")


class ProviderError(Exception):
    def __init__(self, message: str = "", failover: bool = False):
        super().__init__(message)
        self.failover = failover  # quota, rate limit, outage or bad key: another provider may succeed


def _fernet() -> Fernet:
    key = settings.secret_key
    if not key:
        if not KEY_FILE.exists():
            KEY_FILE.write_bytes(Fernet.generate_key())
            KEY_FILE.chmod(0o600)
        key = KEY_FILE.read_text().strip()
    return Fernet(key.encode())


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode() if value else ""


def decrypt(value: str) -> str:
    try:
        return _fernet().decrypt(value.encode()).decode() if value else ""
    except InvalidToken as exc:
        raise ProviderError("The stored key can't be read. Enter the API key for this provider again.") from exc


def key_for(p: Provider, key_id: str | None = None) -> str:
    """The credential to send: the OpenCode account login for OpenCode Go, otherwise one of the saved API keys (the
    named one, or the first that is enabled and not resting)."""
    if opencode_auth.uses_login(p.base_url):
        tok = opencode_auth.token()
        if not tok:
            raise ProviderError(f"{p.name}: sign in to OpenCode in Settings → AI providers.", failover=True)
        return tok
    pool = keys.all_keys(p) if key_id else keys.usable(p)
    chosen = next((k for k in pool if key_id is None or k.id == key_id), None)
    return decrypt(chosen.enc) if chosen else ""


# Providers that want the model's earlier reasoning sent back with tool calls (DeepSeek's thinking mode requires it, and
# without it the model rebuilds its whole line of thought on every step). Everyone else gets no reasoning_content key.
REASONING_BACK = ("api.deepseek.com",)


def _clean(messages: list[dict], base_url: str = "") -> list[dict]:
    """Strict providers (Cloudflare) reject a null content on an assistant message that carries tool calls. "" is accepted
    everywhere. reasoning_content is kept only for providers that take it back."""
    keep = any(host in (base_url or "") for host in REASONING_BACK)
    out = []
    for m in messages:
        if m.get("content") is None:
            m = {**m, "content": ""}
        if "reasoning_content" in m and not keep:
            m = {k: v for k, v in m.items() if k != "reasoning_content"}
        out.append(m)
    return out


REASONING_KEYS = ("reasoning_content", "reasoning", "thinking")


def _reasoning(delta: dict) -> str:
    """The hidden "thinking" some models stream before their answer: Z.ai/DeepSeek use reasoning_content,
    others reasoning or thinking. It is shown live, never stored as part of the reply."""
    for key in REASONING_KEYS:
        value = delta.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def _usable(p: Provider) -> bool:
    """Worth trying as a fallback: has a key or a live sign-in, or is a local server that needs none."""
    if opencode_auth.uses_login(p.base_url):
        return bool(opencode_auth.token())
    return bool(keys.usable(p)) or "localhost" in p.base_url or "127.0.0.1" in p.base_url


def _selectable(p: Provider) -> bool:
    """Worth showing as a choice in the picker. A keyless provider on a local or private address (an Ollama server on
    the LAN or a VPN needs no key) can be picked and pinned, while Auto routing still uses `_usable`,
    so it never becomes a silent fallback."""
    if _usable(p):
        return True
    host = urlparse(p.base_url).hostname or ""
    try:
        return not ip_address(host).is_global  # private, loopback, link-local or CGNAT (Tailscale)
    except ValueError:
        return host.endswith((".local", ".internal", ".lan", ".home"))


def public(p: Provider) -> dict:
    """What the API returns: never the key itself."""
    data = p.model_dump(exclude={"api_key_enc", "extra_keys", "endpoint_checks"})
    data["has_key"] = bool(keys.all_keys(p))
    data["keys"] = keys.public(p)  # labels, last four, enabled, resting: never the keys
    data["data_use"] = data_policy.provider_flag(p.base_url)  # every model may train on your prompts
    data["data_use_models"] = data_policy.models_flag(p.base_url)  # only some models (e.g. the free ones) may
    # Peak or off-peak right now, until when, and the current price of every model it lists (estimates marked).
    listed = (_models_cache.get((p.id, p.base_url)) or (0, {}))[1].get("models") or []
    data["pricing_now"] = pricing.now_view(p, listed=list(listed))
    if opencode_auth.uses_login(p.base_url):
        data["auth"] = "login"
        data["login"] = opencode_auth.status()
    else:
        data["auth"] = "key"
    return data


def resolve(session: Session, provider_id: int | None) -> Provider:
    provider = session.get(Provider, provider_id) if provider_id else None
    provider = provider or session.exec(select(Provider).where(Provider.is_default)).first()
    provider = provider or session.exec(select(Provider).order_by(Provider.id)).first()
    if not provider:
        raise ProviderError("No AI provider is set up. Add one in Settings → AI providers.")
    return provider


PLANS = ("paid", "free")
SUBSCRIPTIONS = ("Z.ai GLM", "OpenCode Go")  # the paid subscriptions known when plans were introduced


def seed_plans() -> None:
    """Once: mark the subscriptions you pay for as "paid" (everything else stays "free"). Change them in Settings."""
    with Session(engine) as s:
        if s.get(Meta, "plans_seeded"):
            return
        for p in s.exec(select(Provider).where(col(Provider.name).in_(SUBSCRIPTIONS))).all():
            p.plan = "paid"
            s.add(p)
        s.add(Meta(key="plans_seeded", value="1"))
        s.commit()


def seed_from_env() -> None:
    """First run only: turn GLM_API_KEY into a provider so jobs work before anyone opens Settings."""
    if not settings.agent_api_key:
        return
    with Session(engine) as s:
        if s.exec(select(Provider)).first():
            return
        s.add(
            Provider(
                name="Z.ai GLM",
                base_url=settings.agent_base_url,
                api_key_enc=encrypt(settings.agent_api_key),
                key_hint=settings.agent_api_key[-4:],
                default_model=settings.agent_model,
                is_default=True,
            )
        )
        s.commit()


_CLIENTS: dict[tuple[int, str], httpx.AsyncClient] = {}


def is_local(base_url: str) -> bool:
    """A provider on this machine or its private network (Ollama, LM Studio, a llama.cpp box on the LAN)."""
    host = (urlparse(base_url).hostname or "").lower()
    if host in ("localhost", "host.docker.internal") or host.endswith(".local"):
        return True
    try:
        ip = ip_address(host)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private


def _client(base_url: str) -> httpx.AsyncClient:
    """One pooled client per provider (and event loop), so a model call reuses the TCP+TLS connection instead of a
    fresh handshake every step. The read timeout (120 s) is per chunk: silence, not a long answer, ends a call.
    Every model call passes here, so local-only mode (docs/53 Phase 9) is enforced here."""
    if settings.local_only and not is_local(base_url):
        raise ProviderError(
            f"Local-only mode: {urlparse(base_url).hostname} is not on this machine or its network, so nothing is sent "
            "to it. Add a local provider (Ollama) or switch local-only off.",
            failover=True,
        )
    loop = id(asyncio.get_running_loop())
    key = (loop, base_url.rstrip("/"))
    client = _CLIENTS.get(key)
    if client is None or client.is_closed:
        for old in [k for k in _CLIENTS if k[0] != loop]:  # clients of an event loop that is gone (tests) are dropped
            _CLIENTS.pop(old, None)
        client = httpx.AsyncClient(
            timeout=httpx.Timeout(120, connect=15),
            limits=httpx.Limits(max_connections=32, max_keepalive_connections=8, keepalive_expiry=90),
        )
        _CLIENTS[key] = client
    return client


async def close_clients() -> None:
    """Close the pooled connections (app shutdown)."""
    for client in list(_CLIENTS.values()):
        with contextlib.suppress(Exception):
            await client.aclose()
    _CLIENTS.clear()


def _endpoint(base_url: str, path: str) -> str:
    return base_url.rstrip("/") + path


_BILLABLE = func.coalesce(
    func.sum(UsageEvent.prompt_tokens - UsageEvent.cached_prompt_tokens + UsageEvent.completion_tokens), 0
)


def tokens_used(session_id: int) -> int:
    """What a chat has spent: everything except prompt tokens served from cache, which cost a fraction. Summed in SQL."""
    with Session(engine) as s:
        return int(s.exec(select(_BILLABLE).where(UsageEvent.session_id == session_id)).one())


def tokens_today() -> int:
    start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    with Session(engine) as s:
        return int(s.exec(select(_BILLABLE).where(UsageEvent.created_at >= start)).one())


def cached_tokens(usage: dict) -> int:
    """Prompt tokens read from the provider's cache. Cache writes do not count: they cost more, not less."""
    details = usage.get("prompt_tokens_details") or {}
    return int(
        details.get("cached_tokens") or usage.get("prompt_cache_hit_tokens") or usage.get("cache_read_input_tokens") or 0
    )


def record_usage(
    provider_id: int | None,
    model: str,
    prompt: int,
    completion: int,
    latency_ms: int,
    estimated: bool,
    session_id: int | None,
    cached_prompt: int = 0,
    purpose: str = "chat",
) -> None:
    with Session(engine) as s:
        s.add(
            UsageEvent(
                session_id=session_id,
                provider_id=provider_id,
                model=model,
                prompt_tokens=prompt,
                completion_tokens=completion,
                cached_prompt_tokens=cached_prompt,
                latency_ms=latency_ms,
                estimated=estimated,
                purpose=purpose,
            )
        )
        s.commit()


async def stream(
    messages: list[dict],
    provider_id: int | None = None,
    model: str = "",
    tools: list[dict] | None = None,
    temperature: float = 0.2,
    session_id: int | None = None,
    prefer: str = "paid",
    reasoning: str = "",
    purpose: str = "chat",
    strict: bool = False,
) -> AsyncIterator[tuple[str, object]]:
    """Auto-routing: try the chosen provider, then the others when it is out of quota or down.

    Only fails over before any output was produced, so a reply is never half one model and half another.
    strict (a chat the person pinned to a model, Auto off): only that provider, even when it is down; its own spare keys
    may still take over, but the error reaches the chat instead of another model quietly answering.
    """
    with Session(engine) as s:
        first = resolve(s, provider_id)
        usable = [p for p in s.exec(select(Provider).order_by(Provider.id)).all() if _usable(p)]
        strict = strict and bool(provider_id)
        order = [first.id] if strict else routing.plan(s, usable, first, pinned=bool(provider_id), prefer=prefer)
    by_id = {p.id: p for p in [first, *usable]}
    names = {pid: p.name for pid, p in by_id.items()}
    fell_back: list[dict] = []  # providers tried and abandoned for this reply, shown next to the answer
    last: Exception | None = None
    for pid in order:
        p = by_id.get(pid)
        pool = [k.id for k in keys.usable(p)] if p and not opencode_auth.uses_login(getattr(p, "base_url", "")) else []
        labels = {k.id: k.label for k in keys.all_keys(p)} if p else {}
        for turn, key_id in enumerate(pool or [None]):
            started = False
            t0 = time.monotonic()
            ttft = 0
            tokens = 0
            try:
                async for item in _stream_one(
                    messages,
                    pid,
                    model if pid == first.id else "",
                    tools,
                    temperature,
                    session_id,
                    **({"reasoning": reasoning} if reasoning else {}),
                    **({"purpose": purpose} if purpose != "chat" else {}),
                    **({"key_id": key_id, "key_label": labels.get(key_id, "")} if key_id and len(pool) > 1 else {}),
                ):
                    if item[0] == "route":
                        yield "route", {**item[1], "fell_back": list(fell_back)}  # type: ignore[dict-item]
                        continue
                    if item[0] == "delta":
                        # Only words the person saw pin the reply to this provider. Hidden reasoning, or tool calls still
                        # being assembled, are not an answer yet: if the provider dies now, the next one can take over.
                        started = True
                    if not ttft and item[0] != "route":
                        # First sign of life, words or not: a model may compose tool calls or think for a long time
                        # before the first word, and the speed stats should not call that silence.
                        ttft = max(int((time.monotonic() - t0) * 1000), 1)
                    if item[0] == "done":
                        done = item[1]
                        tokens = (
                            len(done.get("content") or "")
                            + sum(len(c["function"]["arguments"]) for c in done.get("tool_calls") or [])
                        ) // 4
                    yield item
                if key_id:
                    keys.wake(pid, key_id)
                routing.record(pid, True, ttft_ms=ttft, total_ms=int((time.monotonic() - t0) * 1000), out_tokens=tokens)
                return
            except (ProviderError, httpx.HTTPError) as exc:
                kind = routing.classify(exc)
                if started or (isinstance(exc, ProviderError) and not exc.failover):
                    routing.record(pid, False, kind=kind, total_ms=int((time.monotonic() - t0) * 1000))
                    raise
                last = exc
                if key_id and kind in keys.KEY_KINDS:
                    keys.rest(p, key_id, kind)  # this account is out; the next key of the same provider may not be
                    if turn < len(pool) - 1:
                        yield (
                            "fallback",
                            {
                                "provider": f"{names.get(pid, f'#{pid}')} · {labels.get(key_id, 'key')}",
                                "kind": kind,
                                "message": f"Trying the next key. {(str(exc) or 'failed')[:120]}",
                                "next_key": True,
                            },
                        )
                        continue
                routing.record(pid, False, kind=kind, total_ms=int((time.monotonic() - t0) * 1000))
                if strict:
                    chosen = model or (p.default_model if p else "")
                    raise ProviderError(
                        f"{(str(exc) or 'The provider failed.').rstrip()} This chat is pinned to {names.get(pid, 'its provider')}"
                        f"{f' · {chosen}' if chosen else ''}, so it did not switch. Try again, pick another model, "
                        "or turn on Auto to move to the next working model."
                    ) from exc
                fell_back.append({"provider": names.get(pid, f"#{pid}"), "kind": kind})
                yield (
                    "fallback",
                    {"provider": names.get(pid, f"#{pid}"), "kind": kind, "message": (str(exc) or "failed")[:160]},
                )
                break
    assert last is not None
    raise last


async def _stream_one(
    messages: list[dict],
    provider_id: int | None = None,
    model: str = "",
    tools: list[dict] | None = None,
    temperature: float = 0.2,
    session_id: int | None = None,
    reasoning: str = "",
    purpose: str = "chat",
    key_id: str | None = None,
    key_label: str = "",
) -> AsyncIterator[tuple[str, object]]:
    """One provider, streamed: yields ("delta", text) as it is written and finally ("done", assistant_message)."""
    with Session(engine) as s:
        p = resolve(s, provider_id)
        base_url, key, chosen, name, used_id = (
            p.base_url,
            key_for(p, key_id),
            model or p.default_model,
            p.name,
            p.id,
        )
    if not chosen:
        raise ProviderError(f"{name} has no default model. Pick one in Settings → AI providers.")
    rule = data_policy.rule_for(base_url, chosen)
    yield (
        "route",
        {
            "provider_id": used_id,
            "provider": name,
            "model": chosen,
            **({"key": key_label} if key_label else {}),  # which of the provider's keys answered, when it has several
            "trains": bool(rule),
            "trains_note": rule.note if rule else "",
        },
    )
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    if "opencode.ai" in base_url:  # OpenCode's gateway routes by session and rejects requests without one
        headers["x-opencode-session"] = f"sanctuary-{session_id or 0}"
    body: dict = {
        "model": chosen,
        "messages": _clean(messages, base_url),
        "temperature": temperature,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    body |= catalog.reasoning_body(base_url, chosen, reasoning)
    started = time.monotonic()
    usage: dict = {}
    if tools:
        body |= {"tools": tools, "tool_choice": "auto"}
    content: list[str] = []
    calls: dict[int, dict] = {}
    deadline: asyncio.Timeout | None = None
    try:
        client = _client(base_url)
        async with asyncio.timeout(settings.first_token_s) as deadline:
            async with client.stream("POST", _endpoint(base_url, "/chat/completions"), headers=headers, json=body) as r:
                if r.status_code in (401, 403):
                    raise ProviderError(f"{name} rejected the API key.", failover=True)
                if r.status_code >= 400:
                    detail = (await r.aread()).decode(errors="replace")[:160]
                    raise ProviderError(
                        f"{name} returned an error ({r.status_code}). {detail}",
                        failover=r.status_code in (400, 402, 404, 408, 413, 422, 429) or r.status_code >= 500,
                    )
                async for line in r.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    deadline.reschedule(None)  # it is talking: from here the normal read timeout applies
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        break
                    try:
                        chunk = json.loads(payload)
                    except json.JSONDecodeError:
                        continue
                    usage = chunk.get("usage") or usage
                    delta = (chunk.get("choices") or [{}])[0].get("delta") or {}
                    thought = _reasoning(delta)
                    if thought:
                        yield "reasoning", thought
                    if delta.get("content"):
                        content.append(delta["content"])
                        yield "delta", delta["content"]
                    for tc in delta.get("tool_calls") or []:
                        c = calls.setdefault(
                            tc.get("index", 0),
                            {"id": "", "type": "function", "function": {"name": "", "arguments": ""}},
                        )
                        c["id"] = tc.get("id") or c["id"]
                        fn = tc.get("function") or {}
                        c["function"]["name"] += fn.get("name") or ""
                        c["function"]["arguments"] += fn.get("arguments") or ""
    except TimeoutError as exc:
        if (
            deadline is not None and deadline.expired()
        ):  # nothing arrived in time; later stalls are the read timeout's job
            raise ProviderError(f"{name} did not answer within {settings.first_token_s}s.", failover=True) from exc
        raise
    ordered = [calls[i] for i in sorted(calls)]
    for c in ordered:
        c["id"] = c["id"] or f"call_{uuid.uuid4().hex[:12]}"
    text = "".join(content)
    if not text.strip() and not ordered:
        # A 200 with nothing in it is a provider failure, not an answer. Fail over before the turn records an
        # "empty reply" error, so one bad provider does not kill a long search.
        raise ProviderError(f"{name} sent an empty reply.", failover=True)
    prompt, completion = usage.get("prompt_tokens"), usage.get("completion_tokens")
    estimated = prompt is None or completion is None
    if (
        estimated
    ):  # not every provider reports usage while streaming; about four characters per token is close enough to trend
        prompt = len(json.dumps(messages)) // 4
        completion = (len(text) + sum(len(c["function"]["arguments"]) for c in ordered)) // 4
    record_usage(
        used_id,
        chosen,
        int(prompt),
        int(completion),
        int((time.monotonic() - started) * 1000),
        estimated,
        session_id,
        cached_tokens(usage),
        purpose,
    )
    yield "done", {"content": text, "tool_calls": ordered}


async def chat(
    messages: list[dict],
    provider_id: int | None = None,
    model: str = "",
    temperature: float = 0.2,
    session_id: int | None = None,
    purpose: str = "chat",
) -> str:
    """Plain text in, plain text out, for anything that doesn't need tools. Fails over like the main conversation."""
    reply: dict = {}
    async for kind, payload in stream(
        messages, provider_id, model, temperature=temperature, session_id=session_id, purpose=purpose
    ):
        if kind == "done":
            reply = payload
    return reply.get("content") or ""


async def fetch_models(base_url: str, key: str) -> list[str]:
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    # Some services list models beside the chat path rather than under it (OpenCode Go: .../go/v1 vs .../go/openai/v1).
    urls = [_endpoint(base_url, "/models"), _endpoint(base_url.replace("/openai/v1", "/v1"), "/models")]
    async with httpx.AsyncClient(timeout=15) as client:
        for url in dict.fromkeys(urls):
            try:
                r = await client.get(url, headers=headers)
            except httpx.HTTPError:
                continue
            if r.status_code < 400:
                return sorted(m["id"] for m in r.json().get("data", []))
    raise ProviderError("Could not list models. Check the address and key, or type the model name.")


async def list_models(p: Provider) -> list[str]:
    return await fetch_models(p.base_url, key_for(p))


_MODELS_TTL = 300
_models_cache: dict[tuple[int, str], tuple[float, dict]] = {}


async def models_for_all(providers: list[Provider], refresh: bool = False) -> dict[int, dict]:
    """Every provider's model list in one call, cached for five minutes. A provider that can't list models says why."""
    import asyncio

    async def one(p: Provider) -> tuple[int, dict]:
        cached = _models_cache.get((p.id, p.base_url))
        if cached and not refresh and time.monotonic() - cached[0] < _MODELS_TTL:
            return p.id, cached[1]
        try:
            result = {"models": await list_models(p), "error": None}
        except (ProviderError, httpx.HTTPError) as exc:
            result = {"models": [], "error": str(exc) or "Could not reach the provider."}
        _models_cache[(p.id, p.base_url)] = (time.monotonic(), result)
        return p.id, result

    results = dict(await asyncio.gather(*(one(p) for p in providers)))
    by_id = {p.id: p for p in providers}
    for (
        pid,
        res,
    ) in results.items():  # which of this provider's models may train on prompts (computed fresh: the rules can change)
        base = by_id[pid].base_url
        res["flagged"] = {m: r.note for m in res["models"] if (r := data_policy.rule_for(base, m))}
        # Every listed model's price right now (provider's own, else the price book), and which are estimates.
        names = [*res["models"], *([by_id[pid].default_model] if by_id[pid].default_model else [])]
        view = pricing.now_view(by_id[pid], listed=names)
        res["prices"], res["estimates"] = view["models"], view["estimates"]
    return results


async def test(p: Provider) -> dict:
    """One request to this provider only: the Test button must prove this provider answers, not one it fell back to."""
    started = time.monotonic()
    ttft = 0
    text = ""
    try:
        async for kind, payload in _stream_one(
            [{"role": "user", "content": "Reply with the single word OK."}], p.id
        ):
            if kind == "delta" and not ttft:
                ttft = max(int((time.monotonic() - started) * 1000), 1)
            elif kind == "done":
                text = (payload or {}).get("content") or ""  # type: ignore[union-attr]
    except (ProviderError, httpx.HTTPError, TimeoutError, KeyError) as exc:
        return {"ok": False, "message": str(exc) or "Could not reach the provider."}
    total = int((time.monotonic() - started) * 1000)
    if ttft:
        # A passing test is a real call: a later success clears a stale quota cooldown (see routing.stats_for).
        routing.record(p.id, True, ttft_ms=ttft, total_ms=total, out_tokens=max(len(text) // 3, 1), source="test")
    return {"ok": True, "message": "Connected.", "ms": total}


BENCH_PROMPT = "Count from 1 to 40 separated by spaces. Output only the numbers."


async def bench(provider_id: int) -> dict:
    """One streamed request measuring time to first token and speed. Recorded like a real call, so the ranking learns from it."""
    t0 = time.monotonic()
    ttft = 0
    text = ""
    try:
        async with asyncio.timeout(45):
            async for kind, payload in _stream_one(
                [{"role": "user", "content": BENCH_PROMPT}], provider_id, "", None, 0.0, None
            ):
                if kind == "route":
                    continue  # not output yet: the clock stops at the first real word
                if not ttft:
                    ttft = max(int((time.monotonic() - t0) * 1000), 1)
                if kind == "done":
                    text = (payload or {}).get("content") or ""  # type: ignore[union-attr]
    except (ProviderError, httpx.HTTPError, TimeoutError) as exc:
        kind = routing.classify(exc) if not isinstance(exc, TimeoutError) else "server"
        routing.record(provider_id, False, kind=kind, total_ms=int((time.monotonic() - t0) * 1000), source="bench")
        return {"provider_id": provider_id, "ok": False, "error": str(exc) or "Timed out after 45 s."}
    total = int((time.monotonic() - t0) * 1000)
    routing.record(provider_id, True, ttft_ms=ttft, total_ms=total, out_tokens=max(len(text) // 3, 1), source="bench")
    return {"provider_id": provider_id, "ok": True, "ttft_ms": ttft, "total_ms": total}
