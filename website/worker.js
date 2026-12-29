// NEXUS edge worker.
// Production deployment trigger: publish the reconciled NEXUS website build.
// Pages are served straight from the static files in this folder (no automatic redirects).
// Only the dashboard API, Discord sign-in and health check go to the bot backend.
const BACKEND_ORIGIN = "https://nexusbothub.wispbyte.app";

const PAGES = {
  "/": "/index.html",
  "/server-management": "/server-management.html",
  "/echo": "/echo.html",
  "/archives": "/archives.html",
  "/games": "/games.html",
  "/raid-setup": "/raids.html",
  "/raid-report": "/raid-report.html",
  "/raid-finder": "/raid-finder.html",
  "/build-simulator": "/build-simulator.html",
  "/raid-competitions": "/raid-competitions.html",
  "/arena": "/arena.html",
  "/hub": "/hub.html",
  "/guide": "/guide.html",
  "/vault": "/vault.html",
  "/forge": "/forge.html",
  "/movesets": "/movesets.html",
  "/builders": "/builders.html",
  "/dev": "/dev.html",
  "/owner": "/owner.html",
  "/community": "/community.html",
  "/roadmap": "/roadmap.html",
};

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname.length > 1 ? url.pathname.replace(/\/+$/, "") : url.pathname;

    // The old Raid Workshop now lives in the Forge. Admin setup links keep working.
    if (path === "/raids" || path === "/raids.html") {
      const admin = ["setup", "manage", "rewards"].includes(url.searchParams.get("workspace") || url.searchParams.get("builder"));
      return Response.redirect(new URL((admin ? "/raid-setup" : "/forge") + url.search, url.origin), 302);
    }

    // 1) Pretty page URLs -> the matching .html file, returned directly (status 200).
    if ((request.method === "GET" || request.method === "HEAD") && PAGES[path]) {
      return env.ASSETS.fetch(new Request(new URL(PAGES[path], url.origin), request));
    }

    // 2) Backend routes: API, auth, health.
    if (url.pathname.startsWith("/api/") || url.pathname.startsWith("/auth/") || url.pathname === "/health") {
      const upstreamUrl = new URL(url.pathname + url.search, BACKEND_ORIGIN);
      const headers = new Headers(request.headers);
      headers.set("x-forwarded-proto", url.protocol.slice(0, -1));
      headers.set("x-forwarded-host", url.host);
      try {
        return await fetch(new Request(upstreamUrl, { method: request.method, headers, body: request.body, redirect: "manual" }), { redirect: "manual" });
      } catch (error) {
        return new Response("NEXUS backend is temporarily unreachable.", { status: 502, headers: { "content-type": "text/plain; charset=utf-8" } });
      }
    }

    // 3) Everything else (css, js, svg...) is a plain static file.
    return env.ASSETS.fetch(request);
  },
};
