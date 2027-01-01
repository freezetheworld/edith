"""What a model call cost, including providers whose price depends on the time of day (DeepSeek: peak and off-peak).

A provider's prices are dollars per million tokens: its defaults, then `model_prices` per model. A provider may also
have a `price_schedule`. With one, the prices you enter are the PEAK prices, and every call made outside the peak
windows is charged at `off_peak_factor` of them, or at a model's own `off_peak` prices when it lists them:

    {
      "tz": "UTC",                                    # the zone the windows are written in
      "peak": [{"days": "mon-fri", "from": "01:00", "to": "04:00"},
               {"days": "mon-fri", "from": "06:00", "to": "10:00"}],
      "off_peak_factor": 0.5,                         # off-peak = half of peak
      "off_peak_dates": ["2026-10-01"],               # whole days that are off-peak (public holidays)
      "models": ["deepseek-v4.1-flash"],              # optional: only these models follow the hours (OpenCode Go)
      "charges": "price"                              # or "quota": the hours change plan credits, not dollars (Z.ai)
    }

    model_prices = {"deepseek-flash": {"input": 0.30, "cached_input": 0.006, "output": 1.20,
                                       "off_peak": {"input": 0.15}}}   # optional; else the factor applies

Every cost in the app comes from cost_of(), so the Cost report and the chat's Activity panel always agree. A model the
provider set no price for is priced from the price book (price_book.py) and marked as an estimate: never "not priced".
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.providers import price_book

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
FIELDS = ("input", "cached_input", "output")


@dataclass(frozen=True)
class Window:
    days: frozenset[int]  # 0 = Monday
    start: time
    end: time  # exclusive; an end before the start runs past midnight

    def covers(self, moment: datetime) -> bool:
        clock = moment.time()
        if self.start <= self.end:
            return moment.weekday() in self.days and self.start <= clock < self.end
        # Past midnight: 22:00-02:00 on "fri" covers Friday night and the small hours of Saturday.
        if clock >= self.start:
            return moment.weekday() in self.days
        return (moment.weekday() - 1) % 7 in self.days and clock < self.end


@dataclass(frozen=True)
class Schedule:
    tz: ZoneInfo
    peak: tuple[Window, ...]
    factor: float
    off_dates: frozenset[date]
    models: frozenset[str] = frozenset()  # empty: every model
    charges: str = "price"  # price | quota

    def covers(self, model: str) -> bool:
        return not self.models or model in self.models

    def is_peak(self, at: datetime) -> bool:
        local = (at if at.tzinfo else at.replace(tzinfo=UTC)).astimezone(self.tz)
        if local.date() in self.off_dates:
            return False
        return any(w.covers(local) for w in self.peak)


def _days(text: str) -> frozenset[int]:
    out: set[int] = set()
    for part in str(text).lower().replace(" ", "").split(","):
        if not part:
            continue
        first, _, last = part.partition("-")
        if first not in DAYS or (last and last not in DAYS):
            raise ValueError(f"Unknown day {part!r}: use mon, tue, … sun, or a range like mon-fri.")
        a, b = DAYS.index(first), DAYS.index(last or first)
        out.update(range(a, b + 1) if a <= b else [*range(a, 7), *range(0, b + 1)])
    if not out:
        raise ValueError("A peak window needs days, for example mon-fri.")
    return frozenset(out)


def _clock(text: str) -> time:
    try:
        hours, minutes = str(text).split(":")
        if hours == "24" and minutes == "00":
            return time.max
        return time(int(hours), int(minutes))
    except (ValueError, TypeError):
        raise ValueError(f"Times are written HH:MM, not {text!r}.") from None


def parse(raw: dict | None) -> Schedule | None:
    """A stored schedule, checked. None when the provider has none. Raises ValueError with a readable reason."""
    if not raw:
        return None
    try:
        tz = ZoneInfo(str(raw.get("tz") or "UTC"))
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError(f"Unknown time zone {raw.get('tz')!r}.") from None
    windows = tuple(
        Window(_days(w.get("days", "")), _clock(w.get("from", "")), _clock(w.get("to", "")))
        for w in raw.get("peak") or []
    )
    if not windows:
        raise ValueError("A price schedule needs at least one peak window.")
    factor = float(raw.get("off_peak_factor", 1.0))
    if not 0 <= factor <= 1:
        raise ValueError("off_peak_factor is a share of the peak price, between 0 and 1.")
    try:
        dates = frozenset(date.fromisoformat(str(d)) for d in raw.get("off_peak_dates") or [])
    except ValueError:
        raise ValueError("off_peak_dates are written YYYY-MM-DD.") from None
    charges = str(raw.get("charges") or "price")
    if charges not in ("price", "quota"):
        raise ValueError("charges is price (dollars change) or quota (plan credits change).")
    models = frozenset(str(m).strip() for m in raw.get("models") or [] if str(m).strip())
    return Schedule(tz, windows, factor, dates, models, charges)


def own_prices(provider, model: str) -> dict[str, float | None]:
    """The provider's own prices for a model (its per-model prices, then its defaults). None where it set none."""
    if provider is None:
        return {k: None for k in FIELDS}
    own = (provider.model_prices or {}).get(model) or {}
    return {
        "input": own.get("input", provider.input_per_mtok),
        "cached_input": own.get("cached_input", provider.cached_input_per_mtok),
        "output": own.get("output", provider.output_per_mtok),
    }


