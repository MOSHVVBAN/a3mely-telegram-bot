/**
 * A3MELY Edge API Proxy (Cloudflare Worker)
 * - Keeps Hugging Face Space 100% PRIVATE while allowing Android Companion to connect.
 * - Moves phone's Bearer token to `X-Device-Token` and injects `HF_TOKEN` for Private Space auth.
 * - Only allows `/api/device/*` and `/health` routes (blocks all other paths).
 *
 * Setup on Cloudflare Dashboard (Workers & Pages -> Create Worker):
 * 1. Paste this script and Deploy.
 * 2. Settings -> Variables & Secrets -> Add Secret: `HF_TOKEN` (HF Read token).
 * 3. Copy your Worker URL (e.g. https://a3mely-api.<subdomain>.workers.dev).
 *    Note: Free plan = 100k req/day; Paid ($5/mo) = 10M req/month (~330k+/day).
 */
const TARGET_ORIGIN = "https://moshvvban-a3mely-bot.hf.space";

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (!url.pathname.startsWith("/api/device/") && url.pathname !== "/health") {
      return new Response("Not Found", { status: 404 });
    }

    const headers = new Headers(request.headers);
    const phoneAuth = headers.get("Authorization");
    if (phoneAuth) {
      headers.set("X-Device-Token", phoneAuth);
    }
    if (env.HF_TOKEN) {
      headers.set("Authorization", `Bearer ${env.HF_TOKEN}`);
    }

    const targetUrl = TARGET_ORIGIN + url.pathname + url.search;
    return fetch(targetUrl, {
      method: request.method,
      headers,
      body: request.method === "GET" || request.method === "HEAD" ? undefined : request.body,
    });
  },
};
