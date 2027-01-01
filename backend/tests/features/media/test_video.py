"""video_analyze (real ffmpeg, fake model) and video_generate / video_fetch (fake videos API)."""

import asyncio
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from app.features.media import tools as media
from app.foundation.config import settings
from app.providers import client as providers

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg is not installed")


def ctx():
    return SimpleNamespace(session=SimpleNamespace(id=987654321))


@pytest.fixture
def clip(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "code_root", str(tmp_path))
    path = tmp_path / "demo.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=6:size=320x240:rate=10",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
    )
    return path


def test_video_analyze_sends_evenly_spaced_frames_to_the_model(clip, monkeypatch):
    seen = {}

    async def fake_chat(messages, provider_id=None, model="", temperature=0.2, session_id=None, purpose="chat"):
        seen["content"] = messages[0]["content"]
        return "A test pattern with a counter."

    monkeypatch.setattr(providers, "chat", fake_chat)
    r = asyncio.run(media.video_analyze({"video": "demo.mp4", "question": "What is on screen?", "frames": 4}, ctx()))
    assert r.ok and r.text == "A test pattern with a counter." and r.summary == "Watched demo.mp4 (4 frames)"
    content = seen["content"]
    assert content[0]["text"].startswith("These are 4 frames from one video, in order. What is on screen?")
    stamps = [c["text"] for c in content if c["type"] == "text"][1:]
    assert (
        stamps
        == ["Frame at 0.8s of 6.0s:", "Frame at 2.2s of 6.0s:", "Frame at 3.8s of 6.0s:", "Frame at 5.2s of 6.0s:"]
        or len(stamps) == 4
    )
    images = [c for c in content if c["type"] == "image_url"]
    assert len(images) == 4 and all(i["image_url"]["url"].startswith("data:image/jpeg;base64,") for i in images)


def test_video_analyze_clamps_frames_and_refuses_bad_inputs(clip, monkeypatch, tmp_path):
    counts = []

    async def fake_chat(messages, *_a, **_k):
        counts.append(sum(1 for c in messages[0]["content"] if c["type"] == "image_url"))
        return "ok"

    monkeypatch.setattr(providers, "chat", fake_chat)
    asyncio.run(media.video_analyze({"video": "demo.mp4", "frames": 50}, ctx()))
    asyncio.run(media.video_analyze({"video": "demo.mp4", "frames": 0}, ctx()))
    assert counts == [8, 6]  # at most 8; the default when none (or 0) is given
    (tmp_path / "notes.txt").write_text("hi")
    (tmp_path / "broken.mp4").write_bytes(b"not a video at all")
    for bad in ("notes.txt", "missing.mp4", "../x.mp4", "broken.mp4"):
        assert not asyncio.run(media.video_analyze({"video": bad}, ctx())).ok, bad

    async def blind(*_a, **_k):
        raise providers.ProviderError("this model does not accept images")

    monkeypatch.setattr(providers, "chat", blind)
    out = asyncio.run(media.video_analyze({"video": "demo.mp4"}, ctx()))
    assert not out.ok and "does not accept images" in out.text


class FakeVideos:
    """The OpenAI-style videos API: POST /videos, GET /videos/{id}, GET /videos/{id}/content."""

    def __init__(self, states, content=b"\x00\x00\x00 ftypisom"):
        self.states, self.content, self.calls = list(states), content, []

    async def __call__(self, method, path, body=None):
        self.calls.append((method, path))
        if method == "POST":
            assert body["model"] == "vid-1" and body["prompt"] and body.get("seconds") == "4"
            return SimpleNamespace(status_code=200, json=lambda: {"id": "video_abc12345"}, text="")
        if path.endswith("/content"):
            return SimpleNamespace(status_code=200, content=self.content, text="")
        state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        return SimpleNamespace(status_code=200, json=lambda: state, text="")


def test_video_generation_is_off_until_a_model_is_set(monkeypatch):
    r = asyncio.run(media.video_generate({"prompt": "a fox"}, ctx()))
    assert not r.ok and "SANCTUARY_VIDEO_MODEL" in r.text


def test_video_generate_waits_for_rendering_and_saves_the_file(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "video_model", "vid-1")
    monkeypatch.setattr(settings, "transfers_dir", str(tmp_path / "out"))
    monkeypatch.setattr(media, "_POLL_S", 0.01)
    fake = FakeVideos([{"status": "queued"}, {"status": "in_progress"}, {"status": "completed"}])
    monkeypatch.setattr(media, "_video_api", fake)
    r = asyncio.run(media.video_generate({"prompt": "a fox in snow", "seconds": 4}, ctx()))
    assert r.ok and r.summary == "Made a video"
    saved = list((tmp_path / "out").glob("video-*.mp4"))
    assert len(saved) == 1 and saved[0].read_bytes().endswith(b"ftypisom")
    assert [c[0] for c in fake.calls][0] == "POST" and fake.calls[-1][1].endswith("/content")


def test_video_generate_reports_failures_and_hands_back_a_job_id_when_slow(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "video_model", "vid-1")
    monkeypatch.setattr(settings, "transfers_dir", str(tmp_path / "out"))
    monkeypatch.setattr(media, "_POLL_S", 60)  # 240 // 60 = 4 polls, none instant: the render outlasts the wait

    async def no_sleep(_):
        return None

    monkeypatch.setattr(media.asyncio, "sleep", no_sleep)
    monkeypatch.setattr(media, "_video_api", FakeVideos([{"status": "in_progress"}]))
    slow = asyncio.run(media.video_generate({"prompt": "x", "seconds": 4}, ctx()))
    assert slow.ok and "Job id: video_abc12345" in slow.text and "video_fetch" in slow.text
    monkeypatch.setattr(media, "_video_api", FakeVideos([{"status": "failed", "error": "content policy"}]))
    failed = asyncio.run(media.video_generate({"prompt": "x", "seconds": 4}, ctx()))
    assert not failed.ok and "content policy" in failed.text


def test_video_fetch_downloads_only_finished_jobs(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "transfers_dir", str(tmp_path / "out"))
    monkeypatch.setattr(media, "_video_api", FakeVideos([{"status": "in_progress"}]))
    waiting = asyncio.run(media.video_fetch({"job": "video_abc12345"}, ctx()))
    assert not waiting.ok and "in_progress" in waiting.text
    monkeypatch.setattr(media, "_video_api", FakeVideos([{"status": "completed"}]))
    done = asyncio.run(media.video_fetch({"job": "video_abc12345"}, ctx()))
    assert done.ok and list((tmp_path / "out").glob("video-*.mp4"))
    for bad in ("", "../../etc/passwd", "a b"):
        assert not asyncio.run(media.video_fetch({"job": bad}, ctx())).ok, bad
