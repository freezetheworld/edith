"""A reference price for every model, so no call is ever shown as "not priced".

A provider's own prices (Settings → AI providers, or Refresh from source) always win. This book is the fallback for the
rest: subscriptions that bill a flat fee (Z.ai Coding Plan, Ollama Cloud, OpenCode Go) and models a provider lists
without a price. Their cost is then the API-equivalent cost: what the same tokens cost at the public list price.

Where the book's prices come from, best first:

    1. OpenRouter's public catalogue, fetched at start and once a day, kept in the database (Meta "price_book")
    2. a snapshot of that catalogue shipped with the app (price_book/seed.json), so a fresh install offline still prices

How a model name is found in it (`lookup`), most exact first:

    exact     the catalogue has this id (with or without the vendor prefix)
    alias     the same name once tags and punctuation are normalised: "deepseek-v4.1-flash:1017" → deepseek-v4.1-flash-1017
    family    the nearest base model of the same family: "glm-5.3-air-preview" → glm-5.3
    default   nothing alike: the median list price of the whole catalogue, so the number is plausible, never $0

Every answer says which of those it was, and the UI marks anything but the provider's own price as an estimate.
Prices are US dollars per million tokens, as everywhere else.
"""

import asyncio
import json
import logging
import re
import statistics
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
from sqlmodel import Session

log = logging.getLogger(__name__)

CATALOGUE = "https://openrouter.ai/api/v1/models"
SEED = Path(__file__).with_name("seed.json")
META_KEY = "price_book"
REFRESH_S = 24 * 3600
FIELDS = ("input", "cached_input", "output")

Rates = dict[str, float | None]

_book: dict[str, Rates] = {}
_meta: dict = {}  # {"source": ..., "at": ..., "models": n}
_index: dict[str, str] = {}  # normalised name -> catalogue id
_names: list[tuple[str, list[str]]] = []  # (catalogue id, tokens of its bare name), shortest first
_lines: dict[str, str] = {}  # a model line ("deepseek-flash", "gemini-pro") -> its "~vendor/x-latest" alias
_default: Rates = {}
_loaded = False
_lookups: dict[str, tuple[Rates, str, str]] = {}


# ---------- reading the catalogue ----------


def _usable_id(mid: str) -> bool:
    """Skip batch prices and :free variants: neither is a model's list price. "~vendor/x-latest" aliases are kept, but
    only ever used for a whole model line ("deepseek-flash"), never for an exact name."""
    return bool(mid) and not mid.endswith((":free", ":batch")) and "/" in mid


def parse_catalogue(payload: dict) -> dict[str, Rates]:
    """OpenRouter's /models: prices per token as strings. Back to dollars per million tokens."""
    out: dict[str, Rates] = {}
    for item in payload.get("data", []) if isinstance(payload, dict) else []:
        mid = str(item.get("id") or "")
        price = item.get("pricing") or {}
        if not _usable_id(mid) or not isinstance(price, dict):
            continue

        def per_m(key: str, price: dict = price) -> float | None:
            try:
                v = float(price.get(key))
            except (TypeError, ValueError):
                return None
            return None if v < 0 else round(v * 1e6, 6)

        rates = {"input": per_m("prompt"), "cached_input": per_m("input_cache_read"), "output": per_m("completion")}
        if (rates["input"] or 0) > 0 or (rates["output"] or 0) > 0:  # a $0 entry is a free promo, not a price
            out[mid] = rates
    return out


# ---------- normalising names ----------


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _bare(name: str) -> str:
    """The model's own name: no vendor prefix, no `models/` path, lower case."""
    return name.strip().lower().lstrip("~").rsplit("/", 1)[-1]


NOISE = re.compile(r"[-_.]?(latest|preview|exp|experimental|instruct|chat|online|thinking|reasoning|turbo|fp8|fp4|int4|awq|gguf|cloud)$")
DATED = re.compile(r"[-_:@]?(\d{4}|\d{6}|\d{8}|\d{4}-\d{2}-\d{2})$")


