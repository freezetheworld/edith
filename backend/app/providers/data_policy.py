"""Which providers and models may use your prompts for training.

Free tiers are often paid for with your data. This table says where we know (or have good reason to think) that is so, so the UI
can warn before you send something private, and Auto routing tries these last (routing.plan). You can still pick one yourself.
A provider that isn't listed is "unknown", never "safe".
Sources are the providers' own terms where we have them, otherwise community-maintained free-API directories. Verify before
relying on any entry, and tell me when one is wrong.
"""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Rule:
    host: str  # substring of the provider's base URL
    note: str
    source: str
    models: str | None = None  # regex on the model id; None = every model of this provider


RULES: tuple[Rule, ...] = (
    Rule(
        "generativelanguage.googleapis.com",
        "Google may use prompts sent on the free tier to improve its products. Paid-tier usage is not used for training.",
        "https://ai.google.dev/gemini-api/terms",
    ),
    Rule(
        "api.mistral.ai",
        "Mistral's free Experiment tier requires you to opt in to training on your prompts.",
        "https://mistral.ai/terms",
    ),
    Rule(
        "integrate.api.nvidia.com",
        "NVIDIA's free hosted models may keep prompts for up to 30 days and use them for training.",
        "https://build.nvidia.com/",
    ),
    Rule(
        "openrouter.ai",
        "Free OpenRouter models can be served by providers that log prompts and train on them. You can switch those endpoints off in OpenRouter's privacy settings.",
        "https://openrouter.ai/settings/privacy",
        models=r"(:free$|^openrouter/free$)",
    ),
    Rule(
        "api.kilo.ai",
        "Free Kilo models are run by partners that may use prompts for training.",
        "https://kilo.ai/",
        models=r"free",
    ),
    Rule(
        "zenmux.ai",
        "Free ZenMux models may use prompts for training. Check ZenMux's terms.",
        "https://zenmux.ai/",
        models=r"free",
    ),
    Rule(
        "router.requesty.ai",
        "Requesty says its free NVIDIA and Poolside models keep inputs for 30 days and may train on them.",
        "https://requesty.ai/",
        models=r"nvidia|poolside|nemotron|laguna",
    ),
)


def rule_for(base_url: str, model: str = "") -> Rule | None:
    """The rule that applies to this provider (and, if given, this model), or None."""
    for r in RULES:
        if r.host not in base_url:
            continue
        if r.models is None or (model and re.search(r.models, model, re.I)):
            return r
    return None


def provider_flag(base_url: str) -> dict | None:
    """Warning for the whole provider (every model)."""
    r = next((x for x in RULES if x.host in base_url and x.models is None), None)
    return {"note": r.note, "source": r.source} if r else None


def models_flag(base_url: str) -> dict | None:
    """Warning that applies only to some of this provider's models (e.g. its free ones)."""
    r = next((x for x in RULES if x.host in base_url and x.models is not None), None)
    return {"note": r.note, "source": r.source} if r else None
