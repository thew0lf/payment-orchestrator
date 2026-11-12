"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import { PageHeader } from "@/components/page-header";
import { StateBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { DataTable } from "@/components/ui/data-table";
import { api, ApiError } from "@/lib/client/api";
import { label, money, when } from "@/lib/client/format";
import type { Page, Payment } from "@/lib/client/types";

const STATES = ["", "captured", "authorized", "pending", "requires_action", "declined", "unknown", "refunded", "partially_refunded", "voided", "failed"];

const columns: ColumnDef<Payment, unknown>[] = [
  { header: "Payment", accessorKey: "id", cell: (c) => <span className="font-mono text-xs">{c.getValue() as string}</span> },
  { header: "State", accessorKey: "state", cell: (c) => <StateBadge value={c.getValue() as string} /> },
  { header: "Amount", id: "amount", cell: (c) => <span className="tabular">{money(c.row.original.amount)}</span> },
  { header: "Method", accessorKey: "paymentMethodType", cell: (c) => label(c.getValue() as string) },
  { header: "Merchant account", accessorKey: "merchantAccountId", cell: (c) => <span className="font-mono text-xs">{c.getValue() as string}</span> },
  { header: "Risk", id: "risk", cell: (c) => <StateBadge value={c.row.original.risk?.decision} /> },
  { header: "Created", accessorKey: "createdAt", cell: (c) => <span className="text-muted">{when(c.getValue() as string)}</span> },
];

function Payments() {
  const router = useRouter();
  const params = useSearchParams();
  const [state, setState] = useState(params.get("state") ?? "");
  const [custom, setCustom] = useState("");
  const [tokens, setTokens] = useState<string[]>([]);
  const filter = custom || (state ? `state eq "${state}"` : "");
  const q = useQuery({
    queryKey: ["payments", filter, tokens.at(-1)],
    queryFn: () => api<Page<"payments", Payment>>("payments", { query: { filter, pageSize: "25", pageToken: tokens.at(-1) } }),
    placeholderData: keepPreviousData,
  });
  const err = q.error instanceof ApiError ? q.error.problem.title : null;

  return (
    <>
      <PageHeader title="Payments" sub={q.data ? `${q.data.totalSize} matching` : undefined} />
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <select aria-label="State" value={state} onChange={(e) => { setState(e.target.value); setCustom(""); setTokens([]); }} className="h-9 rounded-md border border-line bg-white px-2 text-sm">
          {STATES.map((s) => <option key={s} value={s}>{s ? label(s) : "All states"}</option>)}
        </select>
        <form className="flex flex-1 gap-2" onSubmit={(e) => { e.preventDefault(); const v = new FormData(e.currentTarget).get("f"); setCustom(String(v ?? "")); setTokens([]); }}>
          <input name="f" aria-label="Filter" placeholder='filter, for example: amount.amountMinor gt 10000 and risk.decision ne "approve"' className="h-9 min-w-0 flex-1 rounded-md border border-line bg-white px-3 font-mono text-xs" />
          <Button variant="outline" type="submit">Apply</Button>
        </form>
      </div>
      {err ? <p role="alert" className="mb-3 rounded-md bg-bad/10 px-3 py-2 text-sm text-bad">{err}</p> : null}
      <Card>
        <DataTable columns={columns} data={q.data?.payments ?? []} onRowClick={(p) => router.push(`/payments/${p.id}`)} empty={q.isLoading ? "Loading…" : "No payments match."} />
        <div className="flex items-center justify-end gap-2 border-t border-line px-4 py-2">
          <Button variant="outline" size="sm" disabled={!tokens.length} onClick={() => setTokens((t) => t.slice(0, -1))}>Previous</Button>
          <Button variant="outline" size="sm" disabled={!q.data?.nextPageToken} onClick={() => q.data?.nextPageToken && setTokens((t) => [...t, q.data!.nextPageToken!])}>Next</Button>
        </div>
      </Card>
    </>
  );
}

export default function PaymentsPage() {
  return <Suspense><Payments /></Suspense>;
}