def _variants(model: str) -> list[str]:
    """Spellings of one name to try, most exact first. `deepseek-v4.1-flash:1017` → itself with the tag as a suffix,
    then without the tag, then without dates and words like -preview that don't change the price."""
    bare = _bare(model)
    tagged, _, tag = bare.partition(":")
    out = [bare, f"{tagged}-{tag}" if tag else "", tagged]
    stem = tagged
    for _ in range(4):
        stem2 = DATED.sub("", NOISE.sub("", stem))
        if stem2 == stem or not stem2:
            break
        stem = stem2
        out.append(stem)
    seen: list[str] = []
    for v in out:
        if v and v not in seen:
            seen.append(v)
    return seen


def _tokens(name: str) -> list[str]:
    return [t for t in re.split(r"[-_:\s]+", name) if t]


def _narrowed(stem: str) -> list[str]:
    """Versions one step less precise, right to left: kimi-k3.1 → kimi-k3, glm-5.3 → glm-5."""
    out, parts = [], _tokens(stem)
    for i in range(len(parts) - 1, -1, -1):
        m = re.match(r"^(.*\d)\.\d+$", parts[i])
        if m:
            out.append("-".join([*parts[:i], m.group(1), *parts[i + 1 :]]))
    return out


# ---------- the book in memory ----------


def _install(book: dict[str, Rates], meta: dict) -> None:
    global _book, _meta, _index, _names, _lines, _default
    if not book:
        return
    _book, _meta = book, meta
    index: dict[str, str] = {}
    names: list[tuple[str, list[str]]] = []
    lines: dict[str, str] = {}
    # Shorter ids first, so when two vendors list one name, the plain one wins.
    for mid in sorted(book, key=lambda k: (len(k), k)):
        if mid.startswith("~"):
            lines.setdefault(_norm(re.sub(r"-latest$", "", _bare(mid))), mid)
            continue
        for key in (_norm(_bare(mid)), _norm(mid)):
            index.setdefault(key, mid)
        names.append((mid, _tokens(_bare(mid))))
    _index, _names, _lines = index, names, lines
    real = [r for k, r in book.items() if not k.startswith("~")]
    ins = [r["input"] for r in real if r.get("input")]
    outs = [r["output"] for r in real if r.get("output")]
    cached = [r["cached_input"] for r in real if r.get("cached_input")]
    _default = {
        "input": round(statistics.median(ins), 6) if ins else 0.5,
        "cached_input": round(statistics.median(cached), 6) if cached else None,
        "output": round(statistics.median(outs), 6) if outs else 2.0,
    }
    _lookups.clear()


def _load_seed() -> None:
    try:
        raw = json.loads(SEED.read_text())
        _install(raw.get("models") or {}, {"source": "Bundled snapshot of OpenRouter", "at": raw.get("at"), "models": len(raw.get("models") or {})})
    except (OSError, ValueError) as exc:
        log.warning("price book seed unreadable: %s", exc)


def _load_saved() -> bool:
    from app.foundation.db import engine
    from app.foundation.models import Meta

    try:
        with Session(engine) as s:
            row = s.get(Meta, META_KEY)
            if not row or not row.value:
                return False
            raw = json.loads(row.value)
    except Exception as exc:  # the database being down must never stop a price
        log.warning("price book not loaded from the database: %s", exc)
        return False
    models = raw.get("models") or {}
    if not models:
        return False
    _install(models, {"source": raw.get("source") or "OpenRouter catalogue", "at": raw.get("at"), "models": len(models)})
    return True


def ensure_loaded() -> None:
    global _loaded
    if _loaded:
        return
    _loaded = True
    _load_seed()
    _load_saved()


def status() -> dict:
    ensure_loaded()
    return {**_meta, "default": _default}


# ---------- lookups ----------


def lookup(model: str) -> tuple[Rates, str, str]:
    """(rates, kind, matched id). kind is exact | alias | family | default; the rates are never all None."""
    ensure_loaded()
    model = (model or "").strip()
    if model in _lookups:
        return _lookups[model]
    result = _find(model)
    _lookups[model] = result
    return result


