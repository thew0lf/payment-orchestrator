import { permissions } from "@/lib/server/principal";

import { Rules } from "./rules";

export default async function Page() {
  return <Rules permissions={await permissions()} />;
}
