import asyncio
from datetime import UTC, datetime

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import update
from sqlmodel import Session, select

from app.foundation.db import get_session
from app.foundation.models import AgentSession, Provider, ProviderCreate, ProviderUpdate
from app.providers import catalog, endpoints, keys, opencode_auth, price_book, price_sources, pricing, routing
from app.providers import client as svc

router = APIRouter(prefix="/providers", tags=["providers"])


def _get(session: Session, provider_id: int) -> Provider:
    p = session.get(Provider, provider_id)
    if not p:
        raise HTTPException(404, "not_found")
    return p


def _clean_url(url: str) -> str:
    url = url.strip().rstrip("/")
    if not url.startswith(("http://", "https://")):
        raise HTTPException(422, "The address must start with https:// (or http:// for a local server).")
    return url


def _make_default(session: Session, p: Provider) -> None:
    session.exec(update(Provider).values(is_default=False))
    p.is_default = True


class Probe(BaseModel):
    base_url: str
    api_key: str = ""
    provider_id: int | None = None  # when editing, an empty key means "use the saved one"


@router.get("/models")
async def all_models(refresh: bool = False, session: Session = Depends(get_session)) -> dict:
    providers = session.exec(select(Provider).order_by(Provider.id)).all()
    return {"data": await svc.models_for_all(list(providers), refresh)}


@router.get("/price-book")
def price_book_status() -> dict:
    """Where estimated prices come from (models the provider gave no price for), and how fresh that list is."""
    return {"data": price_book.status()}


@router.post("/price-book/refresh")
async def price_book_refresh() -> dict:
    try:
        meta = await price_book.refresh()
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(502, f"Could not refresh the price book: {exc}") from exc
    svc._models_cache.clear()  # the model lists carry prices: let the next one pick up the new book
    return {"data": meta}


@router.get("/model-info")
def model_info(
    provider_id: int | None = None,
    model: str = "",
    session_id: int | None = None,
    session: Session = Depends(get_session),
) -> dict:
    """The context window and thinking controls for the model a chat will use. Auto resolves to the provider the router
    would try first, not merely to the default, so the control matches who really answers."""
    chat = session.get(AgentSession, session_id) if session_id else None
    if provider_id is None and chat is not None:
        provider_id = chat.provider_id
    if not model and chat is not None:
        model = chat.model
    first = svc.resolve(session, provider_id)
    if provider_id is None:  # Auto: ask the router which usable provider leads right now
        usable = [p for p in session.exec(select(Provider).order_by(Provider.id)).all() if svc._usable(p)]
        if usable:
            order = routing.plan(session, usable, first, pinned=False, prefer=_prefer(session, chat))
            first = next((p for p in usable if p.id == order[0]), first)
    return {"data": catalog.info(first.base_url, model or first.default_model)}


class RoutingBody(BaseModel):
    mode: str  # "speed" = fastest healthy provider first | "order" = your default first, then list order


def _prefer(session: Session, chat: AgentSession | None) -> str:
    """The same paid/free/any preference a model call for this chat uses (runner._model)."""
    from app.agent import modes
    from app.foundation.config import settings

    profile = modes.profile_for(chat) if chat else None
    return "free" if settings.cheap_mode else (profile.tier if profile else "") or "paid"


def _speed_payload(session: Session, session_id: int | None = None) -> dict:
    providers = list(session.exec(select(Provider).order_by(Provider.id)).all())
    rows = []
    for p in providers:
        row = routing.stats_for(session, p.id)
        row["usable"] = svc._usable(p)
        row["selectable"] = svc._selectable(p)
        rows.append(row)
    usable = [p for p in providers if svc._usable(p)]
    chat = session.get(AgentSession, session_id) if session_id else None
    prefer = _prefer(session, chat)
    order = routing.plan(session, usable, svc.resolve(session, None), pinned=False, prefer=prefer) if usable else []
    return {"mode": routing.routing_mode(session), "order": order, "providers": rows, "prefer": prefer}


@router.get("/speed")
def speed(session_id: int | None = None, session: Session = Depends(get_session)) -> dict:
    return {"data": _speed_payload(session, session_id)}


