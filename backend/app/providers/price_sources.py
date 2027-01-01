"""Find a provider's prices (and peak hours, where it publishes them) by trying a stack of sources, best first.

    1. the provider's own pricing page, for the few that publish prices only there (DeepSeek: prices and peak hours)
    2. the provider's own model list (`/models`), with your key: many put prices on each model, in their own format
    3. OpenRouter's public catalogue, matched by model name: an estimate, labelled as one, never the provider's word

Nothing here saves anything. The result says which source answered and what every source said, so the owner sees where
a price came from before applying it. Prices come back in US dollars per million tokens, as everywhere else.
"""

import html
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

import httpx

TIMEOUT = 15
UA = {"User-Agent": "Mozilla/5.0 (Sanctuary price lookup)"}
ROLES = {
    "input": ("prompt", "input", "input_tokens"),
    "cached_input": ("input_cache_read", "cached_input", "cache_read", "input_cached"),
    "output": ("completion", "output", "output_tokens"),
}


@dataclass
class Found:
    models: dict[str, dict[str, float | None]] = field(default_factory=dict)
    schedule: dict | None = None
    note: str = ""


@dataclass
class Discovery:
    found: bool = False
    source: str = ""
    url: str = ""
    estimate: bool = False
    models: dict[str, dict[str, float | None]] = field(default_factory=dict)
    schedule: dict | None = None
    tried: list[dict] = field(default_factory=list)


# ---------- reading one price value, whatever shape it comes in ----------

PER_TOKEN, PER_MILLION = 1e6, 1.0


def _number(value) -> float | None:
    try:
        return None if value is None or value == "" else float(value)
    except (TypeError, ValueError):
        return None


def _value(raw, unit: float | None) -> float | None:
    """One price in dollars per million tokens. `unit` is what a bare number means for this source (None: guess)."""
    if isinstance(raw, list):  # ZenMux: [{"value": 2, "unit": "perMTokens", "currency": "USD"}]
        raw = next((r for r in raw if isinstance(r, dict) and str(r.get("currency", "USD")).upper() == "USD"), None)
        if raw is None:
            return None
    if isinstance(raw, dict):
        if "price_per_m_decimal" in raw:  # Novita
            return _number(raw["price_per_m_decimal"])
        if "usd" in raw:  # Chutes `price`
            return _number(raw["usd"])
        if "value" in raw:
            per = str(raw.get("unit", "")).lower()
            scale = 1000.0 if "ktoken" in per else PER_TOKEN if per in ("pertoken", "token") else PER_MILLION
            n = _number(raw["value"])
            return None if n is None else n * scale
        return None
    n = _number(raw)
    if n is None:
        return None
    if unit is None:  # no stated unit: a real per-million price is never below $0.0001, a per-token one always is
        unit = PER_TOKEN if 0 < n < 1e-4 else PER_MILLION
    return n * unit


def _prices(item: dict, unit: float | None) -> dict[str, float | None] | None:
    for key in ("pricing", "pricings", "price"):
        block = item.get(key)
        if not isinstance(block, dict):
            continue
        if str(block.get("unit", "")).lower().startswith("1m"):  # LLM7: {"input": 0.5, "unit": "1M tokens"}
            unit = PER_MILLION
        out = {role: next((v for k in keys if k in block and (v := _value(block[k], unit)) is not None), None) for role, keys in ROLES.items()}
        if out["input"] is not None or out["output"] is not None:
            return out
    if "input_token_price_per_m" in item:  # Novita's flat fields, in 1/10,000 of a dollar
        return {
            "input": _number(item.get("input_token_price_per_m")) and item["input_token_price_per_m"] / 10_000,
            "cached_input": None,
            "output": _number(item.get("output_token_price_per_m")) and item["output_token_price_per_m"] / 10_000,
        }
    return None


def parse_model_list(payload, unit: float | None = None) -> dict[str, dict[str, float | None]]:
    items = payload.get("data", payload) if isinstance(payload, dict) else payload
    out: dict[str, dict[str, float | None]] = {}
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict) and (mid := item.get("id") or item.get("model")) and (p := _prices(item, unit)):
            out[str(mid)] = {k: None if v is None else round(v, 6) for k, v in p.items()}
    return out


# Hosts whose bare numbers have a documented unit. Anything else is guessed per value (see _value).
UNITS = {"openrouter.ai": PER_TOKEN, "ai-gateway.vercel.sh": PER_TOKEN, "chutes.ai": PER_MILLION, "llm7.io": PER_MILLION}


def _unit_for(base_url: str) -> float | None:
    return next((u for host, u in UNITS.items() if host in base_url), None)


# ---------- pricing pages ----------

DAY_WORDS = {"monday": "mon", "tuesday": "tue", "wednesday": "wed", "thursday": "thu", "friday": "fri", "saturday": "sat", "sunday": "sun"}


def _text(cell: str) -> str:
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", cell))).strip()


