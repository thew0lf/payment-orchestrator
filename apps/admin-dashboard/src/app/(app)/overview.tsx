"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";

import { AssistantPanel } from "@/components/assistant-panel";
import { PageHeader } from "@/components/page-header";
import { StateBadge } from "@/components/ui/badge";
import { Card, CardHeader } from "@/components/ui/card";
import { api } from "@/lib/client/api";
import { label, money, pct, when } from "@/lib/client/format";
import type { BankingDay, MerchantAccount, Page, Payment } from "@/lib/client/types";

function Stat({ label: l, value, sub, href }: { label: string; value: string; sub?: string; href?: string }) {
  const body = (
    <div className="rounded-lg border border-line bg-white px-4 py-3">
      <div className="text-xs uppercase tracking-wide text-muted">{l}</div>
      <div className="tabular mt-1 text-2xl font-semibold text-navy">{value}</div>
      {sub ? <div className="mt-0.5 text-xs text-muted">{sub}</div> : null}
    </div>
  );
  return href ? <Link href={href}>{body}</Link> : body;
}

export function Overview({ assistant = false }: { assistant?: boolean }) {
  const payments = useQuery({ queryKey: ["payments", "recent"], queryFn: () => api<Page<"payments", Payment>>("payments", { query: { pageSize: "200" } }) });
  const accounts = useQuery({ queryKey: ["merchantAccounts"], queryFn: () => api<Page<"merchantAccounts", MerchantAccount>>("merchantAccounts") });
  const calendar = useQuery({ queryKey: ["calendar"], queryFn: () => api<{ days: BankingDay[] }>("bankingCalendar:next"), retry: false });

  const rows = payments.data?.payments ?? [];
  const decided = rows.filter((p) => !["pending", "requires_action", "created", "risk_review", "authorizing"].includes(p.state));
  const approved = decided.filter((p) => ["authorized", "captured", "refunded", "partially_refunded", "voided"].includes(p.state));
  const unknown = rows.filter((p) => p.state === "unknown");
  const volume = rows.filter((p) => p.amountCaptured && p.amountCaptured.amountMinor > 0).reduce((s, p) => s + (p.amountCaptured?.amountMinor ?? 0), 0);
  const declines = new Map<string, number>();
  for (const p of rows) if (p.decline) declines.set(p.decline.code, (declines.get(p.decline.code) ?? 0) + 1);

  return (
    <>
      <PageHeader title="Overview" sub={`Most recent ${rows.length} payments of ${payments.data?.totalSize ?? 0}`} />
      <div className="mb-6 grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat label="Approval rate" value={pct(decided.length ? approved.length / decided.length : 0)} sub={`${approved.length} of ${decided.length} decided`} />
        <Stat label="Captured volume" value={money({ amountMinor: volume, currency: "USD" })} />
        <Stat label="Reconciler queue" value={String(unknown.length)} sub="payments in UNKNOWN" href="/payments?state=unknown" />
        <Stat label="Merchant accounts" value={String(accounts.data?.totalSize ?? "")} sub={`${(accounts.data?.merchantAccounts ?? []).filter((a) => a.health?.circuit !== "closed").length} not closed`} href="/merchant-accounts" />
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader title="Declines by normalized code" sub="Shared taxonomy across every connector" />
          <ul className="divide-y divide-line">
            {[...declines.entries()].sort((a, b) => b[1] - a[1]).map(([code, n]) => (
              <li key={code} className="flex items-center justify-between px-4 py-2 text-sm">
                <span>{label(code)}</span>
                <span className="tabular text-muted">{n}</span>
              </li>
            ))}
            {declines.size === 0 ? <li className="px-4 py-6 text-center text-sm text-muted">No declines.</li> : null}
          </ul>
        </Card>
        <Card>
          <CardHeader title="Next cutoffs" sub="From the banking calendar; every settlement date comes from here" />
          <ul className="divide-y divide-line">
            {(calendar.data?.days ?? []).map((d) => (
              <li key={d.rail} className="grid grid-cols-[8rem_1fr_auto] items-center gap-2 px-4 py-2 text-sm">
                <span className="font-medium">{label(d.rail)}</span>
                <span className="text-muted">submit by {when(d.submitBy)}</span>
                <span className="tabular text-muted">settles {d.settlesOn}</span>
              </li>
            ))}
            {calendar.isError ? <li className="px-4 py-6 text-center text-sm text-muted">Not available for this role.</li> : null}
          </ul>
        </Card>
        <Card className="lg:col-span-2">
          <CardHeader title="Needs attention" sub="UNKNOWN payments are owned by the reconciler; nothing re-charges them" />
          <ul className="divide-y divide-line">
            {unknown.slice(0, 8).map((p) => (
              <li key={p.id}>
                <Link href={`/payments/${p.id}`} className="grid grid-cols-[10rem_8rem_1fr_auto] items-center gap-3 px-4 py-2 text-sm hover:bg-wash/60">
                  <span className="font-mono text-xs">{p.id}</span>
                  <span><StateBadge value={p.state} /></span>
                  <span className="tabular">{money(p.amount)}</span>
                  <span className="text-xs text-muted">{when(p.createdAt)}</span>
                </Link>
              </li>
            ))}
            {unknown.length === 0 ? <li className="px-4 py-6 text-center text-sm text-muted">Nothing waiting on the reconciler.</li> : null}
          </ul>
        </Card>
      </div>
      {assistant ? (
        <div className="mt-4">
          <AssistantPanel mode="operations" initialQuestion="Why did approvals change today, and which merchant accounts are near their caps?" />
        </div>
      ) : null}
    </>
  );
}
