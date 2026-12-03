import { cookies } from "next/headers";

import { COOKIE, decode, PERMISSIONS } from "./session";

/** Permissions of the signed-in user, for hiding actions. The core still enforces every call. */
export async function permissions(): Promise<string[]> {
  const s = decode((await cookies()).get(COOKIE)?.value);
  return s ? [...PERMISSIONS[s.role]] : [];
}
