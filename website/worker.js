const BACKEND_ORIGIN = "https://nexusbothub.wispbyte.app";

const PAGE_ASSETS = new Map([
  ["/", "/"],
  ["/server-management", "/server-management.html"],
  ["/echo", "/echo.html"],
  ["/archives", "/archives.html"],
  ["/games", "/games.html"],
  ["/raids", "/raids.html"],
  ["/community", "/community.html"],
  ["/music", "/music.html"],
  ["/media", "/media.html"],
  ["/levels-social", "/levels-social.html"],
]);

function isBackendRoute(pathname) {
  return pathname === "/health" ||
    pathname.startsWith("/auth/") ||
    pathname.startsWith("/api/");
}

export default {
  async fetch(request, env) {
    const incomingUrl = new URL(request.url);
    const isPageRoute = PAGE_ASSETS.has(incomingUrl.pathname);

    // Keep the public homepage on Cloudflare Assets. Serve dashboard pages
    // from FastAPI so page routing and OAuth always use the same host and
    // the same forwarded-host/session-cookie context.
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
