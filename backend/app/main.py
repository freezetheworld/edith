import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

import app.agent  # noqa: F401  (registers tools and profiles)
from app.agent import modes, runner
from app.api import agent as agent_router
from app.api import events as events_router
from app.api import files as files_router
from app.api import monitor as monitor_router
from app.api import projects as projects_router
from app.api import system as system_router
from app.core import Event
from app.features.browser import router_ws as browser_ws
from app.features.browser.engine import browser
from app.features.crew import agents as crew_agents
from app.features.devices import router as devices_router
from app.features.goal import plugin as goal  # noqa: F401  (register the goal tools and the /goal and /critic commands)
from app.features.manifest import plugins as feature_plugins
from app.features.panels import publish as panel_publish
from app.features.review import critic  # noqa: F401  (register the goal tools and the /goal and /critic commands)
from app.foundation.config import settings
from app.foundation.db import init_db
from app.foundation.security import require_token
from app.providers import client as providers
from app.providers import price_book
from app.providers import router as providers_router

# Python's default shows WARNING and up with no names; keep that level, add names, and let every push be traced (docs/47).
logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    providers.seed_from_env()
    providers.seed_plans()
    crew_agents.sync()  # a crew chat can be messaged again after a restart, before anything has delegated
    modes.sync()  # agent modes become profiles; EDITH is the default
    panel_publish.load()  # panels the agent published earlier come back
    runner.start()
    # Every plugin is declared in its FEATURE.toml; the app itself names none. A plugin that needs work at boot
    # subscribes to this event in its install, so startup work stays owned by the plugin that needs it.
    await runner.get_kernel().bus.emit(Event("app.start", 0, {}))
    browser.busy = runner.queue_depth
    browser.running = runner.live_sessions
    watchdog = asyncio.create_task(browser.watchdog())
    prices = asyncio.create_task(price_book.keep_fresh())  # every model gets a price (docs/43)
    yield
    watchdog.cancel()
    prices.cancel()
    await runner.shutdown()


app = FastAPI(title="Sanctuary API", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"], allow_headers=["*"])

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


@app.middleware("http")
async def same_origin_writes(request: Request, call_next):
    """CORS does not stop a no-cors POST: any page open in a browser on this machine could otherwise clear a chat's taint
    or switch off a plugin. A state-changing request that says where it came from must come from the dashboard.
    Requests with no Origin (curl, the notch, scripts on this machine) are unaffected; the API token still applies."""
    if request.method in UNSAFE_METHODS:
        origin = request.headers.get("origin")
        site = request.headers.get("sec-fetch-site")
        if (origin and origin not in settings.cors_origins) or site == "cross-site":
            return JSONResponse({"error": {"code": "cross_origin", "message": "Cross-site request refused."}}, status_code=403)
    return await call_next(request)


@app.exception_handler(HTTPException)
async def http_error(_: Request, exc: HTTPException) -> JSONResponse:
    # Same envelope the frontend's api() reads: {"error": {"code", "message"}}.
    return JSONResponse({"error": {"code": str(exc.detail), "message": str(exc.detail)}}, status_code=exc.status_code)


api = APIRouter(prefix="/api/v1")


@api.get("/health")
def health() -> dict:
    return {"data": {"status": "ok", "version": app.version, "time": datetime.now(UTC).isoformat()}}


protected = APIRouter(dependencies=[Depends(require_token)])
protected.include_router(agent_router.router)
protected.include_router(projects_router.router)
protected.include_router(monitor_router.router)
protected.include_router(system_router.router)
protected.include_router(files_router.router)
protected.include_router(providers_router.router)
protected.include_router(devices_router.router)


def _gate(name: str):
    """A gated feature router answers 404 while its plugin is switched off, as if it were not there."""

    def check() -> None:
        if runner.get_kernel().state(name) != "active":
            raise HTTPException(404, "This feature is switched off.")

    return check


# Every feature router comes from its FEATURE.toml; only the routers that belong to no one feature are listed above.
# `auth = "own"` mounts beside the protected ones rather than behind them: such a plugin authenticates its own callers (the
# phone facade uses device tokens, so the dashboard's API token would lock it out whenever the owner set one).
for spec in feature_plugins():
    if not spec.router:
        continue
    feature = spec.resolve(spec.router)
    dependencies = [Depends(_gate(spec.name))] if spec.gate else []
    (api if spec.auth == "own" else protected).include_router(feature, dependencies=dependencies)

api.include_router(protected)
app.include_router(api)
app.include_router(browser_ws.router)
app.include_router(events_router.router)
