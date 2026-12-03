import { generateKeyPairSync, sign as cryptoSign } from "node:crypto";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { config, finish, resetDiscovery, SignInError, start } from "@/lib/server/oidc";

const ISSUER = "https://idp.example";
const { privateKey, publicKey } = generateKeyPairSync("ec", { namedCurve: "P-256" });
const jwk = { ...publicKey.export({ format: "jwk" }), kid: "k1", alg: "ES256" };
const other = generateKeyPairSync("ec", { namedCurve: "P-256" }).privateKey;

const b64 = (o: object) => Buffer.from(JSON.stringify(o)).toString("base64url");
function idToken(claims: Record<string, unknown>, key = privateKey) {
  const input = `${b64({ alg: "ES256", kid: "k1", typ: "JWT" })}.${b64(claims)}`;
  return `${input}.${cryptoSign("sha256", Buffer.from(input), { key, dsaEncoding: "ieee-p1363" }).toString("base64url")}`;
}

let tokenRequests: URLSearchParams[] = [];
let issue: (nonce: string) => string;

beforeEach(() => {
  vi.stubEnv("OIDC_ISSUER", ISSUER);
  vi.stubEnv("OIDC_CLIENT_ID", "console");
  vi.stubEnv("OIDC_REDIRECT_URI", "https://console.example/api/session/oidc/callback");
  vi.stubEnv("SESSION_SECRET", "s".repeat(40));
  resetDiscovery();
  tokenRequests = [];
  vi.stubGlobal("fetch", async (url: string | URL, init?: RequestInit) => {
    const u = String(url);
    if (u.endsWith("/.well-known/openid-configuration"))
      return Response.json({ issuer: ISSUER, authorization_endpoint: `${ISSUER}/authorize`, token_endpoint: `${ISSUER}/token`, jwks_uri: `${ISSUER}/jwks` });
    if (u === `${ISSUER}/jwks`) return Response.json({ keys: [jwk] });
    if (u === `${ISSUER}/token`) {
      tokenRequests.push(new URLSearchParams(String(init?.body)));
      return Response.json({ id_token: issue(nonceOf(lastAuthorize)) });
    }
    throw new Error(`unexpected fetch ${u}`);
  });
});

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

let lastAuthorize = "";
const nonceOf = (url: string) => new URL(url).searchParams.get("nonce") ?? "";
const now = () => Math.floor(Date.now() / 1000);
const good = (nonce: string, extra: Record<string, unknown> = {}) =>
  idToken({ iss: ISSUER, aud: "console", sub: "usr_42", name: "Rae Lin", nonce, exp: now() + 300, payorch_role: "finance", payorch_tenant: "ten_acme", ...extra });

async function signIn(tamper: (p: URLSearchParams) => void = () => {}) {
  const c = config()!;
  const { url, pending } = await start(c);
  lastAuthorize = url;
  const back = new URLSearchParams({ code: "code_1", state: new URL(url).searchParams.get("state")! });
  tamper(back);
  return finish(c, back, pending);
}

describe("single sign-on", () => {
  it("uses PKCE S256 and turns verified claims into a session", async () => {
    issue = (n) => good(n);
    const s = await signIn();
    expect(s).toEqual({ sub: "usr_42", name: "Rae Lin", role: "finance", tenantId: "ten_acme" });
    const auth = new URL(lastAuthorize).searchParams;
    expect(auth.get("code_challenge_method")).toBe("S256");
    expect(auth.get("response_type")).toBe("code");
    const verifier = tokenRequests[0]!.get("code_verifier")!;
    const challenge = (await import("node:crypto")).createHash("sha256").update(verifier).digest("base64url");
    expect(auth.get("code_challenge")).toBe(challenge);
  });

  it("refuses a changed state, a foreign signature, the wrong audience or nonce, expiry, and missing claims", async () => {
    issue = (n) => good(n);
    await expect(signIn((p) => p.set("state", "forged"))).rejects.toThrow(SignInError);
    for (const bad of [
      (n: string) => idToken({ iss: ISSUER, aud: "console", sub: "x", nonce: n, exp: now() + 300, payorch_role: "ops", payorch_tenant: "t" }, other),
      (n: string) => good(n, { aud: "someone-else" }),
      () => good("another-nonce"),
      (n: string) => good(n, { exp: now() - 3600 }),
      (n: string) => good(n, { payorch_role: "admin" }),
      (n: string) => good(n, { payorch_tenant: undefined }),
      (n: string) => good(n, { iss: "https://evil.example" }),
      (n: string) => good(n, { payorch_tenant: ["t1", "t2"] }),
      (n: string) => good(n, { payorch_role: ["ops"] }),
      (n: string) => good(n, { sub: undefined }),
    ]) {
      issue = bad;
      await expect(signIn()).rejects.toThrow(SignInError);
    }
  });

  it("refuses a pending cookie that was tampered with or expired", async () => {
    issue = (n) => good(n);
    const c = config()!;
    const { url, pending } = await start(c, Date.now());
    lastAuthorize = url;
    const back = new URLSearchParams({ code: "c", state: new URL(url).searchParams.get("state")! });
    await expect(finish(c, back, pending.replace(/.$/, "x"))).rejects.toThrow(SignInError);
    await expect(finish(c, back, pending, Date.now() + 11 * 60_000)).rejects.toThrow(SignInError);
  });

  it("keeps the pending cookie and the session cookie apart", async () => {
    const { decode, encode, PERSONAS } = await import("@/lib/server/session");
    const c = config()!;
    const { url, pending } = await start(c);
    expect(decode(pending)).toBeNull();
    const back = new URLSearchParams({ code: "c", state: new URL(url).searchParams.get("state")! });
    await expect(finish(c, back, encode(PERSONAS.ops!))).rejects.toThrow(SignInError);
  });
});
