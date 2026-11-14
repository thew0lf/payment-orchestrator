import { cookies } from "next/headers";
import { NextResponse, type NextRequest } from "next/server";

import { record, sourceOf } from "@/lib/server/audit";
import { bearerFor, COOKIE, decode, PERMISSIONS } from "@/lib/server/session";

export const dynamic = "force-dynamic";

function problem(status: number, slug: string, title: string) {
  return NextResponse.json({ type: `urn:payorch:problem:${slug}`, title, status }, { status, headers: { "content-type": "application/problem+json", "cache-control": "no-store" } });
}

/**
 * Asks the assistant service on behalf of the signed-in operator. The assistant receives the
 * operator's own short-lived token and permission codes, so it reads no more than the operator can.
 */
export async function POST(req: NextRequest) {
  const session = decode((await cookies()).get(COOKIE)?.value);
  const res = await ask(req, session);
  record({ actor: session?.sub ?? "anonymous", tenantId: session?.tenantId, role: session?.role, action: "POST /assistant:ask", status: res.status, source: sourceOf(req.headers) });
  return res;
}

async function ask(req: NextRequest, session: ReturnType<typeof decode>) {
  if (!session) return problem(401, "unauthenticated", "Authentication required");
  const base = process.env.ASSISTANT_URL;
  const bearer = bearerFor(session);
  if (!base || !bearer) return problem(503, "assistant-not-configured", "The assistant is not configured");
  let body: { mode?: unknown; question?: unknown };
  try {
    body = (await req.json()) as typeof body;
  } catch {
    return problem(400, "invalid-request", "The request body is not a JSON object");
  }
  if ((body.mode !== "fraud-case" && body.mode !== "operations") || typeof body.question !== "string" || !body.question.trim() || body.question.length > 4000) {
    return problem(400, "invalid-request", "mode and question are required");
  }
  try {
    const upstream = await fetch(`${base.replace(/\/$/, "")}/v1/assistant:ask`, {
      method: "POST",
      headers: {
        "content-type": "application/json",
        authorization: `Bearer ${bearer}`,
        "x-tenant-id": session.tenantId,
        "x-principal-id": session.sub,
        "x-permissions": [...PERMISSIONS[session.role]].join(" "),
      },
      body: JSON.stringify({ mode: body.mode, question: body.question }),
      cache: "no-store",
      signal: AbortSignal.timeout(60_000),
    });
    return new NextResponse(upstream.body, { status: upstream.status, headers: { "content-type": upstream.headers.get("content-type") ?? "application/json", "cache-control": "no-store" } });
  } catch (e) {
    return e instanceof Error && e.name === "TimeoutError" ? problem(504, "upstream-timeout", "The assistant did not answer in time") : problem(502, "upstream-unavailable", "The assistant could not be reached");
  }
}
