import { NextResponse, type NextRequest } from "next/server";

import { config, PENDING, start } from "@/lib/server/oidc";

export const dynamic = "force-dynamic";

/** Starts single sign-on: sets the pending state cookie and sends the browser to the provider. */
export async function GET(req: NextRequest) {
  const c = config();
  if (!c) return NextResponse.json({ title: "Single sign-on is not configured" }, { status: 404 });
  const { url, pending } = await start(c);
  const res = NextResponse.redirect(url, 302);
  // Lax so the cookie comes back on the provider's top-level redirect to the callback.
  res.cookies.set(PENDING, pending, { httpOnly: true, sameSite: "lax", secure: process.env.NODE_ENV === "production" || req.nextUrl.protocol === "https:", path: "/api/session/oidc", maxAge: 600 });
  return res;
}
