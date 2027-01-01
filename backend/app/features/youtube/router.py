"""The one route the YouTube panel needs: what is playing now."""

from fastapi import APIRouter

from app.features.youtube import tools

router = APIRouter(prefix="/youtube")


@router.get("/current")
def current() -> dict:
    """The video the agent last started, for the panel to play. A YouTube id, never a URL to follow."""
    return {"data": tools.now_playing()}
