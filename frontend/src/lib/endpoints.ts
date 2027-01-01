/**
 * A WebSocket URL on this page's own origin (ws or wss to match the page). The Next proxy carries it to the backend.
 *
 * Never connect a browser straight to the backend's port: browsers refuse some ports outright as "unsafe" (6666 is one:
 * net::ERR_UNSAFE_PORT), which left the live browser view stuck on "Connecting..." while the agent worked unseen. test/same-origin.test.ts
 * fails if any component builds a socket another way.
 */
export const sameOriginWs = (path: string) => `${window.location.protocol === "https:" ? "wss" : "ws"}://${window.location.host}${path}`;