@router.put("/routing")
def set_routing(body: RoutingBody, session: Session = Depends(get_session)) -> dict:
    if body.mode not in ("speed", "order"):
        raise HTTPException(422, "Choose speed or order.")
    routing.set_routing_mode(session, body.mode)
    return {"data": _speed_payload(session)}


@router.post("/benchmark")
async def benchmark(session: Session = Depends(get_session)) -> dict:
    """Time every usable provider at once (a tiny request each), so the ranking has fresh numbers."""
    ids = [p.id for p in session.exec(select(Provider).order_by(Provider.id)).all() if svc._usable(p)]
    results = await asyncio.gather(*(svc.bench(i) for i in ids))
    session.expire_all()
    return {"data": {"results": results, **_speed_payload(session)}}


@router.post("/probe-models")
async def probe_models(body: Probe, session: Session = Depends(get_session)) -> dict:
    """List models for an address and key that are not saved yet, so a new provider's model can be picked, not typed."""
    key = body.api_key.strip()
    if not key and body.provider_id:
        saved = session.get(Provider, body.provider_id)
        key = svc.key_for(saved) if saved else ""
    if not key and opencode_auth.uses_login(body.base_url):
        key = opencode_auth.token()
    try:
        return {"data": await svc.fetch_models(_clean_url(body.base_url), key)}
    except (svc.ProviderError, httpx.HTTPError) as exc:
        raise HTTPException(502, str(exc) or "Could not reach the provider.") from exc


@router.post("/discover-prices")
async def discover_prices(body: Probe, session: Session = Depends(get_session)) -> dict:
    """Look up prices (and peak hours) for an address: its pricing page, its model list, then OpenRouter as an estimate.
    Saves nothing; the dialog shows where each price came from and the owner applies it."""
    key = body.api_key.strip()
    saved = session.get(Provider, body.provider_id) if body.provider_id else None
    if not key and saved:
        key = svc.key_for(saved)
    if not key and opencode_auth.uses_login(body.base_url):
        key = opencode_auth.token()
    base = _clean_url(body.base_url)
    try:
        models = await svc.fetch_models(base, key)
    except (svc.ProviderError, httpx.HTTPError):
        models = []
    if saved and saved.default_model and saved.default_model not in models:
        models.append(saved.default_model)
    found = await price_sources.discover(base, key, models)
    if models and not found.estimate:  # keep the answer to the models this provider actually serves
        mine = {m: found.models[m] for m in models if m in found.models}
        found.models = mine or found.models
    return {"data": found.__dict__}


def _plan(value: str) -> str:
    if value not in svc.PLANS:
        raise HTTPException(422, "plan must be 'paid' or 'free'.")
    return value


@router.get("")
def list_providers(session: Session = Depends(get_session)) -> dict:
    return {"data": [svc.public(p) for p in session.exec(select(Provider).order_by(Provider.id)).all()]}


@router.post("", status_code=201)
def create_provider(body: ProviderCreate, session: Session = Depends(get_session)) -> dict:
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "Give the provider a name.")
    if session.exec(select(Provider).where(Provider.name == name)).first():
        raise HTTPException(409, "A provider with this name already exists.")
    p = Provider(
        name=name,
        base_url=_clean_url(body.base_url),
        api_key_enc=svc.encrypt(body.api_key.strip()),
        key_hint=body.api_key.strip()[-4:],
        default_model=body.default_model.strip(),
        plan=_plan(body.plan),
        input_per_mtok=body.input_per_mtok,
        cached_input_per_mtok=body.cached_input_per_mtok,
        output_per_mtok=body.output_per_mtok,
        model_prices=body.model_prices,
        price_schedule=_schedule(body.price_schedule),
        extra_keys=_extra_keys([], body.extra_keys),
    )
    first = session.exec(select(Provider)).first() is None
    session.add(p)
    session.flush()
    if body.is_default or first:
        _make_default(session, p)
    session.commit()
    session.refresh(p)
    return {"data": svc.public(p)}


def _schedule(raw: dict | None) -> dict:
    """Refuse a peak/off-peak schedule the cost report could not read, with the reason."""
    try:
        pricing.parse(raw)
    except ValueError as exc:
        raise HTTPException(422, f"Price schedule: {exc}") from None
    return raw or {}


