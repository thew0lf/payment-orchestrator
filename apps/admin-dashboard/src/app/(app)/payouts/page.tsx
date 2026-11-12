"use client";

import { useQuery } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { useState } from "react";

import { PageHeader } from "@/components/page-header";
import { StateBadge } from "@/components/ui/badge";
import { Card, CardHeader } from "@/components/ui/card";
import { DataTable } from "@/components/ui/data-table";
import { api } from "@/lib/client/api";
import { label, money, when } from "@/lib/client/format";
import type { BankingDay, Page, Payout } from "@/lib/client/types";

const columns: ColumnDef<Payout, unknown>[] = [
  { header: "Payout", accessorKey: "id", cell: (c) => <span className="font-mono text-xs">{c.getValue() as string}</span> },
  { header: "State", accessorKey: "state", cell: (c) => <StateBadge value={c.getValue() as string} /> },
  { header: "Amount", id: "amount", cell: (c) => <span className="tabular">{money(c.row.original.amount)}</span> },
  { header: "Speed", accessorKey: "speed", cell: (c) => label(c.getValue() as string) },
  { header: "Rail", accessorKey: "rail", cell: (c) => label(c.getValue() as string) },
  { header: "Payee", accessorKey: "payeeId", cell: (c) => <span className="font-mono text-xs">{c.getValue() as string}</span> },
  {
    header: "Settlement",
    id: "settlement",
    cell: (c) => {
      const s = c.row.original.settlement;
      if (!s) return "";
      return <span className="text-xs">{label(s.status)} · {when(s.settledAt ?? s.expectedSettlementAt)}{s.delayReason ? ` · ${s.delayReason}` : ""}</span>;
    },
  },
  { header: "Remittance", id: "remit", cell: (c) => <span className="text-xs text-muted">{c.row.original.remittance?.invoices?.length ? `${c.row.original.remittance.invoices.length} ${c.row.original.remittance.invoices.length === 1 ? "invoice" : "invoices"}` : (c.row.original.remittance?.memo ?? "")}</span> },
];

export default function Payouts() {
  const [state, setState] = useState("");
  const q = useQuery({
    queryKey: ["payouts", state],
    queryFn: () => api<Page<"payouts", Payout>>("payouts", { query: { pageSize: "50", filter: state ? `state eq "${state}"` : undefined } }),
  });
  const cal = useQuery({ queryKey: ["calendar"], queryFn: () => api<{ days: BankingDay[] }>("bankingCalendar:next") });
  return (
    <>
      <PageHeader title="Payouts" sub="ACH, same-day ACH, RTP and wire to payees; dates come from the banking calendar" />
      <div className="mb-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {(cal.data?.days ?? []).filter((d) => d.rail !== "card").map((d) => (
          <div key={d.rail} className="rounded-lg border border-line bg-white px-4 py-3 text-sm">
            <div className="font-medium">{label(d.rail)}</div>
            <div className="text-xs text-muted">Submit by {when(d.submitBy)}</div>
            <div className="text-xs text-muted">Settles {d.settlesOn}{d.clearsOn ? `, clears ${d.clearsOn}` : ""}</div>
          </div>
        ))}
      </div>
      <div className="mb-3">
        <select aria-label="State" value={state} onChange={(e) => setState(e.target.value)} className="h-9 rounded-md border border-line bg-white px-2 text-sm">
          <option value="">All states</option>
          {["scheduled", "batched", "submitted", "in_transit", "paid", "returned", "failed"].map((s) => <option key={s} value={s}>{label(s)}</option>)}
        </select>
      </div>
      <Card>
        <CardHeader title={`${q.data?.totalSize ?? 0} payouts`} />
        <DataTable columns={columns} data={q.data?.payouts ?? []} empty={q.isLoading ? "Loading…" : "No payouts."} />
      </Card>
    </>
  );
}
