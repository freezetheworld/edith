import type { NextConfig } from "next";

// The browser only talks to this origin; /api/v1 is proxied to the FastAPI backend.
const API_URL = process.env.SANCTUARY_API_URL ?? "http://127.0.0.1:4000";

const SECURITY_HEADERS = [
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "X-Frame-Options", value: "SAMEORIGIN" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  { key: "Content-Security-Policy", value: "object-src 'none'; base-uri 'self'; frame-ancestors 'self'" },
];

const nextConfig: NextConfig = {
  poweredByHeader: false,
  // Next's gzip middleware buffers the live event stream (/api/v1/agent/events): messages and streamed words sat in the compressor
  // until a reload re-read them. Everything here is same-machine or behind a proxy, so compression buys nothing.
  compress: false,
  // Add the hostname here if you open the dev server through another name (a VPN or reverse proxy), e.g. "my-pc.example.ts.net".
  allowedDevOrigins: (process.env.SANCTUARY_DEV_ORIGINS ?? "").split(",").filter(Boolean),
  // Everything the page talks to (REST, the event stream, the browser socket) goes through this origin: /api/v1 is proxied below.
  // Nothing connects straight to the backend's port, so it does not matter that browsers refuse some ports (6666 among them) outright.
  async rewrites() {
    return [{ source: "/api/v1/:path*", destination: `${API_URL}/api/v1/:path*` }];
  },
  async headers() {
    return [{ source: "/:path*", headers: SECURITY_HEADERS }];
  },
};

export default nextConfig;
