"use client";

import { useQuery } from "@tanstack/react-query";

import { PageHeader } from "@/components/page-header";
import { Badge, StateBadge } from "@/components/ui/badge";
import { Card, CardHeader } from "@/components/ui/card";
import { api } from "@/lib/client/api";
import { label, money, pct } from "@/lib/client/format";
import type { MerchantAccount, Page } from "@/lib/client/types";

function Meter({ used, limit }: { used: number; limit: number }) {
  const r = limit ? Math.min(used / limit, 1) : 0;
  const tone = r >= 0.9 ? "bg-bad" : r >= 0.75 ? "bg-warn" : "bg-blue";
  return (
    <div className="h-1.5 w-full rounded-full bg-wash" role="meter" aria-valuenow={Math.round(r * 100)} aria-valuemin={0} aria-valuemax={100}>
      <div className={`h-1.5 rounded-full ${tone}`} style={{ width: `${r * 100}%` }} />
    </div>
  );
}

export default function MerchantAccounts() {
  const q = useQuery({ queryKey: ["merchantAccounts"], queryFn: () => api<Page<"merchantAccounts", MerchantAccount>>("merchantAccounts") });
  return (
    <>
      <PageHeader title="Merchant accounts" sub="Health and cap utilization the router reads before every decision" />
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {(q.data?.merchantAccounts ?? []).map((a) => (
          <Card key={a.id}>
            <CardHeader
              title={a.displayName}
              sub={<span className="font-mono text-xs">{a.id} · {a.processorId}{a.acquirerGroup ? ` · ${a.acquirerGroup}` : ""}</span>}
              action={a.enabled ? <StateBadge value={a.health?.circuit ?? "closed"} /> : <Badge tone="muted">disabled</Badge>}
            />
            <div className="space-y-3 p-4 text-sm">
              <div className="flex justify-between"><span className="text-muted">Approval rate</span><span className="tabular">{pct(a.health?.approvalRate)}</span></div>
              {(a.health?.utilization ?? []).map((u) => (
                <div key={u.cap}>
                  <div className="mb-1 flex justify-between text-xs"><span>{label(u.cap)}</span><span className="tabular text-muted">{money({ amountMinor: u.used, currency: "USD" })} of {money({ amountMinor: u.limit, currency: "USD" })}</span></div>
                  <Meter used={u.used} limit={u.limit} />
                </div>
              ))}
              <div className="flex flex-wrap gap-1 pt-1">{(a.enabledBrands ?? []).map((b) => <Badge key={b} tone="muted">{b}</Badge>)}</div>
            </div>
          </Card>
        ))}
      </div>
    </>
  );
}
