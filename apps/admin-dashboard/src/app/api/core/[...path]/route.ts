import { cookies } from "next/headers";
import { NextResponse, type NextRequest } from "next/server";

import { record, route, sourceOf } from "@/lib/server/audit";
import { authorize, cleanQuery } from "@/lib/server/bff";
import { handle } from "@/lib/server/demo";
import { bearerFor, COOKIE, decode, demoMode } from "@/lib/server/session";

export const dynamic = "force-dynamic";

const PASS_HEADERS = ["etag", "idempotency-replayed", "retry-after", "content-type", "cache-control", "location"];

function problem(status: number, slug: string, title: string) {
  return NextResponse.json({ type: `urn:payorch:problem:${slug}`, title, status }, { status, headers: { "content-type": "application/problem+json", "cache-control": "no-store" } });
}

/** Every proxied call, refused ones included, leaves an audit record. */
async function proxy(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const { path } = await ctx.params;
  const session = decode((await cookies()).get(COOKIE)?.value);
  const res = await forward(req, path, session);
  const r = route(path);
  record({ actor: session?.sub ?? "anonymous", tenantId: session?.tenantId, role: session?.role, action: `${req.method} /${r.route}`, resource: r.resource, status: res.status, source: sourceOf(req.headers) });
  return res;
}

async function forward(req: NextRequest, path: string[], session: ReturnType<typeof decode>) {
  const joined = path.join("/");
  const verdict = authorize(session, req.method, joined);
  if (!verdict.ok) {
    return verdict.status === 401 ? problem(401, "unauthenticated", "Authentication required") : verdict.status === 403 ? problem(403, "forbidden", "Access denied") : problem(404, "not-found", "Not found");
  }
  const query = cleanQuery(req.nextUrl.searchParams);
  let body: Record<string, unknown> | null = null;
  if (req.method === "POST") {
    const text = await req.text();
    try {
      const parsed: unknown = text.trim() ? JSON.parse(text) : {};
      if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) throw new Error("not an object");
      body = parsed as Record<string, unknown>;
    } catch {
      // Never guess: an unreadable body must not become an empty one (an empty refund is a full refund).
      return problem(400, "invalid-request", "The request body is not a JSON object");
    }
  }

  if (demoMode()) {
    const res = handle(req.method, joined, query, body, session!.sub, req.headers);
    return NextResponse.json(res.body, { status: res.status, headers: { "cache-control": "private, no-store", ...res.headers } });
  }

  if (!process.env.CORE_BASE_URL) return problem(503, "not-configured", "No payments core is configured");
  const url = `${process.env.CORE_BASE_URL.replace(/\/$/, "")}/${joined}${query.size ? `?${query}` : ""}`;
  const headers: Record<string, string> = { "content-type": "application/json" };
  const bearer = bearerFor(session!);
  if (bearer) headers.authorization = `Bearer ${bearer}`;
  const ifMatch = req.headers.get("if-match");
  if (ifMatch && /^(W\/)?"[^"]{1,128}"$/.test(ifMatch)) headers["if-match"] = ifMatch;
  const brand = req.headers.get("x-brand-id");
  if (brand && /^[a-z]+_[A-Za-z0-9]{1,64}$/.test(brand)) headers["x-brand-id"] = brand;
  const trace = req.headers.get("traceparent");
  if (trace && /^00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$/.test(trace)) headers.traceparent = trace;
  let upstream: Response;
  try {
    upstream = await fetch(url, { method: req.method, headers, body: body ? JSON.stringify(body) : undefined, cache: "no-store", signal: AbortSignal.timeout(10_000) });
  } catch (e) {
    // The core may or may not have acted. The client keeps its requestId and retries; the
    // core's receipt makes the retry a replay.
    return e instanceof Error && e.name === "TimeoutError"
      ? problem(504, "upstream-timeout", "The payments core did not answer in time")
      : problem(502, "upstream-unavailable", "The payments core could not be reached");
  }
  const out = new Headers();
  for (const h of PASS_HEADERS) {
    const v = upstream.headers.get(h);
    if (v) out.set(h, v);
  }
  return new NextResponse(upstream.body, { status: upstream.status, headers: out });
}

export { proxy as GET, proxy as POST };
