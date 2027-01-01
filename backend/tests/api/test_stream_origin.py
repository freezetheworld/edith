"""Who may open the live browser stream: the dashboard's own addresses (the local ones and the tailnet one), nobody else."""

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.main import app

STREAM = "/api/v1/browser/stream"


@pytest.mark.parametrize(
    "origin", ["http://localhost:3100", "http://127.0.0.1:3100"]
)
def test_the_dashboards_own_addresses_get_the_stream(origin):
    with TestClient(app) as client, client.websocket_connect(STREAM, headers={"origin": origin}) as ws:
        first = ws.receive_json()
        assert "idle" in first or "tabs" in first or "url" in first  # a live view of the browser (or "not running")


@pytest.mark.parametrize(
    "origin",
    [
        "https://evil.example",
        "http://localhost:6666",
        "http://localhost:3100.evil.example",
        "http://127.0.0.1:3100.evil.example",
    ],
)
def test_other_pages_are_refused(origin):
    with TestClient(app) as client:
        with (
            pytest.raises(WebSocketDisconnect) as refused,
            client.websocket_connect(STREAM, headers={"origin": origin}),
        ):
            pass
    assert refused.value.code == 4403
