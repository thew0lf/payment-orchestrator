import { createHash, createPublicKey, randomBytes, timingSafeEqual, verify, type JsonWebKey } from "node:crypto";

import { type Role, type Session, sign } from "./session";

/**
 * Single sign-on with an OpenID Connect provider: authorization code flow with PKCE (S256), a state
 * and a nonce held in a short signed cookie, and the ID token verified here (signature against the
 * provider's JWKS, issuer, audience, expiry and nonce). The operator's role and tenant come from
 * claims the provider is configured to issue; a token without a known role or a tenant is refused.
 * The session cookie then holds only the operator's identity, never a provider token.
 */

export const PENDING = "payorch_oidc";
const PENDING_TTL = 600;
const ROLES: ReadonlySet<string> = new Set(["ops", "finance", "risk", "viewer"]);

export type OidcConfig = {
  issuer: string;
  clientId: string;
  clientSecret?: string;
  redirectUri: string;
  scopes: string;
  roleClaim: string;
  tenantClaim: string;
};

export function config(env = process.env): OidcConfig | null {
  if (!env.OIDC_ISSUER) return null;
  if (!env.OIDC_CLIENT_ID || !env.OIDC_REDIRECT_URI) throw new Error("OIDC_CLIENT_ID and OIDC_REDIRECT_URI are required with OIDC_ISSUER");
  return {
    issuer: env.OIDC_ISSUER.replace(/\/$/, ""),
    clientId: env.OIDC_CLIENT_ID,
    clientSecret: env.OIDC_CLIENT_SECRET || undefined,
    redirectUri: env.OIDC_REDIRECT_URI,
    scopes: env.OIDC_SCOPES ?? "openid profile email",
    roleClaim: env.OIDC_ROLE_CLAIM ?? "payorch_role",
    tenantClaim: env.OIDC_TENANT_CLAIM ?? "payorch_tenant",
  };
}

type Discovery = { issuer: string; authorization_endpoint: string; token_endpoint: string; jwks_uri: string };

let cached: { issuer: string; at: number; doc: Discovery } | null = null;

async function discover(c: OidcConfig, now: number): Promise<Discovery> {
  if (cached && cached.issuer === c.issuer && now - cached.at < 3_600_000) return cached.doc;
  const res = await fetch(`${c.issuer}/.well-known/openid-configuration`);
  if (!res.ok) throw new Error(`discovery failed: ${res.status}`);
  const doc = (await res.json()) as Discovery;
  if (doc.issuer.replace(/\/$/, "") !== c.issuer) throw new Error("discovery issuer does not match OIDC_ISSUER");
  cached = { issuer: c.issuer, at: now, doc };
  return doc;
}

export function resetDiscovery() {
  cached = null;
}

const b64url = (b: Buffer) => b.toString("base64url");

type Pending = { state: string; nonce: string; verifier: string; exp: number };

// A MAC of its own, so a pending cookie can never pass as a session cookie or the reverse.
const macOf = (body: string) => sign(`oidc-pending.${body}`);

function seal(p: Pending): string {
  const body = b64url(Buffer.from(JSON.stringify(p)));
  return `${body}.${macOf(body)}`;
}

function open(cookie: string | undefined, now: number): Pending | null {
  const [body, mac] = (cookie ?? "").split(".");
  if (!body || !mac) return null;
  const a = Buffer.from(macOf(body));
  const b = Buffer.from(mac);
  if (a.length !== b.length || !timingSafeEqual(a, b)) return null;
  const p = JSON.parse(Buffer.from(body, "base64url").toString()) as Pending;
  if (typeof p.state !== "string" || typeof p.nonce !== "string" || typeof p.verifier !== "string") return null;
  return p.exp * 1000 > now ? p : null;
}

/** Where to send the browser, and the pending cookie to set before it goes. */
export async function start(c: OidcConfig, now = Date.now()): Promise<{ url: string; pending: string }> {
  const d = await discover(c, now);
  const p: Pending = { state: b64url(randomBytes(16)), nonce: b64url(randomBytes(16)), verifier: b64url(randomBytes(32)), exp: Math.floor(now / 1000) + PENDING_TTL };
  const url = new URL(d.authorization_endpoint);
  url.search = new URLSearchParams({
    response_type: "code",
    client_id: c.clientId,
    redirect_uri: c.redirectUri,
    scope: c.scopes,
    state: p.state,
    nonce: p.nonce,
    code_challenge: b64url(createHash("sha256").update(p.verifier).digest()),
    code_challenge_method: "S256",
  }).toString();
  return { url: url.toString(), pending: seal(p) };
}

