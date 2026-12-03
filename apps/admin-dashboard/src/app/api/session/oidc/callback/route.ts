import { NextResponse, type NextRequest } from "next/server";

import { record, sourceOf } from "@/lib/server/audit";
import { config, finish, PENDING, SignInError } from "@/lib/server/oidc";
import { COOKIE, encode } from "@/lib/server/session";

export const dynamic = "force-dynamic";

/** The provider's redirect back: completes the sign-in and sets the session cookie. */
export async function GET(req: NextRequest) {
  const c = config();
  if (!c) return NextResponse.json({ title: "Single sign-on is not configured" }, { status: 404 });
  const secure = process.env.NODE_ENV === "production" || req.nextUrl.protocol === "https:";
  try {
    const session = await finish(c, req.nextUrl.searchParams, req.cookies.get(PENDING)?.value);
    record({ actor: session.sub, tenantId: session.tenantId, role: session.role, action: "session.sign_in", status: 200, source: sourceOf(req.headers) });
    // A page that moves on to the console itself: a redirect chain that began at the provider counts
    // as cross-site, and the browser would not send the SameSite=strict session cookie on it.
    const res = new NextResponse('<!doctype html><meta http-equiv="refresh" content="0;url=/"><a href="/">Continue</a>', {
      status: 200,
      headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" },
    });
    res.cookies.set(COOKIE, encode(session), { httpOnly: true, sameSite: "strict", secure, path: "/", maxAge: 60 * 30 });
    res.cookies.delete({ name: PENDING, path: "/api/session/oidc" });
    return res;
  } catch (e) {
    if (!(e instanceof SignInError)) throw e;
    record({ actor: "anonymous", action: "session.sign_in", status: 403, source: sourceOf(req.headers) });
    console.warn(JSON.stringify({ event: "session.sign_in_refused", code: e.code, reason: e.message }));
    const res = NextResponse.redirect(new URL(`/login?error=${e.code}`, req.url), 303);
    res.cookies.delete({ name: PENDING, path: "/api/session/oidc" });
    return res;
  }
}
