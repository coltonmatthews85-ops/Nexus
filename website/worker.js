const BACKEND_ORIGIN = "https://nexusbothub.wispbyte.app";

export default {
  async fetch(request, env) {
    const incomingUrl = new URL(request.url);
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
