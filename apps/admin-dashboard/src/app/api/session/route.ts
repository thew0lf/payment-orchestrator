import { cookies } from "next/headers";
import { NextResponse, type NextRequest } from "next/server";

import { COOKIE, encode, PERSONAS, personaLoginAllowed } from "@/lib/server/session";

export const dynamic = "force-dynamic";

/** Demo sign-in with a persona. Refused in production unless DEMO=true, and whenever OIDC is configured. */
export async function POST(req: NextRequest) {
  if (!personaLoginAllowed()) return NextResponse.json({ title: "Demo sign-in is disabled" }, { status: 404 });
  const form = await req.formData();
  const persona = PERSONAS[String(form.get("persona") ?? "")];
  if (!persona) return NextResponse.json({ title: "Unknown persona" }, { status: 400 });
  (await cookies()).set(COOKIE, encode(persona), { httpOnly: true, sameSite: "strict", secure: process.env.NODE_ENV === "production" || req.nextUrl.protocol === "https:", path: "/", maxAge: 60 * 30 });
  return NextResponse.redirect(new URL("/", req.url), 303);
}

export async function DELETE() {
  (await cookies()).delete(COOKIE);
  return new NextResponse(null, { status: 204 });
}
