"""Starting, stopping and configuring the agent browser. The live view never starts it; these are the deliberate ways to."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.features.browser import settings as browser_settings
from app.features.browser.engine import browser

router = APIRouter(prefix="/browser", tags=["browser"])


class BrowserSettings(BaseModel):
    idle_minutes: int | None = None  # 0 = never close it automatically


def _all() -> dict:
    return {
        **browser.status(),
        "idle_minutes": browser_settings.idle_minutes(),
    }


@router.get("/status")
def status() -> dict:
    return {"data": _all()}


@router.get("/tabs")
async def tabs() -> dict:
    if not browser.status()["running"] or not (browser._ctx):  # noqa: SLF001 - a read-only look, never a launch
        return {"data": []}
    return {"data": await browser.tabs_info()}


@router.post("/start")
async def start() -> dict:
    try:
        await browser.start()
    except Exception as exc:
        raise HTTPException(502, f"Could not start the browser: {str(exc)[:160]}") from exc
    return {"data": _all()}


@router.post("/stop")
async def stop() -> dict:
    await browser.stop()
    return {"data": _all()}


@router.post("/restart")
async def restart() -> dict:
    try:
        await browser.restart()
    except Exception as exc:
        raise HTTPException(502, f"Could not restart the browser: {str(exc)[:160]}") from exc
    return {"data": _all()}


@router.put("/settings")
def put_settings(body: BrowserSettings) -> dict:
    if body.idle_minutes is not None:
        if not 0 <= body.idle_minutes <= 720:
            raise HTTPException(422, "Idle minutes must be between 0 and 720.")
        browser_settings.put("browser_idle_minutes", str(body.idle_minutes))
    return {"data": _all()}