KINDS = ("chat", "models", "balance", "pricing", "status", "docs", "other")


def _own_endpoints(items: list[dict]) -> list[dict]:
    out = []
    for e in items:
        url = str(e.get("url") or "").strip()
        if not url.startswith(("https://", "http://")):
            raise HTTPException(422, "An endpoint needs a full address starting with https://.")
        out.append(
            {
                "id": str(e.get("id") or f"own-{keys.new_id()}"),
                "label": str(e.get("label") or "").strip()[:60] or "Endpoint",
                "url": url,
                "method": "POST" if str(e.get("method", "")).upper() == "POST" else "GET",
                "kind": e.get("kind") if e.get("kind") in KINDS else "other",
                "purpose": str(e.get("purpose") or "").strip()[:200],
                "auth": bool(e.get("auth")),
            }
        )
    return out


def _extra_keys(stored: list[dict], incoming: list[dict]) -> list[dict]:
    """The owner's new list of extra keys. Keys are write-only: an entry for a stored key keeps it unless a new
    api_key is sent; a new entry needs one; a stored key left out of the list is removed."""
    have = {k["id"]: k for k in stored if k.get("id")}
    out = []
    for item in incoming:
        raw = str(item.get("api_key") or "").strip()
        old = have.get(str(item.get("id") or ""))
        if not raw and not old:
            raise HTTPException(422, "A new key needs its API key.")
        label = str(item.get("label") or "").strip()[:60] or f"Key {len(out) + 2}"
        out.append(
            {
                "id": old["id"] if old else keys.new_id(),
                "label": label,
                "enc": svc.encrypt(raw) if raw else old["enc"],
                "hint": raw[-4:] if raw else old.get("hint", ""),
                "enabled": bool(item.get("enabled", True)),
            }
        )
    return out


@router.patch("/{provider_id}")
def update_provider(provider_id: int, body: ProviderUpdate, session: Session = Depends(get_session)) -> dict:
    p = _get(session, provider_id)
    if body.name is not None and body.name.strip():
        p.name = body.name.strip()
    if body.base_url is not None:
        p.base_url = _clean_url(body.base_url)
    if body.default_model is not None:
        p.default_model = body.default_model.strip()
    if body.plan is not None:
        p.plan = _plan(body.plan)
    # Prices may be cleared by sending null; every other field is only changed when sent.
    for field in ("input_per_mtok", "cached_input_per_mtok", "output_per_mtok"):
        if field in body.model_fields_set:
            setattr(p, field, getattr(body, field))
    if body.model_prices is not None:
        p.model_prices = body.model_prices
    if body.price_schedule is not None:
        p.price_schedule = _schedule(body.price_schedule)
    if body.extra_keys is not None:
        p.extra_keys = _extra_keys(p.extra_keys or [], body.extra_keys)
    if body.endpoints is not None:
        p.endpoints = _own_endpoints(body.endpoints)
    if body.api_key and body.api_key.strip():
        p.api_key_enc, p.key_hint = svc.encrypt(body.api_key.strip()), body.api_key.strip()[-4:]
    session.add(p)
    session.commit()
    session.refresh(p)
    return {"data": svc.public(p)}


@router.post("/{provider_id}/default")
def set_default(provider_id: int, session: Session = Depends(get_session)) -> dict:
    p = _get(session, provider_id)
    _make_default(session, p)
    session.add(p)
    session.commit()
    session.refresh(p)
    return {"data": svc.public(p)}


@router.post("/{provider_id}/login")
def sign_in(provider_id: int, session: Session = Depends(get_session)) -> dict:
    """Start the browser sign-in for a provider that uses an account login (OpenCode Go)."""
    if not opencode_auth.uses_login(_get(session, provider_id).base_url):
        raise HTTPException(422, "This provider uses an API key, not a sign-in.")
    try:
        return {"data": opencode_auth.login()}
    except opencode_auth.NoCli as exc:
        raise HTTPException(503, str(exc)) from None


@router.get("/{provider_id}/login")
def sign_in_state(provider_id: int, session: Session = Depends(get_session)) -> dict:
    _get(session, provider_id)
    return {"data": opencode_auth.login_state()}


