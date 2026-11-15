import { mkdirSync, mkdtempSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, it } from "vitest";

import { loadSecretFiles } from "@/lib/server/secret-files";

it("fills unset variables from mounted files, and the environment wins", () => {
  const root = mkdtempSync(join(tmpdir(), "secrets-"));
  // The layout Kubernetes writes: KEY -> ..data/KEY, ..data -> ..<timestamp>.
  const secret = join(root, "admin-dashboard-config");
  mkdirSync(join(secret, "..2026_11_15"), { recursive: true });
  symlinkSync("..2026_11_15", join(secret, "..data"));
  const put = (name: string, body: string) => {
    writeFileSync(join(secret, "..2026_11_15", name), body);
    symlinkSync(join("..data", name), join(secret, name));
  };
  put("SESSION_SECRET", "x".repeat(40) + "\n");
  put("CORE_BASE_URL", "http://from-file");
  put("lower", "ignored");
  mkdirSync(join(root, ".hidden"));
  writeFileSync(join(root, ".hidden", "HIDDEN_KEY"), "x");
  const env: Record<string, string | undefined> = { CORE_BASE_URL: "http://from-env" };
  expect(loadSecretFiles(root, env)).toBe(1);
  expect(env.HIDDEN_KEY).toBeUndefined();
  expect(env.SESSION_SECRET).toBe("x".repeat(40));
  expect(env.CORE_BASE_URL).toBe("http://from-env");
  expect(loadSecretFiles(join(root, "missing"), env)).toBe(0);
});
