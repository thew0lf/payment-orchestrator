import { permissions } from "@/lib/server/principal";

import { Cases } from "./cases";

export default async function Page() {
  return <Cases permissions={await permissions()} />;
}