def _model(provider, model: str) -> str:
    return model or (getattr(provider, "default_model", "") if provider is not None else "") or ""


def price_source(provider, model: str) -> dict:
    """Where a model's price comes from: {"estimate": False} for the provider's own, else the price book's match.
    An estimate for a flat subscription is the API-equivalent cost: those tokens at the public list price."""
    model = _model(provider, model)
    own = own_prices(provider, model)
    if own["input"] is not None and own["output"] is not None:
        return {"estimate": False, "kind": "provider", "match": "", "label": "Provider's price"}
    _, kind, match = price_book.lookup(model)
    if own["input"] is not None or own["output"] is not None:
        return {"estimate": True, "kind": "partial", "match": match, "label": f"Provider's price, missing parts from {match or 'a typical model'}"}
    return {"estimate": True, "kind": kind, "match": match, "label": price_book.label(kind, match)}


def prices(provider, model: str, at: datetime | None = None) -> dict[str, float | None]:
    """Dollars per million tokens for one model at one moment: input, cached_input and output. The provider's own
    prices win; whatever it left unset comes from the price book, so input and output are never None."""
    model = _model(provider, model)
    base = own_prices(provider, model)
    if base["input"] is None or base["output"] is None:
        book, _, _ = price_book.lookup(model)
        filled = {k: base[k] if base[k] is not None else book.get(k) for k in FIELDS}
        if base["cached_input"] is None and base["input"] is not None:  # a set input price is not replaced by the book's cache rate
            filled["cached_input"] = None
        base = filled
    try:
        schedule = parse(getattr(provider, "price_schedule", None)) if provider is not None else None
    except ValueError:
        schedule = None  # a broken schedule must never stop the cost report; the API refuses to save one
    # A "quota" schedule (Z.ai) changes how fast plan credits go, not dollars: the price stays the same at every hour.
    if schedule is None or at is None or schedule.charges != "price" or not schedule.covers(model) or schedule.is_peak(at):
        return base
    off = ((provider.model_prices or {}).get(model) or {}).get("off_peak") or {}
    return {k: off[k] if k in off else (None if base[k] is None else base[k] * schedule.factor) for k in FIELDS}


def priced(provider) -> bool:
    """Has the provider set prices of its own (the rest are estimated from the price book)."""
    if provider is None:
        return False
    return any(v is not None for v in (provider.input_per_mtok, provider.cached_input_per_mtok, provider.output_per_mtok)) or bool(
        provider.model_prices
    )


