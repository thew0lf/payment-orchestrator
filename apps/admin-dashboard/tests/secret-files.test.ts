import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, it } from "vitest";

import { loadSecretFiles } from "@/lib/server/secret-files";

it("fills unset variables from mounted files, and the environment wins", () => {
  const root = mkdtempSync(join(tmpdir(), "secrets-"));
  mkdirSync(join(root, "admin-dashboard-config", "..2026_11_15"), { recursive: true });
  writeFileSync(join(root, "admin-dashboard-config", "SESSION_SECRET"), "x".repeat(40) + "\n");
  writeFileSync(join(root, "admin-dashboard-config", "CORE_BASE_URL"), "http://from-file");
  writeFileSync(join(root, "admin-dashboard-config", "lower"), "ignored");
  const env: Record<string, string | undefined> = { CORE_BASE_URL: "http://from-env" };
  expect(loadSecretFiles(root, env)).toBe(1);
  expect(env.SESSION_SECRET).toBe("x".repeat(40));
  expect(env.CORE_BASE_URL).toBe("http://from-env");
  expect(loadSecretFiles(join(root, "missing"), env)).toBe(0);
});
