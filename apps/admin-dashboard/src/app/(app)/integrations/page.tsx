import { permissions } from "@/lib/server/principal";

import { Integrations } from "./integrations";

export default async function Page() {
  return <Integrations permissions={await permissions()} />;
}
