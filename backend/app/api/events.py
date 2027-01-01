"""Server-sent events: one stream carries every chat's changes, so the dashboard needn't poll."""

import asyncio
import json
import re

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.agent import live_bus as bus
from app.foundation.config import settings

router = APIRouter()
CLIENT = re.compile(r"^[A-Za-z0-9-]{8,64}$")


@router.get("/api/v1/agent/events")
async def events(request: Request, token: str | None = None, client: str = "") -> StreamingResponse:
    if settings.api_token and token != settings.api_token:
        raise HTTPException(401, "unauthenticated")
    # The page's id for per-mission frames (POST /orchestra/watch); anything else is ignored, never an error.
    queue = bus.subscribe(client if CLIENT.match(client) else "")

    async def gen():
        try:
            yield "retry: 1500\n\n"
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15)
                except TimeoutError:
                    yield ": ping\n\n"
                    continue
                if event is bus.CLOSED:  # the server dropped this client for falling behind: end, so it reconnects
                    return
                yield f"data: {json.dumps(event, default=str)}\n\n"
        finally:
            bus.unsubscribe(queue)

    return StreamingResponse(
        gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )
