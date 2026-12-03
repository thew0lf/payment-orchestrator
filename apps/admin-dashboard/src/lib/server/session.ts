import { createHmac, randomUUID, sign as cryptoSign, timingSafeEqual } from "node:crypto";

/**
 * Session handling for the BFF. The browser holds only an httpOnly, SameSite=strict cookie; the
 * core's bearer token is minted per call server side. With OIDC_ISSUER set, the session comes from
 * the identity provider (authorization code with PKCE, oidc.ts) and carries no provider token. For
 * local demo runs a signed persona cookie stands in, refused whenever OIDC is configured.
 */

export type Role = "ops" | "finance" | "risk" | "viewer";

export type Session = {
  sub: string;
  name: string;
  role: Role;
  tenantId: string;
  exp: number;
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
  ops: new Set(["payments:read", "payments:write", "payments:refund", "merchant_accounts:read", "merchant_accounts:write", "routing:read", "payouts:read", "webhooks:read", "webhooks:manage", "rules:read", "alert_groups:read", "events:read", "cases:read"]),
  finance: new Set(["payments:read", "payees:read", "payees:write", "payouts:read", "payouts:write", "merchant_accounts:read", "events:read"]),
  risk: new Set(["payments:read", "routing:read", "merchant_accounts:read", "rules:read", "rules:write", "rules:promote", "alert_groups:read", "events:read", "cases:read", "cases:write"]),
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

export function sign(payload: string): string {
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
    if (typeof s.sub !== "string" || typeof s.tenantId !== "string" || !Object.hasOwn(PERMISSIONS, s.role)) return null;
    return s.exp * 1000 > now ? s : null;
  } catch {
    return null;
  }
}

export function can(session: Session | null, permission: string): boolean {
  return !!session && PERMISSIONS[session.role].has(permission);
}

/** Demo personas and the demo backend run in development, and in production only when DEMO=true. */
export const demoAllowed = () => process.env.NODE_ENV !== "production" || process.env.DEMO === "true";
/** The built-in demo backend serves the API when no core is configured and demos are allowed. */
export const demoMode = () => !process.env.CORE_BASE_URL && demoAllowed();
/** Single sign-on (oidc.ts). When an issuer is set, persona sign-in is refused. */
export const oidcConfigured = () => !!process.env.OIDC_ISSUER;
export const personaLoginAllowed = () => demoAllowed() && !oidcConfigured();

/**
 * The core's bearer token for a session: a two-minute ES256 JWT signed by this BFF, naming the
 * operator, tenant and role. The core verifies it against the BFF's public key and decides the
 * permissions from its own role table. Minted per call and never stored in the cookie (ADR 4).
 */
export function bearerFor(session: Session, now = Date.now()): string | undefined {
  const key = process.env.CONSOLE_TOKEN_KEY;
  if (!key) return undefined;
  const iat = Math.floor(now / 1000);
  const b64 = (o: object) => Buffer.from(JSON.stringify(o)).toString("base64url");
  const input = `${b64({ alg: "ES256", typ: "JWT" })}.${b64({
    iss: process.env.CONSOLE_TOKEN_ISSUER ?? "payorch-console",
    aud: "payorch-core",
    sub: session.sub,
    tenant_id: session.tenantId,
    role: session.role,
    iat,
    exp: iat + 120,
    jti: randomUUID(),
  })}`;
  const sig = cryptoSign("sha256", Buffer.from(input), { key: Buffer.from(key, "base64").toString(), dsaEncoding: "ieee-p1363" });
  return `${input}.${sig.toString("base64url")}`;
}
