import { cookies } from "next/headers";
import { redirect } from "next/navigation";

import { Nav } from "@/components/nav";
import { Providers } from "@/components/providers";
import { COOKIE, decode, demoMode, PERMISSIONS } from "@/lib/server/session";

export const dynamic = "force-dynamic";

export default async function AppLayout({ children }: { children: React.ReactNode }) {
  const session = decode((await cookies()).get(COOKIE)?.value);
  if (!session) redirect("/login");
  return (
    <Providers>
      <div className="flex min-h-screen">
        <Nav name={session.name} role={session.role} permissions={[...PERMISSIONS[session.role]]} demo={demoMode()} />
        <main className="min-w-0 flex-1 px-8 py-6">{children}</main>
      </div>
    </Providers>
  );
}
