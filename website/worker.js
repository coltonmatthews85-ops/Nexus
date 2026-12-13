const BACKEND_ORIGIN = "https://nexusbothub.wispbyte.app";

const RETIRED_MODULE_PATHS = new Set([
  "/community", "/community.html", "/music", "/music.html",
  "/media", "/media.html", "/levels-social", "/levels-social.html",
  "/levels", "/levels.html", "/social", "/social.html",
  "/memes", "/memes.html", "/stickers", "/stickers.html",
  "/emojis", "/emojis.html", "/memes-stickers-emojis",
]);

// Dedicated Music, Media, and Levels/Social pages have been retired.
const PAGE_ASSETS = new Map([
  ["/", "/"],
  ["/server-management", "/server-management.html"],
  ["/echo", "/echo.html"],
  ["/archives", "/archives.html"],
  ["/games", "/games.html"],
  ["/raids", "/raids.html"],
]);

function isBackendRoute(pathname) {
  return pathname === "/health" ||
    pathname.startsWith("/auth/") ||
    pathname.startsWith("/api/");
}

export default {
  async fetch(request, env) {
    const incomingUrl = new URL(request.url);
    if (RETIRED_MODULE_PATHS.has(incomingUrl.pathname)) {
      return new Response("This NEXUS module has been permanently retired.", {
        status: 410,
        headers: { "content-type": "text/plain; charset=utf-8", "cache-control": "no-store" },
      });
    }
    const isPageRoute = PAGE_ASSETS.has(incomingUrl.pathname);

    // The homepage must come from the current Cloudflare Assets bundle.
    // Do not proxy "/" to the backend: its older local index.html can bring
    // retired module cards back even after the Cloudflare assets are updated.
    if (incomingUrl.pathname === "/" &&
        (request.method === "GET" || request.method === "HEAD")) {
      if (!env.ASSETS) {
        return new Response("NEXUS homepage assets are not configured.", {
          status: 503,
          headers: { "content-type": "text/plain; charset=utf-8", "cache-control": "no-store" },
        });
      }
      // Cloudflare Assets may not resolve "/" when html_handling is "none".
      // Request the exact deployed homepage file instead. Never fall through
      // to the backend's older index.html if the asset is missing.
      const indexUrl = new URL("/index.html", incomingUrl);
      const indexRequest = new Request(indexUrl, request);
      return await env.ASSETS.fetch(indexRequest);
    }

    // Serve dashboard pages from FastAPI so page routing and OAuth use the
    // same host and forwarded-host/session-cookie context.
    if (!isBackendRoute(incomingUrl.pathname) &&
        !isPageRoute &&
        (request.method === "GET" || request.method === "HEAD") &&
        env.ASSETS) {
      const assetResponse = await env.ASSETS.fetch(request);
      if (assetResponse.status !== 404) return assetResponse;
    }

    if (request.method === "GET" || request.method === "HEAD" || request.method === "OPTIONS" || request.method === "POST" || request.method === "PUT" || request.method === "PATCH" || request.method === "DELETE") {
      const upstreamUrl = new URL(incomingUrl.pathname + incomingUrl.search, BACKEND_ORIGIN);
      const headers = new Headers(request.headers);
      headers.set("x-forwarded-proto", incomingUrl.protocol.slice(0, -1));
      headers.set("x-forwarded-host", incomingUrl.host);

      const upstreamRequest = new Request(upstreamUrl, {
        method: request.method,
        headers,
        body: ["GET", "HEAD"].includes(request.method) ? undefined : request.body,
        redirect: "manual",
      });

      try {
        return await fetch(upstreamRequest, { redirect: "manual" });
      } catch (error) {
        return new Response("NEXUS backend is temporarily unreachable.", {
          status: 502,
          headers: { "content-type": "text/plain; charset=utf-8" },
        });
      }
    }

    return new Response("Method not allowed.", { status: 405 });
  },
};
