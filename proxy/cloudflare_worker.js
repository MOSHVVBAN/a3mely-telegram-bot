/**
 * A3MELY Universal Edge Proxy (Cloudflare Worker — $0 Free Tier: 100k req/day).
 * - Keeps your Hugging Face Space 100% PRIVATE forever (zero source-code exposure).
 * - Hides the `hf.space` backend URL completely across HTTP APIs, Downloads, AND WebSockets (`wss://`).
 * - Injects `HF_TOKEN` server-side for Private Space authentication while forwarding user tokens safely.
 *
 * Setup (60 seconds on Cloudflare Dashboard -> Workers & Pages -> Create Worker):
 * 1. Paste this script and Deploy.
 * 2. Settings -> Variables & Secrets -> Add Secret: `HF_TOKEN` (your HF Read token).
 * 3. Add Secret or Variable: `TARGET_ORIGIN` = `https://moshvvban-a3mely-bot.hf.space`.
 * 4. Copy your Worker URL (e.g. `https://a3mely-edge.<subdomain>.workers.dev`) and use it in `web-app`.
 */
const ALLOWED_PREFIXES = ["/api/web/", "/api/device/", "/download/", "/health"];

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const allowed = ALLOWED_PREFIXES.some((p) => url.pathname === p || url.pathname.startsWith(p));
    if (!allowed) {
      return new Response("Not Found", { status: 404 });
    }

    const targetOrigin = (env.TARGET_ORIGIN || "https://moshvvban-a3mely-bot.hf.space").replace(/\/+$/, "");
    const headers = new Headers(request.headers);

    // Preserve user/device auth while authenticating to a Private HF Space
    const clientAuth = headers.get("Authorization");
    if (env.HF_TOKEN) {
      if (clientAuth) {
        if (url.pathname.startsWith("/api/device/")) {
          headers.set("X-Device-Token", clientAuth);
        } else {
          headers.set("X-User-Authorization", clientAuth);
        }
      }
      headers.set("Authorization", `Bearer ${env.HF_TOKEN}`);
    }

    const targetUrl = targetOrigin + url.pathname + url.search;
    // Pass WebSocket upgrades & HTTP/SSE streams transparently
    return fetch(targetUrl, {
      method: request.method,
      headers,
      body: request.method === "GET" || request.method === "HEAD" ? undefined : request.body,
      redirect: "manual",
    });
  },
};
