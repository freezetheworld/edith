"""The boundary doc 48 draws: a keyless provider on a local or private address can be picked (selectable), but Auto
routing (usable) is unchanged — it still needs a key, a sign-in, or localhost."""

from app.foundation.models import Provider
from app.providers import client as providers


def make(base_url: str, key: bool = False) -> Provider:
    return Provider(
        name="p",
        base_url=base_url,
        api_key_enc=providers.encrypt("k") if key else "",
        default_model="m",
    )


def test_private_address_is_selectable_but_not_usable():
    p = make("http://10.251.0.11:11434/v1")  # a relay on a private subnet
    assert providers._selectable(p)
    assert not providers._usable(p)


def test_tailscale_address_is_selectable():
    assert providers._selectable(make("http://100.64.0.7:4000"))


def test_local_hostname_is_selectable():
    assert providers._selectable(make("http://ollama.lan:11434"))


def test_public_address_without_key_is_neither():
    p = make("https://api.example.com/v1")
    assert not providers._selectable(p)
    assert not providers._usable(p)


def test_a_key_makes_a_public_provider_usable_and_selectable():
    p = make("https://api.example.com/v1", key=True)
    assert providers._usable(p)
    assert providers._selectable(p)