def parse_deepseek(page: str) -> Found:
    """DeepSeek's pricing page: a table with one column per model and OFF-PEAK / PEAK rows, and a footnote with the hours."""
    table = re.search(r"<table.*?</table>", page, re.S)
    if not table:
        return Found(note="no pricing table on the page")
    rows = [[_text(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", r, re.S)] for r in re.findall(r"<tr>(.*?)</tr>", table.group(0), re.S)]
    header = next((r for r in rows if r and r[0].upper() == "MODEL"), None)
    if not header:
        return Found(note="the table has no MODEL row")
    names = [re.sub(r"\(\d+\)$", "", n).strip() for n in header[1:]]
    models: dict[str, dict[str, float | None]] = {n: {"input": None, "cached_input": None, "output": None} for n in names}
    off: dict[str, dict[str, float]] = {n: {} for n in names}
    role = None
    for r in rows:
        label = " ".join(r).upper()
        if "CACHE HIT" in label:
            role = "cached_input"
        elif "CACHE MISS" in label:
            role = "input"
        elif "OUTPUT TOKENS" in label:
            role = "output"
        tag = next((c.upper() for c in r if c.upper() in ("PEAK", "OFF-PEAK")), None)
        if role and tag:
            values = [_number(c.replace("$", "")) for c in r[-len(names) :]]
            for name, v in zip(names, values, strict=False):
                if v is None:
                    continue
                if tag == "PEAK":
                    models[name][role] = v
                else:
                    off[name][role] = v
    text = _text(page)
    schedule = None
    hours = re.search(r"Peak hours are (.+?) (UTC|GMT)[, ]+(\w+) through (\w+)", text)
    if hours:
        spans = re.findall(r"(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})", hours.group(1))
        first, last = DAY_WORDS.get(hours.group(3).lower()), DAY_WORDS.get(hours.group(4).lower())
        if spans and first and last:
            peak = {name: models[name] for name in names}
            ratios = [off[n][k] / v for n in names for k, v in peak[n].items() if v and k in off[n]]
            factor = round(sum(ratios) / len(ratios), 4) if ratios else 1.0
            schedule = {
                "tz": "UTC",
                "peak": [{"days": f"{first}-{last}", "from": a.zfill(5), "to": b.zfill(5)} for a, b in spans],
                "off_peak_factor": factor,
                "off_peak_dates": [],
            }
    models = {n: p for n, p in models.items() if any(v is not None for v in p.values())}
    note = "prices and peak hours" if schedule else "prices"
    if "holiday" in text.lower() and schedule:
        note += "; the page also exempts Chinese public holidays, which you can list as off-peak dates"
    return Found(models, schedule, note)


PAGES: dict[str, tuple[str, Callable[[str], Found]]] = {
    "api.deepseek.com": ("https://api-docs.deepseek.com/quick_start/pricing/", parse_deepseek),
}


# ---------- the stack ----------


async def discover(base_url: str, key: str, models: list[str] | None = None) -> Discovery:
    """Try every source in order; the first that yields prices wins. Every attempt is reported, success or not."""
    out = Discovery()
    async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=True, headers=UA) as client:

        async def attempt(source: str, url: str, run: Callable[[], Awaitable[Found]], estimate: bool = False) -> bool:
            try:
                found = await run()
            except (httpx.HTTPError, ValueError) as exc:
                out.tried.append({"source": source, "url": url, "ok": False, "note": str(exc)[:160] or type(exc).__name__})
                return False
            ok = bool(found.models)
            out.tried.append({"source": source, "url": url, "ok": ok, "note": found.note or ("no prices listed" if not ok else "")})
            if ok and not out.found:
                out.found, out.source, out.url, out.estimate = True, source, url, estimate
                out.models, out.schedule = found.models, found.schedule
            return ok

        page = next((v for host, v in PAGES.items() if host in base_url), None)
        if page:
            url, parse = page

            async def from_page() -> Found:
                r = await client.get(url)
                r.raise_for_status()
                return parse(r.text)

            if await attempt("Pricing page", url, from_page):
                return out

        listing = base_url.rstrip("/") + "/models"

        async def from_list() -> Found:
            r = await client.get(listing, headers={**UA, **({"Authorization": f"Bearer {key}"} if key else {})})
            r.raise_for_status()
            found = parse_model_list(r.json(), _unit_for(base_url))
            return Found(found, None, f"{len(found)} models priced" if found else "")

        if await attempt("Model list", listing, from_list):
            return out

        if "openrouter.ai" not in base_url:
            catalogue = "https://openrouter.ai/api/v1/models"

            async def from_openrouter() -> Found:
                r = await client.get(catalogue)
                r.raise_for_status()
                prices = parse_model_list(r.json(), PER_TOKEN)
                wanted = models or []
                matched = {m: prices[k] for m in wanted if (k := _match(m, prices))}
                return Found(matched, None, f"{len(matched)} of {len(wanted)} models matched by name" if wanted else "no model names to match")

            await attempt("OpenRouter catalogue (estimate)", catalogue, from_openrouter, estimate=True)
    return out


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower().split("/")[-1].split(":")[0])


def _match(model: str, prices: dict[str, dict]) -> str | None:
    """The catalogue entry for a model name, by exact id, then by the name without its vendor prefix."""
    if model in prices:
        return model
    target = _norm(model)
    return next((k for k in prices if _norm(k) == target and not k.endswith(":free")), None)
