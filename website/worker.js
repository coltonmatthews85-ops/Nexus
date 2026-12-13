const BACKEND_ORIGIN = "https://nexusbothub.wispbyte.app";

const PAGE_ASSETS = new Map([
  ["/", "/"],
  ["/server-management", "/server-management.html"],
  ["/echo", "/echo.html"],
  ["/archives", "/archives.html"],
  ["/games", "/games.html"],
  ["/raids", "/raids.html"],
  ["/community", "/community.html"],
]);

function isBackendRoute(pathname) {
  return pathname === "/health" ||
    pathname.startsWith("/auth/") ||
    pathname.startsWith("/api/");
}

export default {
  async fetch(request, env) {
    const incomingUrl = new URL(request.url);

    // Never send backend endpoints through the static asset handler.
    // Cloudflare's asset fallback can return index.html for unknown paths,
    // masking /auth and /api routes and breaking the OAuth/session flow.
    if (!isBackendRoute(incomingUrl.pathname) &&
        (request.method === "GET" || request.method === "HEAD") &&
        env.ASSETS) {
      const assetUrl = new URL(request.url);
      assetUrl.pathname = PAGE_ASSETS.get(incomingUrl.pathname) || incomingUrl.pathname;
      const assetRequest = new Request(assetUrl.toString(), request);
      const assetResponse = await env.ASSETS.fetch(assetRequest);
      if (assetResponse.status !== 404) return assetResponse;
    }

    const upstreamUrl = new URL(incomingUrl.pathname + incomingUrl.search, BACKEND_ORIGIN);
    const headers = new Headers(request.headers);
    headers.set("x-forwarded-proto", incomingUrl.protocol.slice(0, -1));
    headers.set("x-forwarded-host", incomingUrl.host);

    const upstreamRequest = new Request(upstreamUrl, {
      method: request.method,
      headers,
      body: request.body,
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
  },
};
