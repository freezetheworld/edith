# Live browser view
Chromium-family browsers refuse some ports outright (`net::ERR_UNSAFE_PORT`), and the backend's port 6666 is one of them. A page that opens `ws://localhost:6666/...` never connects, and the agent browser panel sat on "Connecting…" while the agent kept working server-side.

- The page talks only to its own origin. REST, SSE and WebSockets all go through the Next rewrite (`next.config.ts`); sockets are built with `sameOriginWs()` in `src/lib/endpoints.ts`.
- `test/same-origin.test.ts` fails if frontend code names the backend address or builds a direct socket.
- After two failed attempts the stage shows the reason and a "Try again" button instead of "Connecting…" forever.
- The backend also checks the page's `Origin` on the stream (a page that can reach it can drive a signed-in browser). Allowed origins are `cors_origins` in `backend/app/foundation/config.py` (or `SANCTUARY_CORS_ORIGINS`). Add any new dashboard address there and restart `sanctuary-backend`. `tests/api/test_stream_origin.py` covers accepted and refused origins.
