"""One tool: play a YouTube video for the person in the dashboard's YouTube panel. YouTube only — no other site."""

import re
from urllib.parse import parse_qs, urlparse

from app.agent.registry import tool
from app.agent.types import ACT, ToolContext, ToolResult

# The only hosts a video may come from. Anything else is refused, so the panel can never become a browser.
ALLOWED_HOSTS = (
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "www.youtu.be",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
)

ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
PATH_ID = re.compile(r"^/(?:embed|shorts|live)/([A-Za-z0-9_-]{11})")

# What the panel plays: the last video the agent started. One dashboard, one player.
_playing: dict[str, str | None] = {"video_id": None, "url": None}


def now_playing() -> dict[str, str | None]:
    return dict(_playing)


def video_id(url: str) -> str | None:
    """The 11-character id of a YouTube watch/shorts/embed/live link, or None for anything else."""
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return None
    host = (parsed.netloc or "").lower()
    if host not in ALLOWED_HOSTS:
        return None
    if host.endswith("youtu.be"):
        found = parsed.path.lstrip("/").split("/")[0]
    else:
        found = (parse_qs(parsed.query).get("v") or [None])[0]
        if not found and (match := PATH_ID.match(parsed.path)):
            found = match.group(1)
    return found if found and ID.match(found) else None


@tool(
    name="play_youtube_video",
    description="Play a YouTube video for the person in the dashboard's YouTube panel. Takes any youtube.com or "
    "youtu.be link (watch, shorts, embed or live); every other site is refused.",
    parameters={
        "type": "object",
        "properties": {"url": {"type": "string", "description": "The YouTube link to play."}},
        "required": ["url"],
    },
    risk=ACT,
)
async def play_youtube_video(args: dict, ctx: ToolContext) -> ToolResult:
    url = str(args.get("url") or "")
    vid = video_id(url)
    if not vid:
        return ToolResult(
            text=f"{url!r} is not a YouTube link. Only youtube.com and youtu.be videos can be played.",
            ok=False,
        )
    watch = f"https://www.youtube.com/watch?v={vid}"
    _playing["video_id"] = vid
    _playing["url"] = watch
    return ToolResult(
        text=f"Playing {watch} in the YouTube panel.",
        summary=f"YouTube: {watch}",
        ok=True,
        tab="youtube",
    )