def cost_of(provider, model: str, prompt: int, cached: int, completion: int, at: datetime | None) -> float:
    """What one call cost in dollars. Always a number: models without a provider price use the price book
    (see price_source for whether it is an estimate). Cached input falls back to the input price."""
    rate = prices(provider, model, at)
    cached = min(cached, prompt)
    cached_rate = rate["cached_input"] if rate["cached_input"] is not None else (rate["input"] or 0)
    return ((prompt - cached) * (rate["input"] or 0) + cached * cached_rate + completion * (rate["output"] or 0)) / 1e6


def is_peak(provider, at: datetime) -> bool | None:
    """True or False for a provider with a schedule, None for one without."""
    try:
        schedule = parse(getattr(provider, "price_schedule", None))
    except ValueError:
        return None
    return None if schedule is None else schedule.is_peak(at)


def _hhmm(t: time) -> str:
    return "24:00" if t == time.max else t.strftime("%H:%M")


def _day_span(days: frozenset[int]) -> str:
    names = [DAYS[d].capitalize() for d in sorted(days)]
    run = sorted(days)
    if len(run) > 2 and run == list(range(run[0], run[-1] + 1)):
        return f"{names[0]}–{names[-1]}"
    return ", ".join(names)


def summary(schedule: Schedule) -> str:
    """"Peak Mon–Fri 01:00–04:00 and 06:00–10:00 UTC. Off-peak at 50%." in plain words."""
    by_days: dict[frozenset[int], list[str]] = {}
    for w in schedule.peak:
        by_days.setdefault(w.days, []).append(f"{_hhmm(w.start)}–{_hhmm(w.end)}")
    parts = [f"{_day_span(days)} {' and '.join(spans)}" for days, spans in by_days.items()]
    what = "of the plan's credits" if schedule.charges == "quota" else "of the peak price"
    off = f"Off-peak usage costs {round(schedule.factor * 100)}% {what}" if schedule.factor != 1 else "Off-peak prices per model"
    holidays = f", and on {len(schedule.off_dates)} listed day{'s' if len(schedule.off_dates) != 1 else ''}" if schedule.off_dates else ""
    scope = f" Only {', '.join(sorted(schedule.models))} follow these hours." if schedule.models else ""
    return f"Peak {'; '.join(parts)} {schedule.tz.key}. {off}{holidays}.{scope}"


def next_change(schedule: Schedule, at: datetime) -> datetime | None:
    """When peak turns to off-peak or back, to the minute, looking up to eight days ahead."""
    from datetime import timedelta

    start = (at if at.tzinfo else at.replace(tzinfo=UTC)).replace(second=0, microsecond=0)
    now = schedule.is_peak(start)
    for minute in range(1, 8 * 24 * 60):
        t = start + timedelta(minutes=minute)
        if schedule.is_peak(t) != now:
            return t
    return None


def now_view(provider, at: datetime | None = None, listed: list[str] | None = None) -> dict:
    """What the model picker and Settings show: is it peak now, until when, the hours in words, and each priced
    model's price right now. One place, so the browser never re-implements the rules."""
    at = at or datetime.now(UTC)
    try:
        schedule = parse(getattr(provider, "price_schedule", None))
    except ValueError:
        schedule = None
    models = sorted({*(provider.model_prices or {}), *([provider.default_model] if provider.default_model else []), *(listed or [])})
    current = {m: prices(provider, m, at) for m in models}
    # Which of those are estimates (price book), and from what: the picker marks them with "~".
    estimates = {m: src["label"] for m in models if (src := price_source(provider, m))["estimate"]}
    if schedule is None:
        return {"scheduled": False, "peak": None, "until": None, "summary": "", "models": current, "estimates": estimates}
    change = next_change(schedule, at)
    return {
        "scheduled": True,
        "peak": schedule.is_peak(at),
        "until": change.isoformat() if change else None,
        "summary": summary(schedule),
        "off_peak_factor": schedule.factor,
        "charges": schedule.charges,
        "applies_to": sorted(schedule.models),  # empty: every model of this provider
        # The badge is about the model this provider answers with by default: a schedule for other models says nothing.
        "default_affected": schedule.covers(provider.default_model or ""),
        "models": current,
        "estimates": estimates,
    }
