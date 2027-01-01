"""What we know about a model: its context window and whether it can be told how hard to think.

OpenAI-compatible /models lists rarely say either, so this is a small, pattern-based catalogue of the families we use, with
settings.model_window_tokens as the fallback. Keep it honest: a wrong guess only affects the context meter and when older turns
are summarised, never what the model is asked.
"""

import re

from app.foundation.config import settings

# Largest input the model accepts, in tokens. First match wins; families are ordered longest-first where they overlap.
WINDOWS: tuple[tuple[str, int], ...] = (
    ("gemini-3", 1_000_000),
    ("gemini-2.5", 1_000_000),
    ("gpt-4.1", 1_000_000),
    ("gpt-5", 400_000),
    ("o4", 200_000),
    ("o3", 200_000),
    ("o1", 200_000),
    ("grok-4", 256_000),
    ("claude", 200_000),
    ("kimi-k3", 262_144),
    ("kimi-k2", 262_144),
    ("qwen3", 262_144),
    ("codestral", 262_144),
    ("glm-5", 200_000),
    ("glm-4.6", 200_000),
    ("glm-4.7", 200_000),
    ("glm-4.5", 131_072),
    ("deepseek", 131_072),
    ("gpt-oss", 131_072),
    ("llama", 131_072),
    ("nemotron", 131_072),
    ("mistral", 131_072),
    ("devstral", 131_072),
    ("gemma", 131_072),
    ("mercury", 128_000),
)

# How a provider lets us control thinking. "toggle" = on/off (Z.ai's thinking), "effort" = low/medium/high (OpenAI-style).
TOGGLE = "toggle"
EFFORT = "effort"


def window_for(model: str) -> int:
    name = (model or "").lower()
    for pattern, size in WINDOWS:
        if pattern in name:
            return size
    return settings.model_window_tokens


def reasoning_kind(base_url: str, model: str) -> str | None:
    """Only where it is known to work: a wrong parameter is a failed request, which is worse than a missing control."""
    host, name = (base_url or "").lower(), (model or "").lower()
    if "z.ai" in host and (name.startswith("glm-5") or name.startswith("glm-4.6") or name.startswith("glm-4.7")):
        return TOGGLE
    if "api.deepseek.com" in host:  # api-docs.deepseek.com/guides/thinking_mode: {"thinking": {"type": ...}}, on by default
        return TOGGLE
    if "api.openai.com" in host and (name.startswith("gpt-5") or re.match(r"^o[134]", name)):
        return EFFORT
    if "groq.com" in host and "gpt-oss" in name:
        return EFFORT
    return None


def effort_levels(kind: str | None) -> list[str]:
    if kind == TOGGLE:
        return ["", "on", "off"]
    if kind == EFFORT:
        return ["", "low", "medium", "high"]
    return []


def reasoning_body(base_url: str, model: str, effort: str) -> dict:
    """The request fields that carry the chosen effort. Empty when the provider/model cannot take one."""
    kind = reasoning_kind(base_url, model)
    if kind == TOGGLE:
        if effort == "off":
            return {"thinking": {"type": "disabled"}}
        if effort in ("on", "low", "medium", "high"):
            return {"thinking": {"type": "enabled"}}
    if kind == EFFORT and effort in ("low", "medium", "high"):
        return {"reasoning_effort": effort}
    return {}


def info(base_url: str, model: str) -> dict:
    kind = reasoning_kind(base_url, model)
    window = window_for(model)
    return {
        "model": model,
        "context_window": window,
        "compact_at": int(window * settings.compress_at),
        "reasoning": kind,
        "effort_levels": effort_levels(kind),
    }
