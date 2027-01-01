"""Media tools: look at an image, make an image, speak aloud.

vision_analyze sends the image to the chat's own model (or settings.vision_model), which must accept images; a model that
does not reports an error, which the agent passes on. image_generate needs settings.image_model and a provider that offers
the OpenAI-style /images/generations. say uses the desktop speech service (spd-say).
"""

import asyncio
import base64
import ipaddress
import mimetypes
import shutil
import socket
import tempfile
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx
from sqlmodel import Session

from app.agent.registry import tool
from app.agent.types import ACT, ToolContext, ToolResult
from app.features.code import codekit
from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import AgentSession
from app.providers import client as providers

MAX_IMAGE = 5_000_000
IMAGE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}


def _public(url: str) -> None:
    """Only the public internet: the server must not be talked into reading things on the owner's network."""
    parts = urlparse(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("Only http(s) image URLs are supported.")
    for info in socket.getaddrinfo(parts.hostname, None):
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise ValueError("That address is not on the public internet.")


async def _load(source: str) -> tuple[bytes, str]:
    if source.startswith(("http://", "https://")):
        await asyncio.to_thread(_public, source)
        async with httpx.AsyncClient(timeout=30, follow_redirects=False) as client:
            r = await client.get(source)
        mime = r.headers.get("content-type", "").split(";")[0]
        if r.status_code != 200 or not mime.startswith("image/"):
            raise ValueError(f"The URL did not return an image ({r.status_code}, {mime or 'no type'}).")
        if len(r.content) > MAX_IMAGE:
            raise ValueError("The image is larger than 5 MB.")
        return r.content, mime
    path = codekit.guard(source)
    mime = IMAGE_TYPES.get(path.suffix.lower())
    if not mime or not path.is_file():
        raise ValueError("Give a path to a png, jpg, gif or webp file, or an https URL.")
    if path.stat().st_size > MAX_IMAGE:
        raise ValueError("The image is larger than 5 MB.")
    return path.read_bytes(), mime


@tool(
    "vision_analyze",
    "Look at an image (a file in the workspace or a public https URL) and answer a question about it. Needs a model that accepts images.",
    {
        "type": "object",
        "properties": {"image": {"type": "string"}, "question": {"type": "string"}},
        "required": ["image"],
    },
)
async def vision_analyze(args: dict, ctx: ToolContext) -> ToolResult:
    try:
        data, mime = await _load(str(args["image"]))
    except (ValueError, codekit.CodeError, OSError) as exc:
        return ToolResult(text=str(exc), ok=False)
    url = f"data:{mime};base64,{base64.b64encode(data).decode()}"
    question = str(args.get("question") or "Describe this image in detail.")
    content = [{"type": "text", "text": question}, {"type": "image_url", "image_url": {"url": url}}]
    return await _look(ctx.session.id, content, "an image")


async def _look(session_id: int, content: list[dict], what: str) -> ToolResult:
    """Ask the chat's own model (or settings.vision_model) about images."""
    with Session(engine) as s:
        chat = s.get(AgentSession, session_id)
        provider_id, model = (chat.provider_id, chat.model) if chat else (None, "")
    try:
        answer = await providers.chat(
            [{"role": "user", "content": content}],
            provider_id,
            settings.vision_model or model,
            session_id=session_id,
            purpose="media",
        )
    except providers.ProviderError as exc:
        return ToolResult(text=f"The model could not look at {what}: {exc}", ok=False, summary="Vision failed")
    return ToolResult(text=answer or "(no answer)", summary=f"Looked at {what}")


async def _post_images(base_url: str, key: str, body: dict) -> dict:
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    async with httpx.AsyncClient(timeout=180) as client:
        r = await client.post(base_url.rstrip("/") + "/images/generations", headers=headers, json=body)
    if r.status_code >= 400:
        raise ValueError(f"The provider returned {r.status_code}: {r.text[:160]}")
    return r.json()


@tool(
    "image_generate",
    "Make an image from a description and save it to the transfers folder. Returns the file path. Needs an image model set up.",
    {
        "type": "object",
        "properties": {"prompt": {"type": "string"}, "size": {"type": "string", "description": "such as 1024x1024"}},
        "required": ["prompt"],
    },
    risk=ACT,
)
async def image_generate(args: dict, ctx: ToolContext) -> ToolResult:
    if not settings.image_model:
        return ToolResult(
            text="Image generation is not set up. The owner can set SANCTUARY_IMAGE_MODEL to an image model their provider offers.",
            ok=False,
            summary="Not set up",
        )
    with Session(engine) as s:
        chat = s.get(AgentSession, ctx.session.id)
        p = providers.resolve(s, chat.provider_id if chat else None)
        base_url, key = p.base_url, providers.key_for(p)
    body = {"model": settings.image_model, "prompt": str(args["prompt"]), "n": 1, "response_format": "b64_json"}
    if args.get("size"):
        body["size"] = str(args["size"])
    try:
        item = ((await _post_images(base_url, key, body)).get("data") or [{}])[0]
        if item.get("b64_json"):
            blob = base64.b64decode(item["b64_json"])
        elif item.get("url"):
            await asyncio.to_thread(_public, item["url"])
            async with httpx.AsyncClient(timeout=60) as client:
                blob = (await client.get(item["url"])).content
        else:
            raise ValueError("The provider returned no image.")
    except (ValueError, httpx.HTTPError, providers.ProviderError) as exc:
        return ToolResult(text=f"Could not make the image: {exc}", ok=False, summary="Image failed")
    out = Path(settings.transfers_dir)
    out.mkdir(parents=True, exist_ok=True)
    ext = mimetypes.guess_extension("image/png") if blob[:4] == b"\x89PNG" else ".jpg"
    path = out / f"image-{int(time.time())}{ext}"
    path.write_bytes(blob)
    return ToolResult(text=f"Saved {path} ({len(blob) // 1000} KB).", summary="Made an image")


@tool(
    "say",
    "Speak a short sentence aloud on the owner's computer (when they asked to be told out loud, or something is urgent).",
    {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
    risk=ACT,
)
async def say(args: dict, ctx: ToolContext) -> ToolResult:
    text = " ".join(str(args["text"]).split())[:300]
    if not text or not shutil.which("spd-say"):
        return ToolResult(text="Nothing to say, or no speech service on this computer.", ok=False)
    proc = await asyncio.create_subprocess_exec("spd-say", "--", text, stderr=asyncio.subprocess.DEVNULL)
    await proc.wait()
    return ToolResult(text="Said it aloud.", summary=f"Said: {text[:40]}")


MAX_VIDEO = 300_000_000
VIDEO_TYPES = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
_POLL_S = 5


async def _run(*argv: str, timeout: int = 60) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        *argv, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        return 124, "timed out"
    return proc.returncode or 0, out.decode(errors="replace")


@tool(
    "video_analyze",
    "Watch a video file in the workspace by looking at evenly spaced frames, and answer a question about it. Needs ffmpeg and a "
    "model that accepts images. frames is how many to look at (2 to 8, default 6).",
    {
        "type": "object",
        "properties": {"video": {"type": "string"}, "question": {"type": "string"}, "frames": {"type": "integer"}},
        "required": ["video"],
    },
)
async def video_analyze(args: dict, ctx: ToolContext) -> ToolResult:
    if not shutil.which("ffmpeg"):
        return ToolResult(text="ffmpeg is not installed on this computer.", ok=False)
    try:
        path = codekit.guard(str(args["video"]))
    except codekit.CodeError as exc:
        return ToolResult(text=str(exc), ok=False)
    if path.suffix.lower() not in VIDEO_TYPES or not path.is_file():
        return ToolResult(text="Give a path to a video file (mp4, mov, mkv, webm, avi).", ok=False)
    if path.stat().st_size > MAX_VIDEO:
        return ToolResult(text="The video is larger than 300 MB.", ok=False)
    _, out = await _run("ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path))
    try:
        length = float(out.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return ToolResult(text="Could not read the video's length; is it a valid video?", ok=False)
    n = max(2, min(int(args.get("frames") or 6), 8))
    content: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="edith-frames-") as d:
        for i in range(n):
            at = round(length * (i + 0.5) / n, 2)
            frame = Path(d) / f"f{i}.jpg"
            code, _ = await _run(
                "ffmpeg",
                "-v",
                "error",
                "-ss",
                str(at),
                "-i",
                str(path),
                "-frames:v",
                "1",
                "-vf",
                "scale=768:-2",
                "-q:v",
                "5",
                str(frame),
            )
            if code or not frame.exists():
                continue
            jpeg = base64.b64encode(frame.read_bytes()).decode()
            content.append({"type": "text", "text": f"Frame at {at:.1f}s of {length:.1f}s:"})
            content.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + jpeg}})
    frames = len(content) // 2
    if not frames:
        return ToolResult(text="Could not pull any frames out of that video.", ok=False)
    question = str(args.get("question") or "Describe what happens in this video.")
    content.insert(0, {"type": "text", "text": f"These are {frames} frames from one video, in order. {question}"})
    res = await _look(ctx.session.id, content, "the video")
    if res.ok:
        res.summary = f"Watched {path.name} ({frames} frames)"
    return res