@router.post("/{provider_id}/logout")
def sign_out(provider_id: int, session: Session = Depends(get_session)) -> dict:
    if not opencode_auth.uses_login(_get(session, provider_id).base_url):
        raise HTTPException(422, "This provider uses an API key, not a sign-in.")
    opencode_auth.logout()
    return {"data": opencode_auth.status()}


@router.post("/{provider_id}/test")
async def test_provider(provider_id: int, session: Session = Depends(get_session)) -> dict:
    return {"data": await svc.test(_get(session, provider_id))}


@router.get("/{provider_id}/models")
async def provider_models(provider_id: int, session: Session = Depends(get_session)) -> dict:
    p = _get(session, provider_id)
    try:
        return {"data": await svc.list_models(p)}
    except (svc.ProviderError, httpx.HTTPError) as exc:
        raise HTTPException(502, str(exc) or "Could not reach the provider.") from exc


@router.delete("/{provider_id}", status_code=204)
def delete_provider(provider_id: int, session: Session = Depends(get_session)) -> None:
    p = _get(session, provider_id)
    was_default = p.is_default
    session.exec(update(AgentSession).where(AgentSession.provider_id == provider_id).values(provider_id=None))
    session.delete(p)
    session.flush()
    if was_default:  # never leave the app without a default while providers exist
        nxt = session.exec(select(Provider).order_by(Provider.id)).first()
        if nxt:
            _make_default(session, nxt)
    session.commit()


@router.get("/{provider_id}/endpoints")
def provider_endpoints(provider_id: int, session: Session = Depends(get_session)) -> dict:
    """Every endpoint of this provider: the known ones, the ones derived from its address, and the owner's own."""
    return {"data": endpoints.public(_get(session, provider_id))}


@router.post("/{provider_id}/endpoints/check")
async def check_endpoints(provider_id: int, session: Session = Depends(get_session)) -> dict:
    """Call every endpoint that costs nothing (never chat) and keep the result with the provider."""
    p = _get(session, provider_id)
    results = await endpoints.check(p, svc.key_for(p))
    p.endpoint_checks = {**(p.endpoint_checks or {}), **results}
    session.add(p)
    session.commit()
    session.refresh(p)
    return {"data": endpoints.public(p)}


@router.get("/{provider_id}/balances")
async def key_balances(provider_id: int, session: Session = Depends(get_session)) -> dict:
    """The balance of every key or account on this provider, where the provider has a balance endpoint."""
    p = _get(session, provider_id)
    url = endpoints.balance_url(p)
    if not url:
        return {"data": {"supported": False, "keys": []}}
    out = []
    for k in keys.all_keys(p):
        out.append({"key_id": k.id, "label": k.label, **(await endpoints.balance(url, svc.decrypt(k.enc)))})
    return {"data": {"supported": True, "url": url, "keys": out}}


@router.post("/{provider_id}/refresh-prices")
async def refresh_prices(provider_id: int, session: Session = Depends(get_session)) -> dict:
    """Look the prices up again and save them, with where they came from. An estimate (another catalogue's prices for
    the same model names) is returned but not saved: the owner decides."""
    p = _get(session, provider_id)
    key = svc.key_for(p)
    try:
        models = await svc.fetch_models(p.base_url, key)
    except (svc.ProviderError, httpx.HTTPError):
        models = []
    found = await price_sources.discover(p.base_url, key, [*models, *([p.default_model] if p.default_model else [])])
    if found.found and not found.estimate:
        mine = {m: v for m, v in found.models.items() if not models or m in models} or found.models
        merged = {**(p.model_prices or {})}
        for m, v in mine.items():
            merged[m] = {**merged.get(m, {}), **v}
        p.model_prices = merged
        if found.schedule:
            p.price_schedule = found.schedule
        p.pricing_source = {
            "source": found.source,
            "url": found.url,
            "at": datetime.now(UTC).isoformat(),
            "estimate": False,
            "models": len(mine),
            "peak_hours": bool(found.schedule),
        }
        session.add(p)
        session.commit()
        session.refresh(p)
    return {
        "data": {"saved": found.found and not found.estimate, "discovery": found.__dict__, "provider": svc.public(p)}
    }