/** Why a sign-in failed, as a fixed code the login page maps to a fixed message. */
export type FailureCode = "expired" | "provider" | "state" | "token" | "claims";

export class SignInError extends Error {
  constructor(
    message: string,
    readonly code: FailureCode,
  ) {
    super(message);
  }
}

type Jwk = JsonWebKey & { kid?: string; alg?: string };
const ALGS: Record<string, { hash: string; dsaEncoding?: "ieee-p1363" }> = {
  RS256: { hash: "sha256" },
  ES256: { hash: "sha256", dsaEncoding: "ieee-p1363" },
};

async function verifyIdToken(c: OidcConfig, d: Discovery, token: string, nonce: string, now: number): Promise<Record<string, unknown>> {
  const [h, p, s] = token.split(".");
  if (!h || !p || !s) throw new SignInError("malformed ID token", "token");
  const header = JSON.parse(Buffer.from(h, "base64url").toString()) as { alg: string; kid?: string };
  const alg = ALGS[header.alg];
  if (!alg) throw new SignInError(`ID token algorithm ${header.alg} is not accepted`, "token");
  const jwks = (await (await fetch(d.jwks_uri)).json()) as { keys: Jwk[] };
  const jwk = jwks.keys.find((k) => k.kid === header.kid) ?? (jwks.keys.length === 1 ? jwks.keys[0] : undefined);
  if (!jwk) throw new SignInError("no signing key for the ID token", "token");
  const key = createPublicKey({ key: jwk, format: "jwk" });
  if (!verify(alg.hash, Buffer.from(`${h}.${p}`), { key, dsaEncoding: alg.dsaEncoding }, Buffer.from(s, "base64url"))) throw new SignInError("ID token signature is invalid", "token");
  const claims = JSON.parse(Buffer.from(p, "base64url").toString()) as Record<string, unknown>;
  const aud = Array.isArray(claims.aud) ? claims.aud : [claims.aud];
  const sec = Math.floor(now / 1000);
  if (String(claims.iss).replace(/\/$/, "") !== c.issuer) throw new SignInError("ID token issuer does not match", "token");
  if (!aud.includes(c.clientId)) throw new SignInError("ID token audience does not match", "token");
  if (typeof claims.exp !== "number" || claims.exp + 60 < sec) throw new SignInError("ID token has expired", "token");
  if (claims.nonce !== nonce) throw new SignInError("ID token nonce does not match", "token");
  return claims;
}

/** Completes the sign-in: checks state, redeems the code with the PKCE verifier, verifies the ID token. */
export async function finish(c: OidcConfig, params: URLSearchParams, pendingCookie: string | undefined, now = Date.now()): Promise<Omit<Session, "exp">> {
  const pending = open(pendingCookie, now);
  if (!pending) throw new SignInError("the sign-in expired; start again", "expired");
  if (params.get("error")) throw new SignInError(`the identity provider refused: ${params.get("error")}`, "provider");
  const state = params.get("state") ?? "";
  if (state.length !== pending.state.length || !timingSafeEqual(Buffer.from(state), Buffer.from(pending.state))) throw new SignInError("state does not match", "state");
  const code = params.get("code");
  if (!code) throw new SignInError("no authorization code", "provider");
  const d = await discover(c, now);
  const body = new URLSearchParams({ grant_type: "authorization_code", code, redirect_uri: c.redirectUri, client_id: c.clientId, code_verifier: pending.verifier });
  if (c.clientSecret) body.set("client_secret", c.clientSecret);
  const res = await fetch(d.token_endpoint, { method: "POST", headers: { "content-type": "application/x-www-form-urlencoded", accept: "application/json" }, body });
  if (!res.ok) throw new SignInError(`token exchange failed: ${res.status}`, "token");
  const tokens = (await res.json()) as { id_token?: string };
  if (!tokens.id_token) throw new SignInError("no ID token", "token");
  const claims = await verifyIdToken(c, d, tokens.id_token, pending.nonce, now);
  const text = (v: unknown) => (typeof v === "string" && v.length > 0 ? v : undefined);
  const sub = text(claims.sub);
  const role = text(claims[c.roleClaim]);
  const tenantId = text(claims[c.tenantClaim]);
  if (!sub) throw new SignInError("no subject in the ID token", "claims");
  if (!role || !ROLES.has(role)) throw new SignInError(`no console role in claim ${c.roleClaim}`, "claims");
  if (!tenantId) throw new SignInError(`no tenant in claim ${c.tenantClaim}`, "claims");
  return { sub, name: text(claims.name) ?? text(claims.email) ?? sub, role: role as Role, tenantId };
}
