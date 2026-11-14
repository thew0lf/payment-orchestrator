import { permissions } from "@/lib/server/principal";

import { PaymentDetail } from "./payment-detail";

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  // The panel appears only when an assistant is deployed beside a live core.
  const assistant = !!process.env.ASSISTANT_URL && !!process.env.CORE_BASE_URL;
  return <PaymentDetail id={id} permissions={await permissions()} assistant={assistant} />;
}
