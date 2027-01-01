"""Several API keys (or several subscription accounts) for one provider, used in turn.

A provider has its main key (`api_key_enc`) and any number of `extra_keys`, each `{id, label, enc, hint, enabled}`. A call
uses the first key that is enabled and not resting. When a key is out of quota, rate-limited or refused, it rests for a
while and the SAME provider is tried again with the next key, before Auto moves on to another provider. Only when every
key has failed does the provider itself count as failed. Rest times live in memory: a restart simply tries every key.
"""

import secrets
import time
from dataclasses import dataclass

MAIN = "main"
KEY_KINDS = frozenset({"quota", "auth"})  # what one account can be out of while the next one is fine
REST_S = {"quota": 30 * 60, "auth": 60 * 60}
PAID_QUOTA_REST_S = 3 * 60 * 60

_resting: dict[tuple[int, str], tuple[float, str]] = {}  # (provider id, key id) -> (rest until, why)


@dataclass(frozen=True)
class Key:
    id: str
    label: str
    enc: str
    hint: str
    enabled: bool = True


def all_keys(p) -> list[Key]:
    """The main key first, then the extra ones in the order the owner listed them."""
    main = getattr(p, "api_key_enc", "")
    out = [Key(MAIN, "Main key", main, getattr(p, "key_hint", ""), True)] if main else []
    for k in getattr(p, "extra_keys", None) or []:
        if k.get("enc"):
            out.append(Key(str(k["id"]), str(k.get("label") or "Key"), k["enc"], str(k.get("hint", "")), bool(k.get("enabled", True))))
    return out


def resting(provider_id: int, key_id: str) -> tuple[float, str] | None:
    entry = _resting.get((provider_id, key_id))
    if entry and entry[0] > time.time():
        return entry
    _resting.pop((provider_id, key_id), None)
    return None


def usable(p) -> list[Key]:
    """Keys to try now, in order. If every enabled key is resting, all of them: better to try than to refuse outright."""
    enabled = [k for k in all_keys(p) if k.enabled]
    awake = [k for k in enabled if not resting(p.id, k.id)]
    return awake or enabled


def rest(p, key_id: str, kind: str) -> None:
    seconds = PAID_QUOTA_REST_S if kind == "quota" and getattr(p, "plan", "") == "paid" else REST_S.get(kind, 0)
    if seconds:
        _resting[(p.id, key_id)] = (time.time() + seconds, kind)


def wake(provider_id: int, key_id: str) -> None:
    _resting.pop((provider_id, key_id), None)


def new_id() -> str:
    return secrets.token_hex(4)


def public(p) -> list[dict]:
    """What the API shows of each key: never the key itself."""
    out = []
    for k in all_keys(p):
        rest_ = resting(p.id, k.id)
        out.append(
            {
                "id": k.id,
                "label": k.label,
                "hint": k.hint,
                "enabled": k.enabled,
                "resting_until": rest_[0] if rest_ else None,
                "resting_why": rest_[1] if rest_ else None,
            }
        )
    return out
