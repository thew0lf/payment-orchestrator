"use client";

import { useQuery } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { useState } from "react";

import { PageHeader } from "@/components/page-header";
import { Badge, StateBadge } from "@/components/ui/badge";
import { Card, CardHeader } from "@/components/ui/card";
import { DataTable } from "@/components/ui/data-table";
import { api } from "@/lib/client/api";
import { when } from "@/lib/client/format";
import type { Delivery, Endpoint, Page } from "@/lib/client/types";

const columns: ColumnDef<Delivery, unknown>[] = [
  { header: "Event", accessorKey: "eventType", cell: (c) => <span className="font-mono text-xs">{c.getValue() as string}</span> },
  { header: "State", accessorKey: "state", cell: (c) => <StateBadge value={c.getValue() as string} /> },
  { header: "Attempts", id: "n", cell: (c) => <span className="tabular">{c.row.original.attempts.length}</span> },
  {
    header: "Last response",
    id: "last",
    cell: (c) => {
      const a = c.row.original.attempts.at(-1);
      return a ? <span className="text-xs">{a.statusCode ?? a.error ?? ""}{a.durationMs != null ? ` · ${a.durationMs} ms` : ""}</span> : "";
    },
  },
  { header: "Next attempt", accessorKey: "nextAttemptAt", cell: (c) => <span className="text-xs text-muted">{c.getValue() ? when(c.getValue() as string) : ""}</span> },
  { header: "Created", accessorKey: "createdAt", cell: (c) => <span className="text-xs text-muted">{when(c.getValue() as string)}</span> },
];

export default function Webhooks() {
  const [endpoint, setEndpoint] = useState<string | null>(null);
  const eps = useQuery({ queryKey: ["webhookEndpoints"], queryFn: () => api<Page<"webhookEndpoints", Endpoint>>("webhookEndpoints") });
  const dl = useQuery({
    queryKey: ["webhookDeliveries", endpoint],
    queryFn: () => api<Page<"webhookDeliveries", Delivery>>("webhookDeliveries", { query: { pageSize: "50", filter: endpoint ? `endpointId eq "${endpoint}"` : undefined } }),
  });
  return (
    <>
      <PageHeader title="Webhooks" sub="Signed deliveries with retries; the secret rotates with an overlap window" />
      <div className="mb-4 grid gap-3 md:grid-cols-2">
        {(eps.data?.webhookEndpoints ?? []).map((e) => (
          <button key={e.id} type="button" onClick={() => setEndpoint(endpoint === e.id ? null : e.id)} className={`rounded-lg border bg-white p-4 text-left text-sm ${endpoint === e.id ? "border-blue ring-2 ring-blue/20" : "border-line"}`}>
            <div className="flex items-center justify-between gap-2">
              <span className="truncate font-mono text-xs">{e.url}</span>
              {e.enabled ? <Badge tone="ok">enabled</Badge> : <Badge tone="bad">disabled</Badge>}
            </div>
            <div className="mt-2 text-xs text-muted">{e.eventTypes.join(", ")}</div>
            <div className="mt-1 text-xs text-muted">
              API {e.apiVersion} · {e.health?.consecutiveFailures ?? 0} consecutive failures · last success {when(e.health?.lastSuccessAt)}
              {e.secretPreviousExpiresAt ? ` · previous secret valid until ${when(e.secretPreviousExpiresAt)}` : ""}
            </div>
          </button>
        ))}
      </div>
      <Card>
        <CardHeader title="Deliveries" sub={endpoint ? `Filtered to ${endpoint}` : "All endpoints"} />
        <DataTable columns={columns} data={dl.data?.webhookDeliveries ?? []} empty={dl.isLoading ? "Loading…" : "No deliveries."} />
      </Card>
    </>
  );
}
