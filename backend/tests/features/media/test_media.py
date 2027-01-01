import asyncio
import base64
from types import SimpleNamespace

from sqlmodel import Session

from app.features.media import tools as media
from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import AgentSession, Provider
from app.providers import client as providers

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)


def ctx():
    return SimpleNamespace(session=SimpleNamespace(id=987654321))


def test_vision_sends_the_image_to_the_model_and_refuses_bad_inputs(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "code_root", str(tmp_path))
    (tmp_path / "dot.png").write_bytes(PNG)
    (tmp_path / "notes.txt").write_text("hi")
    seen = {}

    async def fake_chat(messages, provider_id=None, model="", temperature=0.2, session_id=None, purpose="chat"):
        seen["content"] = messages[0]["content"]
        return "A single pixel."

    monkeypatch.setattr(providers, "chat", fake_chat)
    r = asyncio.run(media.vision_analyze({"image": "dot.png", "question": "What is it?"}, ctx()))
    assert r.ok and r.text == "A single pixel."
    assert seen["content"][0]["text"] == "What is it?" and seen["content"][1]["image_url"]["url"].startswith(
        "data:image/png;base64,"
    )
    for bad in (
        "notes.txt",
        "missing.png",
        "../x.png",
        "http://127.0.0.1/a.png",
        "http://192.168.0.1/a.png",
        "ftp://x/a.png",
    ):
        assert not asyncio.run(media.vision_analyze({"image": bad}, ctx())).ok, bad

    async def blind(*_a, **_k):
        raise providers.ProviderError("this model does not accept images")

    monkeypatch.setattr(providers, "chat", blind)
    out = asyncio.run(media.vision_analyze({"image": "dot.png"}, ctx()))
    assert not out.ok and "does not accept images" in out.text


def test_image_generation_needs_a_configured_model_and_saves_the_file(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "transfers_dir", str(tmp_path / "out"))
    off = asyncio.run(media.image_generate({"prompt": "a cat"}, ctx()))
    assert not off.ok and "SANCTUARY_IMAGE_MODEL" in off.text
    monkeypatch.setattr(settings, "image_model", "img-1")
    with Session(engine) as s:
        provider = Provider(name="image-test", base_url="https://img.test/v1", api_key_enc=providers.encrypt("img-key"))
        s.add(provider)
        s.commit()
        chat = AgentSession(title="image-test", provider_id=provider.id)
        s.add(chat)
        s.commit()
        provider_id, chat_id = provider.id, chat.id
    chat_ctx = SimpleNamespace(session=SimpleNamespace(id=chat_id))

    async def fake_post(base_url, key, body):
        assert key == "img-key", "the chat's own provider key must be used"
        assert body["model"] == "img-1" and body["prompt"] == "a cat"
        return {"data": [{"b64_json": base64.b64encode(PNG).decode()}]}

    try:
        monkeypatch.setattr(media, "_post_images", fake_post)
        r = asyncio.run(media.image_generate({"prompt": "a cat"}, chat_ctx))
        assert r.ok and list((tmp_path / "out").glob("image-*.png"))

        async def empty(*_):
            return {"data": []}

        monkeypatch.setattr(media, "_post_images", empty)
        assert not asyncio.run(media.image_generate({"prompt": "a cat"}, chat_ctx)).ok
    finally:
        with Session(engine) as s:
            s.delete(s.get(AgentSession, chat_id))
            s.commit()
            s.delete(s.get(Provider, provider_id))
            s.commit()


def test_say_speaks_through_the_desktop_service(monkeypatch):
    calls = []

    class Proc:
        async def wait(self):
            return 0

    async def fake_exec(*argv, **_):
        calls.append(argv)
        return Proc()

    monkeypatch.setattr(media.shutil, "which", lambda name: "/usr/bin/spd-say")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    assert asyncio.run(media.say({"text": "  Your   build\nis done "}, ctx())).ok
    assert calls == [("spd-say", "--", "Your build is done")]
    assert not asyncio.run(media.say({"text": "  "}, ctx())).ok