def _find(model: str) -> tuple[Rates, str, str]:
    def hit(mid: str, kind: str) -> tuple[Rates, str, str]:
        return dict(_book[mid]), kind, mid

    if not model:
        return _fallback()
    if model in _book and not model.startswith("~"):
        return hit(model, "exact")
    variants = _variants(model)
    for i, v in enumerate(variants):  # the same name, spelled another way
        if (mid := _index.get(_norm(v))) is not None:
            return hit(mid, "exact" if i == 0 else "alias")
    stem = variants[-1]
    for v in _narrowed(stem):  # the same model one version less precise: kimi-k3.1 → kimi-k3
        if (mid := _index.get(_norm(v))) is not None:
            return hit(mid, "family")
    want = _tokens(stem)
    for mid, tokens in _names:  # every part of the name appears in a listed one: gemini-3-pro → gemini-3-pro-image
        if len(want) > 1 and all(t in tokens for t in want):
            return hit(mid, "family")
    plain = [t for t in want if not re.search(r"\d", t)] or want
    for n in range(len(plain), 0, -1):  # the model line: deepseek-flash, gemini-pro, claude-sonnet
        if (mid := _lines.get(_norm("-".join(plain[:n])))) is not None and n > 1:
            return hit(mid, "family")
    for n in range(len(want) - 1, 0, -1):  # a sibling with the same leading name: glm-5.3-x → glm-5.3-flash
        head = want[:n]
        if len(_norm("".join(head))) < 3:
            continue
        sibling = next((mid for mid, tokens in _names if tokens[:n] == head), None)
        if sibling:
            return hit(sibling, "family")
    if (mid := _lines.get(_norm(plain[0]))) is not None:  # only the vendor's line is known: kimi, glm, grok
        return hit(mid, "family")
    return _fallback()


def _fallback() -> tuple[Rates, str, str]:
    return dict(_default or {"input": 0.5, "cached_input": None, "output": 2.0}), "default", ""


def label(kind: str, match: str) -> str:
    """Plain words for where an estimated price came from."""
    if kind in ("exact", "alias"):
        return f"List price of {match} (OpenRouter)"
    if kind == "family":
        return f"Estimated from {match} (nearest model, OpenRouter)"
    if kind == "default":
        return "Estimated: typical model price (no similar model listed)"
    return "Provider's price"


# ---------- refreshing ----------


async def refresh(client: httpx.AsyncClient | None = None) -> dict:
    """Fetch the catalogue and keep it. On any failure the book in hand stays as it was."""
    from app.foundation.db import engine
    from app.foundation.models import Meta

    ensure_loaded()
    own = client is None
    client = client or httpx.AsyncClient(timeout=20, headers={"User-Agent": "Sanctuary price book"})
    try:
        r = await client.get(CATALOGUE)
        r.raise_for_status()
        book = parse_catalogue(r.json())
    finally:
        if own:
            await client.aclose()
    if len(book) < 20:  # a broken answer must not replace a good book
        raise ValueError(f"the catalogue listed only {len(book)} priced models")
    at = datetime.now(UTC).isoformat()
    meta = {"source": "OpenRouter catalogue", "at": at, "models": len(book)}
    with Session(engine) as s:
        row = s.get(Meta, META_KEY) or Meta(key=META_KEY)
        row.value = json.dumps({**meta, "models": book})
        s.add(row)
        s.commit()
    _install(book, meta)
    return meta


def _age_s() -> float:
    try:
        return time.time() - datetime.fromisoformat(str(_meta.get("at"))).timestamp()
    except (TypeError, ValueError):
        return float("inf")


async def keep_fresh() -> None:
    """Runs for the life of the backend: refresh when the book is older than a day, then check every hour."""
    ensure_loaded()
    while True:
        if _meta.get("source") != "OpenRouter catalogue" or _age_s() > REFRESH_S:
            try:
                await refresh()
            except Exception as exc:
                log.warning("price book refresh failed (keeping %s): %s", _meta.get("source"), exc)
        await asyncio.sleep(3600)


def write_seed(path: Path = SEED) -> int:
    """Developer helper: save the book in hand as the bundled snapshot (`python -m app.providers.price_book [catalogue.json]`)."""
    path.write_text(json.dumps({"at": _meta.get("at"), "models": _book}, indent=0, sort_keys=True) + "\n")
    return len(_book)


if __name__ == "__main__":
    import sys

    payload = json.loads(Path(sys.argv[1]).read_text()) if len(sys.argv) > 1 else httpx.get(CATALOGUE, timeout=30).json()
    _install(parse_catalogue(payload), {"at": datetime.now(UTC).isoformat()})
    print(write_seed(), "models written to", SEED)
