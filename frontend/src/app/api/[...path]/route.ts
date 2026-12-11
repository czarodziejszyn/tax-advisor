/**
 * Same-origin proxy: the browser calls /api/*, the Next.js server forwards it to the backend.
 *
 * The backend URL is read at runtime (API_INTERNAL_URL), so one image works in every environment and the API
 * can stay on an internal network (no public ingress, no CORS). Responses are streamed through unchanged,
 * which keeps Server-Sent Events from /api/chat flowing token by token.
 */
const API_INTERNAL_URL = (process.env.API_INTERNAL_URL ?? "http://localhost:8000").replace(/\/$/, "");
const PASS_HEADERS = ["content-type", "cache-control"];

async function proxy(request: Request, ctx: RouteContext<"/api/[...path]">): Promise<Response> {
  const { path } = await ctx.params;
  const search = new URL(request.url).search;
  const target = `${API_INTERNAL_URL}/api/${path.map(encodeURIComponent).join("/")}${search}`;
  const hasBody = request.method !== "GET" && request.method !== "HEAD";
  let upstream: Response;
  try {
    upstream = await fetch(target, {
      method: request.method,
      headers: { "content-type": request.headers.get("content-type") ?? "application/json" },
      body: hasBody ? await request.text() : undefined,
      signal: request.signal, // client disconnect aborts the upstream request (stops generation)
      cache: "no-store",
    });
  } catch {
    return Response.json({ detail: "Serwer API jest niedostępny." }, { status: 502 });
  }
  const headers = new Headers({ "x-accel-buffering": "no" });
  for (const h of PASS_HEADERS) {
    const v = upstream.headers.get(h);
    if (v) headers.set(h, v);
  }
  return new Response(upstream.body, { status: upstream.status, headers });
}

export { proxy as GET, proxy as POST };
