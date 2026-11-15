import { cookies } from "next/headers";

import { permissions } from "@/lib/server/principal";
import { COOKIE, decode } from "@/lib/server/session";

import { Rules } from "./rules";

export default async function Page() {
  const sub = decode((await cookies()).get(COOKIE)?.value)?.sub ?? "";
  return <Rules permissions={await permissions()} sub={sub} />;
}
