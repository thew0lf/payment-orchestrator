import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";

const NAME = /^[A-Z][A-Z0-9_]*$/;

/**
 * Secrets mounted as files: every file named like an environment variable in a directory under
 * SECRETS_DIR (default /run/secrets; the Helm chart mounts each Secret at /run/secrets/<secret>/<KEY>)
 * sets that variable, with one trailing newline removed. A variable already set is kept.
 */
export function loadSecretFiles(dir = process.env.SECRETS_DIR || "/run/secrets", env: Record<string, string | undefined> = process.env): number {
  if (!existsSync(dir)) return 0;
  let n = 0;
  for (const secret of readdirSync(dir).sort()) {
    const path = join(dir, secret);
    if (secret.startsWith(".") || !statSync(path).isDirectory()) continue;
    for (const key of readdirSync(path).sort()) {
      if (!NAME.test(key) || env[key] !== undefined || !statSync(join(path, key)).isFile()) continue;
      env[key] = readFileSync(join(path, key), "utf8").replace(/\n$/, "");
      n++;
    }
  }
  return n;
}
