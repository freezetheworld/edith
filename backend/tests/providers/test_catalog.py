"""The model catalogue: context windows and the reasoning controls we know a provider accepts."""

from app.foundation.config import settings
from app.providers import catalog

ZAI = "https://api.z.ai/api/coding/paas/v4"
OPENAI = "https://api.openai.com/v1"
GROQ = "https://api.groq.com/openai/v1"


def test_known_windows_and_the_global_fallback():
    assert catalog.window_for("glm-5.3") == 200_000
    assert catalog.window_for("openai/gpt-oss-120b") == 131_072
    assert catalog.window_for("gemini-3.1-flash-lite") == 1_000_000
    assert catalog.window_for("a-model-we-have-never-seen") == settings.model_window_tokens


def test_reasoning_is_only_offered_where_the_provider_accepts_it():
    assert catalog.reasoning_kind(ZAI, "glm-5.3") == catalog.TOGGLE
    assert catalog.reasoning_kind(OPENAI, "gpt-5.4") == catalog.EFFORT
    assert catalog.reasoning_kind(GROQ, "openai/gpt-oss-120b") == catalog.EFFORT
    # The same model behind another gateway: no proof the parameter is accepted, so no control.
    assert catalog.reasoning_kind("https://ollama.com/v1", "glm-5.3") is None
    assert catalog.reasoning_kind(ZAI, "glm-4.5-air") is None


def test_reasoning_body_maps_to_each_provider_dialect():
    assert catalog.reasoning_body(ZAI, "glm-5.3", "off") == {"thinking": {"type": "disabled"}}
    assert catalog.reasoning_body(ZAI, "glm-5.3", "on") == {"thinking": {"type": "enabled"}}
    assert catalog.reasoning_body(ZAI, "glm-5.3", "") == {}
    assert catalog.reasoning_body(OPENAI, "gpt-5.4", "high") == {"reasoning_effort": "high"}
    assert catalog.reasoning_body(OPENAI, "gpt-5.4", "off") == {}  # effort models have no reliable "off"
    assert catalog.reasoning_body(GROQ, "openai/gpt-oss-120b", "low") == {"reasoning_effort": "low"}
