import { cookies } from "next/headers";
import { NextResponse, type NextRequest } from "next/server";

import { authorize, cleanQuery } from "@/lib/server/bff";
import { handle } from "@/lib/server/demo";
import { COOKIE, decode, demoMode } from "@/lib/server/session";

export const dynamic = "force-dynamic";

const PASS_HEADERS = ["etag", "idempotency-replayed", "retry-after", "content-type", "cache-control", "location"];

function problem(status: number, slug: string, title: string) {
  return NextResponse.json({ type: `urn:payorch:problem:${slug}`, title, status }, { status, headers: { "content-type": "application/problem+json", "cache-control": "no-store" } });
}

async function proxy(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const { path } = await ctx.params;
  const joined = path.join("/");
  const session = decode((await cookies()).get(COOKIE)?.value);
  const verdict = authorize(session, req.method, joined);
  if (!verdict.ok) {
    return verdict.status === 401 ? problem(401, "unauthenticated", "Authentication required") : verdict.status === 403 ? problem(403, "forbidden", "Access denied") : problem(404, "not-found", "Not found");
  }
  const query = cleanQuery(req.nextUrl.searchParams);
  const body = req.method === "POST" ? ((await req.json().catch(() => ({}))) as Record<string, unknown>) : null;

  if (demoMode()) {
    const res = handle(req.method, joined, query, body, session!.sub, req.headers);
    return NextResponse.json(res.body, { status: res.status, headers: { "cache-control": "private, no-store", ...res.headers } });
  }

  const url = `${process.env.CORE_BASE_URL!.replace(/\/$/, "")}/${joined}${query.size ? `?${query}` : ""}`;
  const upstream = await fetch(url, {
    method: req.method,
    headers: {
      authorization: `Bearer ${session!.accessToken ?? ""}`,
      "content-type": "application/json",
      ...(req.headers.get("if-match") ? { "if-match": req.headers.get("if-match")! } : {}),
      ...(req.headers.get("x-brand-id") ? { "x-brand-id": req.headers.get("x-brand-id")! } : {}),
      traceparent: req.headers.get("traceparent") ?? "",
    },
    body: body ? JSON.stringify(body) : undefined,
    cache: "no-store",
    signal: AbortSignal.timeout(10_000),
  });
  const headers = new Headers();
  for (const h of PASS_HEADERS) {
    const v = upstream.headers.get(h);
    if (v) headers.set(h, v);
  }
  return new NextResponse(upstream.body, { status: upstream.status, headers });
}

export { proxy as GET, proxy as POST };
