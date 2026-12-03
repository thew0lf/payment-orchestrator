"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";

import { cn } from "@/lib/utils";

import { Logo } from "./logo";

const ITEMS = [
  { href: "/", label: "Overview", perm: "payments:read" },
  { href: "/payments", label: "Payments", perm: "payments:read" },
  { href: "/merchant-accounts", label: "Merchant accounts", perm: "merchant_accounts:read" },
  { href: "/routing", label: "Routing history", perm: "routing:read" },
  { href: "/payouts", label: "Payouts", perm: "payouts:read" },
  { href: "/webhooks", label: "Webhooks", perm: "webhooks:read" },
  { href: "/rules", label: "Rules", perm: "rules:read" },
  { href: "/integrations", label: "Integrations", perm: "merchant_accounts:read" },
  { href: "/alerts", label: "Alerts", perm: "alert_groups:read" },
  { href: "/cases", label: "Cases", perm: "cases:read" },
];

export function Nav({ name, role, permissions, demo }: { name: string; role: string; permissions: string[]; demo: boolean }) {
  const path = usePathname();
  const router = useRouter();
  const signOut = async () => {
    await fetch("/api/session", { method: "DELETE" });
    router.replace("/login");
  };
  return (
    <aside className="flex w-60 shrink-0 flex-col border-r border-line bg-white">
      <div className="flex items-center gap-2 px-4 py-4">
        <Logo />
        <div>
          <div className="text-sm font-semibold text-navy">Payment Orchestrator</div>
          <div className="text-[11px] uppercase tracking-widest text-muted">Operator console</div>
        </div>
      </div>
      <nav className="flex-1 px-2" aria-label="Main">
        {ITEMS.filter((i) => permissions.includes(i.perm)).map((i) => {
          const active = i.href === "/" ? path === "/" : path.startsWith(i.href);
          return (
            <Link key={i.href} href={i.href} className={cn("mb-0.5 block rounded-md px-3 py-2 text-sm", active ? "bg-wash font-medium text-navy" : "text-ink hover:bg-wash/60")} aria-current={active ? "page" : undefined}>
              {i.label}
            </Link>
          );
        })}
      </nav>
      {demo ? <div className="mx-3 mb-3 rounded-md bg-warn/10 px-3 py-2 text-xs text-warn">Demo data. Set CORE_BASE_URL to connect a payments core.</div> : null}
      <div className="border-t border-line px-4 py-3 text-xs">
        <div className="font-medium text-ink">{name}</div>
        <div className="text-muted">{role}</div>
        <button onClick={signOut} className="mt-2 text-blue hover:underline">Sign out</button>
      </div>
    </aside>
  );
}