async def _video_api(method: str, path: str, body: dict | None = None) -> httpx.Response:
    with Session(engine) as s:
        p = providers.resolve(s, None)
        base_url, key = p.base_url, providers.key_for(p)
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    async with httpx.AsyncClient(timeout=120, follow_redirects=True) as client:
        return await client.request(method, base_url.rstrip("/") + path, headers=headers, json=body)


async def _save_video(job: str) -> ToolResult:
    r = await _video_api("GET", f"/videos/{job}/content")
    if r.status_code != 200 or not r.content:
        return ToolResult(text=f"The provider has no finished video for job {job} ({r.status_code}).", ok=False)
    out = Path(settings.transfers_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"video-{job[-8:]}-{int(time.time())}.mp4"
    path.write_bytes(r.content)
    return ToolResult(text=f"Saved {path} ({len(r.content) // 1000} KB).", summary="Made a video")


@tool(
    "video_generate",
    "Make a short video from a description (it can take minutes). Waits up to four minutes; if it is still rendering you get a job "
    "id to pass to video_fetch later. Needs a video model set up with a provider that offers the OpenAI-style videos API.",
    {
        "type": "object",
        "properties": {
            "prompt": {"type": "string"},
            "seconds": {"type": "integer"},
            "size": {"type": "string", "description": "such as 1280x720"},
        },
        "required": ["prompt"],
    },
    risk=ACT,
)
async def video_generate(args: dict, ctx: ToolContext) -> ToolResult:
    if not settings.video_model:
        return ToolResult(
            text="Video generation is not set up. The owner can set SANCTUARY_VIDEO_MODEL to a video model their provider offers.",
            ok=False,
            summary="Not set up",
        )
    body: dict = {"model": settings.video_model, "prompt": str(args["prompt"])}
    if args.get("seconds"):
        body["seconds"] = str(int(args["seconds"]))
    if args.get("size"):
        body["size"] = str(args["size"])
    job = ""
    try:
        r = await _video_api("POST", "/videos", body)
        if r.status_code >= 400:
            raise ValueError(f"the provider returned {r.status_code}: {r.text[:160]}")
        job = str(r.json().get("id", ""))
        if not job:
            raise ValueError("the provider returned no job id")
        for _ in range(240 // max(_POLL_S, 1)):
            state = (await _video_api("GET", f"/videos/{job}")).json()
            if state.get("status") == "completed":
                return await _save_video(job)
            if state.get("status") == "failed":
                raise ValueError(f"rendering failed: {str(state.get('error') or '')[:160]}")
            await asyncio.sleep(_POLL_S)
    except (ValueError, httpx.HTTPError) as exc:
        return ToolResult(text=f"Could not make the video: {exc}", ok=False, summary="Video failed")
    return ToolResult(
        text=f"Still rendering. Job id: {job}. Call video_fetch with it in a few minutes.",
        summary="Video still rendering",
    )


@tool(
    "video_fetch",
    "Download a video that video_generate was still rendering, by its job id.",
    {"type": "object", "properties": {"job": {"type": "string"}}, "required": ["job"]},
    risk=ACT,
)
async def video_fetch(args: dict, ctx: ToolContext) -> ToolResult:
    job = str(args["job"]).strip()
    if not job or not job.replace("_", "").replace("-", "").isalnum():
        return ToolResult(text="That does not look like a job id.", ok=False)
    try:
        state = (await _video_api("GET", f"/videos/{job}")).json()
        if state.get("status") != "completed":
            return ToolResult(text=f"Job {job} is {state.get('status', 'unknown')}; try again later.", ok=False)
        return await _save_video(job)
    except (ValueError, httpx.HTTPError) as exc:
        return ToolResult(text=f"Could not fetch the video: {exc}", ok=False)
