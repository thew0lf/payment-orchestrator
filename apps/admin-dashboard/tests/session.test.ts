import { afterEach, describe, expect, it, vi } from "vitest";

import { decode, demoMode, encode, PERSONAS, personaLoginAllowed } from "@/lib/server/session";

afterEach(() => vi.unstubAllEnvs());

describe("production gate", () => {
  it("refuses personas and the demo backend in production unless DEMO=true", () => {
    vi.stubEnv("NODE_ENV", "production");
    vi.stubEnv("SESSION_SECRET", "x".repeat(40));
    vi.stubEnv("CORE_BASE_URL", "");
    vi.stubEnv("DEMO", "");
    expect(personaLoginAllowed()).toBe(false);
    expect(demoMode()).toBe(false);
    vi.stubEnv("DEMO", "true");
    expect(personaLoginAllowed()).toBe(true);
    expect(demoMode()).toBe(true);
  });

  it("never runs the demo backend when a core is configured", () => {
    vi.stubEnv("NODE_ENV", "development");
    vi.stubEnv("CORE_BASE_URL", "http://core:8080/v1");
    expect(demoMode()).toBe(false);
  });

  it("refuses personas once single sign-on is configured", () => {
    vi.stubEnv("NODE_ENV", "development");
    vi.stubEnv("OIDC_ISSUER", "https://idp.example");
    expect(personaLoginAllowed()).toBe(false);
  });
});

describe("session cookie", () => {
  it("carries no token, expires, and rejects tampering", () => {
    const now = Date.now();
    const c = encode(PERSONAS.ops!, now);
    expect(JSON.parse(Buffer.from(c.split(".")[0]!, "base64url").toString())).not.toHaveProperty("accessToken");
    expect(decode(c, now)?.role).toBe("ops");
    expect(decode(c, now + 31 * 60_000)).toBeNull();
    const [body, mac] = c.split(".");
    const forged = Buffer.from(JSON.stringify({ ...JSON.parse(Buffer.from(body!, "base64url").toString()), role: "ops", sub: "x" })).toString("base64url");
    expect(decode(`${forged}.${mac}`, now)).toBeNull();
  });
});

describe("operator tokens for the core", () => {
  it("are absent without a signing key and signed ES256 with one", async () => {
    const { generateKeyPairSync, verify } = await import("node:crypto");
    const { bearerFor } = await import("@/lib/server/session");
    const session = { sub: "usr_ops", name: "Dana", role: "ops" as const, tenantId: "ten_demo", exp: 0 };
    delete process.env.CONSOLE_TOKEN_KEY;
    expect(bearerFor(session)).toBeUndefined();
    const { privateKey, publicKey } = generateKeyPairSync("ec", { namedCurve: "P-256" });
    process.env.CONSOLE_TOKEN_KEY = Buffer.from(privateKey.export({ type: "pkcs8", format: "pem" })).toString("base64");
    const token = bearerFor(session, 1_800_000_000_000)!;
    const [h, p, s] = token.split(".");
    expect(JSON.parse(Buffer.from(h!, "base64url").toString())).toEqual({ alg: "ES256", typ: "JWT" });
    const claims = JSON.parse(Buffer.from(p!, "base64url").toString());
    expect(claims).toMatchObject({ iss: "payorch-console", aud: "payorch-core", sub: "usr_ops", tenant_id: "ten_demo", role: "ops", iat: 1_800_000_000, exp: 1_800_000_120 });
    expect(verify("sha256", Buffer.from(`${h}.${p}`), { key: publicKey, dsaEncoding: "ieee-p1363" }, Buffer.from(s!, "base64url"))).toBe(true);
    delete process.env.CONSOLE_TOKEN_KEY;
  });
});
