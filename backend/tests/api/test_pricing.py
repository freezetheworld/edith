"""Peak and off-peak pricing: each call is costed at the rate in force when it was made."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from app.providers import pricing

DEEPSEEK = {
    "tz": "UTC",
    "peak": [{"days": "mon-fri", "from": "01:00", "to": "04:00"}, {"days": "mon-fri", "from": "06:00", "to": "10:00"}],
    "off_peak_factor": 0.5,
    "off_peak_dates": ["2026-10-01"],
}


def provider(schedule=DEEPSEEK):
    return SimpleNamespace(
        input_per_mtok=None,
        cached_input_per_mtok=None,
        output_per_mtok=None,
        model_prices={
            "deepseek-flash": {"input": 0.30, "cached_input": 0.006, "output": 1.20},
            "deepseek-v4-pro": {"input": 1.32, "cached_input": 0.044, "output": 3.96, "off_peak": {"output": 1.0}},
        },
        price_schedule=schedule,
    )


@pytest.mark.parametrize(
    ("at", "peak"),
    [
        (datetime(2026, 11, 12, 2, 30, tzinfo=UTC), True),  # Thursday, inside 01:00-04:00
        (datetime(2026, 11, 12, 4, 0, tzinfo=UTC), False),  # the end is exclusive
        (datetime(2026, 11, 12, 5, 0, tzinfo=UTC), False),  # between the two windows
        (datetime(2026, 11, 14, 2, 30, tzinfo=UTC), False),  # Saturday: off-peak all day
        (datetime(2026, 10, 1, 7, 0, tzinfo=UTC), False),  # a listed holiday, on a Thursday
        (datetime(2026, 11, 12, 10, 30, 0), False),  # naive timestamps are read as UTC
    ],
)
def test_calls_are_costed_at_the_rate_of_their_hour(at, peak):
    p = provider()
    cost = pricing.cost_of(p, "deepseek-flash", prompt=1_000_000, cached=0, completion=1_000_000, at=at)
    assert cost == pytest.approx(1.50 if peak else 0.75)
    assert pricing.is_peak(p, at) is peak


def test_a_model_can_set_its_own_off_peak_price_and_the_rest_follow_the_factor():
    off = pricing.prices(provider(), "deepseek-v4-pro", datetime(2026, 11, 14, 12, 0, tzinfo=UTC))
    assert off == pytest.approx({"input": 0.66, "cached_input": 0.022, "output": 1.0})


def test_windows_can_run_past_midnight_in_another_time_zone():
    night = {"tz": "Asia/Shanghai", "peak": [{"days": "fri", "from": "22:00", "to": "02:00"}], "off_peak_factor": 0.5}
    p = provider(night)
    assert pricing.is_peak(p, datetime(2026, 11, 13, 15, 0, tzinfo=UTC))  # Fri 23:00 in Shanghai
    assert pricing.is_peak(p, datetime(2026, 11, 13, 17, 30, tzinfo=UTC))  # Sat 01:30 in Shanghai, still Friday night
    assert not pricing.is_peak(p, datetime(2026, 11, 14, 15, 0, tzinfo=UTC))  # Sat 23:00


def test_no_schedule_means_one_price_and_a_bad_one_is_refused():
    p = provider({})
    assert pricing.cost_of(p, "deepseek-flash", 1_000_000, 0, 0, datetime(2026, 11, 14, tzinfo=UTC)) == pytest.approx(0.30)
    assert pricing.is_peak(p, datetime(2026, 11, 14, tzinfo=UTC)) is None
    with pytest.raises(ValueError, match="day"):
        pricing.parse({"peak": [{"days": "weekdays", "from": "01:00", "to": "04:00"}]})


def test_price_lists_in_every_shape_read_as_dollars_per_million():
    """Each provider writes prices its own way; all must come out per million tokens."""
    from app.providers import price_sources as ps

    openrouter = {"data": [{"id": "a", "pricing": {"prompt": "0.00000113", "completion": "0.00000394", "input_cache_read": "0.000000113"}}]}
    novita = {"data": [{"id": "b", "pricing": {"prompt": {"price_per_m_decimal": "0.417"}, "completion": {"price_per_m_decimal": "1.2505"}}}]}
    zenmux = {"data": [{"id": "c", "pricings": {"prompt": [{"value": 2, "unit": "perMTokens", "currency": "USD"}], "completion": [{"value": 10, "unit": "perMTokens", "currency": "USD"}]}}]}
    llm7 = {"data": [{"id": "d", "pricing": {"input": 0.5, "output": 1.2, "cached_input": 0.1, "unit": "1M tokens"}}]}
    assert ps.parse_model_list(openrouter, ps.PER_TOKEN)["a"] == {"input": 1.13, "cached_input": 0.113, "output": 3.94}
    assert ps.parse_model_list(novita)["b"] == {"input": 0.417, "cached_input": None, "output": 1.2505}
    assert ps.parse_model_list(zenmux)["c"] == {"input": 2.0, "cached_input": None, "output": 10.0}
    assert ps.parse_model_list(llm7)["d"] == {"input": 0.5, "cached_input": 0.1, "output": 1.2}


def test_deepseeks_page_gives_peak_prices_and_its_hours():
    from app.providers import price_sources as ps

    page = (
        '<table><tr><td colspan="3">MODEL</td><td>deepseek-flash<sup>(1)</sup></td><td>deepseek-v4-pro</td></tr>'
        "<tr><td>PRICING</td><td>1M INPUT TOKENS<br>(CACHE MISS)</td><td>OFF-PEAK</td><td>$0.15</td><td>$0.66</td></tr>"
        "<tr><td>PEAK</td><td>$0.3</td><td>$1.32</td></tr>"
        "<tr><td>1M OUTPUT TOKENS</td><td>OFF-PEAK</td><td>$0.6</td><td>$1.98</td></tr><tr><td>PEAK</td><td>$1.2</td><td>$3.96</td></tr></table>"
        "<p>(2) Off-peak rates are half of the peak rates. Peak hours are 01:00 - 04:00 and 06:00 - 10:00 UTC, Monday through Friday.</p>"
    )
    found = ps.parse_deepseek(page)
    assert found.models["deepseek-flash"] == {"input": 0.3, "cached_input": None, "output": 1.2}
    assert found.schedule["peak"] == [{"days": "mon-fri", "from": "01:00", "to": "04:00"}, {"days": "mon-fri", "from": "06:00", "to": "10:00"}]
    assert found.schedule["off_peak_factor"] == 0.5
    pricing.parse(found.schedule)  # what it finds can be saved as it is


def test_a_schedule_can_cover_some_models_and_change_quota_not_price():
    """OpenCode Go: only its DeepSeek models follow peak hours. Z.ai: the hours change plan credits, not dollars."""
    p = provider({**DEEPSEEK, "models": ["deepseek-flash"]})
    sat = datetime(2026, 11, 14, 12, 0, tzinfo=UTC)
    assert pricing.prices(p, "deepseek-flash", sat)["input"] == pytest.approx(0.15)  # covered: off-peak half
    assert pricing.prices(p, "deepseek-v4-pro", sat)["input"] == pytest.approx(1.32)  # not covered: one price
    quota = pricing.parse({"tz": "Asia/Singapore", "peak": [{"days": "mon-fri", "from": "14:00", "to": "18:00"}], "off_peak_factor": 0.5, "charges": "quota"})
    assert quota.is_peak(datetime(2026, 11, 12, 7, 0, tzinfo=UTC))  # 15:00 in Singapore
    assert "plan's credits" in pricing.summary(quota)


def test_deepseek_thinking_can_be_switched_and_its_reasoning_goes_back_only_to_deepseek():
    """DeepSeek thinks on every step unless told not to; its reasoning must go back with tool calls, and no other
    provider may receive the reasoning_content key."""
    from app.core.events import Event
    from app.core.messages import build_messages
    from app.providers import catalog
    from app.providers import client as providers

    assert catalog.reasoning_body("https://api.deepseek.com", "deepseek-flash", "off") == {"thinking": {"type": "disabled"}}
    events = [
        Event("input", 1, {"text": "read it"}, id=1),
        Event("model.reply", 1, {"content": "", "tool_calls": [{"id": "c1", "name": "code_read", "args": {}}], "reasoning": "I should read."}, id=2),
        Event("tool.result", 1, {"id": "c1", "text": "file"}, id=3),
    ]
    folded = build_messages(events)
    assert folded[1]["reasoning_content"] == "I should read."
    assert "reasoning_content" in providers._clean(folded, "https://api.deepseek.com")[1]
    assert "reasoning_content" not in providers._clean(folded, "https://opencode.ai/inference/go/openai/v1")[1]


def test_every_model_gets_a_price_and_the_book_finds_the_right_one():
    """docs/43: 76% of EDITH's tokens (Z.ai coding plan, Ollama Cloud) showed "not priced". Never again: a model the
    provider gave no price is costed from the price book, matched by name, and marked as an estimate."""
    from app.providers import price_book

    price_book._install(
        {
            "z-ai/glm-5.3": {"input": 0.07, "cached_input": 0.07, "output": 1.4},
            "z-ai/glm-5": {"input": 1.0, "cached_input": 0.2, "output": 3.2},
            "deepseek/deepseek-v4.1-flash-1017": {"input": 0.15, "cached_input": 0.003, "output": 0.6},
            "moonshotai/kimi-k3": {"input": 0.19, "cached_input": 0.18, "output": 16.0},
            "moonshotai/kimi-k2": {"input": 0.57, "cached_input": None, "output": 2.3},
            "~google/gemini-pro-latest": {"input": 2.0, "cached_input": 0.2, "output": 12.0},
        },
        {"source": "test"},
    )
    price_book._loaded = True
    found = {m: price_book.lookup(m)[1:] for m in ("glm-5.3", "deepseek-v4.1-flash:1017", "kimi-k3.1", "glm-5.3-air-preview", "gemini-9-pro", "nothing-like-it")}
    assert found == {
        "glm-5.3": ("exact", "z-ai/glm-5.3"),
        "deepseek-v4.1-flash:1017": ("exact", "deepseek/deepseek-v4.1-flash-1017"),  # Ollama's tag is OpenRouter's suffix
        "kimi-k3.1": ("family", "moonshotai/kimi-k3"),  # one version less precise, not the older kimi-k2
        "glm-5.3-air-preview": ("family", "z-ai/glm-5.3"),
        "gemini-9-pro": ("family", "~google/gemini-pro-latest"),  # only the model line is known
        "nothing-like-it": ("default", ""),
    }

    zai = SimpleNamespace(input_per_mtok=None, cached_input_per_mtok=None, output_per_mtok=None, model_prices={}, default_model="glm-5.3",
                          price_schedule={"tz": "UTC", "peak": [{"days": "mon-sun", "from": "00:00", "to": "01:00"}], "off_peak_factor": 0.5, "charges": "quota"})
    noon = datetime(2026, 11, 18, 12, tzinfo=UTC)  # off-peak; a quota schedule must not halve dollars
    assert pricing.cost_of(zai, "glm-5.3", 1_000_000, 0, 1_000_000, noon) == pytest.approx(0.07 + 1.4)
    assert pricing.price_source(zai, "glm-5.3")["estimate"] is True
    assert pricing.cost_of(None, "nothing-like-it", 1000, 0, 1000, noon) > 0  # even a removed provider is never "no price"
    assert pricing.price_source(provider(), "deepseek-flash")["estimate"] is False  # the provider's own price still wins
    price_book._loaded = False
