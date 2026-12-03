import { permissions } from "@/lib/server/principal";

import { PaymentDetail } from "./payment-detail";

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <PaymentDetail id={id} permissions={await permissions()} />;
}
