import { createHmac, timingSafeEqual } from "node:crypto";

/**
 * Session handling for the BFF. The browser holds only an httpOnly, SameSite=strict cookie; the
 * access token for the core lives server side. In production the session comes from OIDC
 * (authorization code with PKCE) and carries the IdP's access token. For local demo runs a signed
 * persona cookie stands in, and the demo login page is disabled when OIDC is configured.
 */

export type Role = "ops" | "finance" | "risk" | "viewer";

export type Session = {
  sub: string;
  name: string;
  role: Role;
  tenantId: string;
  exp: number;
  /** Bearer token for the core; absent in demo mode. */
  accessToken?: string;
};

export const COOKIE = "payorch_session";
const TTL_SECONDS = 60 * 30;

export const PERSONAS: Record<string, Omit<Session, "exp">> = {
  ops: { sub: "usr_ops", name: "Dana Ortiz", role: "ops", tenantId: "ten_demo" },
  finance: { sub: "usr_fin", name: "Sam Patel", role: "finance", tenantId: "ten_demo" },
  risk: { sub: "usr_risk", name: "Lee Okafor", role: "risk", tenantId: "ten_demo" },
  viewer: { sub: "usr_view", name: "Ari Novak", role: "viewer", tenantId: "ten_demo" },
};

/** What each role may do. Mirrors permission codes in the API; the core enforces them again. */
export const PERMISSIONS: Record<Role, ReadonlySet<string>> = {
  ops: new Set(["payments:read", "payments:write", "payments:refund", "merchant_accounts:read", "routing:read", "payouts:read", "webhooks:read", "webhooks:manage", "events:read"]),
  finance: new Set(["payments:read", "payouts:read", "payouts:write", "merchant_accounts:read", "events:read"]),
  risk: new Set(["payments:read", "routing:read", "merchant_accounts:read", "events:read"]),
  viewer: new Set(["payments:read", "merchant_accounts:read"]),
};

function secret(): Buffer {
  const s = process.env.SESSION_SECRET;
  if (!s || s.length < 32) {
    if (process.env.NODE_ENV === "production") throw new Error("SESSION_SECRET must be at least 32 characters");
    return Buffer.from("dev-only-session-secret-not-for-production-use");
  }
  return Buffer.from(s);
}

function sign(payload: string): string {
  return createHmac("sha256", secret()).update(payload).digest("base64url");
}

export function encode(session: Omit<Session, "exp">, now = Date.now()): string {
  const body = Buffer.from(JSON.stringify({ ...session, exp: Math.floor(now / 1000) + TTL_SECONDS })).toString("base64url");
  return `${body}.${sign(body)}`;
}

export function decode(cookie: string | undefined, now = Date.now()): Session | null {
  if (!cookie) return null;
  const [body, mac] = cookie.split(".");
  if (!body || !mac) return null;
  const expected = Buffer.from(sign(body));
  const got = Buffer.from(mac);
  if (expected.length !== got.length || !timingSafeEqual(expected, got)) return null;
  try {
    const s = JSON.parse(Buffer.from(body, "base64url").toString()) as Session;
    return s.exp * 1000 > now ? s : null;
  } catch {
    return null;
  }
}

export function can(session: Session | null, permission: string): boolean {
  return !!session && PERMISSIONS[session.role].has(permission);
}

export const demoMode = () => !process.env.CORE_BASE_URL;
export const oidcConfigured = () => !!process.env.OIDC_ISSUER;
