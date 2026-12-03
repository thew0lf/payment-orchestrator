"use client";

import { useQuery } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { PageHeader } from "@/components/page-header";
import { StateBadge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { DataTable } from "@/components/ui/data-table";
import { api } from "@/lib/client/api";
import { when } from "@/lib/client/format";
import type { Decision, Page } from "@/lib/client/types";

const columns: ColumnDef<Decision, unknown>[] = [
  { header: "When", accessorKey: "createdAt", cell: (c) => <span className="text-muted">{when(c.getValue() as string)}</span> },
  { header: "Payment", accessorKey: "paymentId", cell: (c) => <span className="font-mono text-xs">{c.getValue() as string}</span> },
  { header: "Decision", accessorKey: "decision", cell: (c) => <StateBadge value={c.getValue() as string} /> },
  { header: "Selected", accessorKey: "selectedMerchantAccountId", cell: (c) => <span className="font-mono text-xs">{(c.getValue() as string) ?? ""}</span> },
  { header: "Cascade", id: "cascade", cell: (c) => <span className="font-mono text-xs text-muted">{(c.row.original.cascade ?? []).join(" → ")}</span> },
  { header: "Config", id: "config", cell: (c) => <span className="text-xs">{c.row.original.configName} v{c.row.original.configVersion}</span> },
  { header: "Rule", accessorKey: "selectedByRule", cell: (c) => <span className="text-xs">{(c.getValue() as string) ?? "default"}</span> },
];

export default function Routing() {
  const router = useRouter();
  const [decision, setDecision] = useState("");
  const q = useQuery({
    queryKey: ["routingDecisions", decision],
    queryFn: () => api<Page<"routingDecisions", Decision>>("routingDecisions", { query: { pageSize: "50", filter: decision ? `decision eq "${decision}"` : undefined } }),
  });
  return (
    <>
      <PageHeader title="Routing decisions" sub="Why each payment went where it went, pinned to the config version that decided it" />
      <div className="mb-3">
        <select aria-label="Decision" value={decision} onChange={(e) => setDecision(e.target.value)} className="h-9 rounded-md border border-line bg-white px-2 text-sm">
          <option value="">All decisions</option>
          <option value="routed">Routed</option>
          <option value="blocked">Blocked</option>
          <option value="no_eligible_account">No eligible account</option>
        </select>
      </div>
      <Card>
        <DataTable columns={columns} data={q.data?.routingDecisions ?? []} onRowClick={(d) => router.push(`/payments/${d.paymentId}`)} empty={q.isLoading ? "Loading…" : "No decisions."} />
      </Card>
    </>
  );
}
