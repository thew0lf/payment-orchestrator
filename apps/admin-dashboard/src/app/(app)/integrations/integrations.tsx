"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { PageHeader } from "@/components/page-header";
import { Badge, StateBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { api, ApiError, newRequestId } from "@/lib/client/api";
import { pct, when } from "@/lib/client/format";
import type { MerchantAccount, Page, Rule } from "@/lib/client/types";

/** One card per processor: its merchant accounts with health and credential references, and what depends on it. */
export function Integrations({ permissions }: { permissions: string[] }) {
  const qc = useQueryClient();
  const accounts = useQuery({ queryKey: ["merchantAccounts"], queryFn: () => api<Page<"merchantAccounts", MerchantAccount>>("merchantAccounts") });
  const rules = useQuery({ queryKey: ["rules"], queryFn: () => api<Page<"rules", Rule>>("rules"), enabled: permissions.includes("rules:read") });
  const [message, setMessage] = useState<string | null>(null);
  const rotate = useMutation({
    mutationFn: (id: string) => api<MerchantAccount>(`merchantAccounts/${id}:rotateCredential`, { method: "POST", query: { requestId: newRequestId() } }),
    onSuccess: (a) => {
      setMessage(`Credential for ${a.id} rotated`);
      void qc.invalidateQueries({ queryKey: ["merchantAccounts"] });
    },
    onError: (e) => setMessage((e as ApiError).problem?.title ?? e.message),
  });
  const byProcessor = new Map<string, MerchantAccount[]>();
  for (const a of accounts.data?.merchantAccounts ?? []) byProcessor.set(a.processorId, [...(byProcessor.get(a.processorId) ?? []), a]);
  const routingRules = (rules.data?.rules ?? []).filter((r) => r.kind === "routing");
  const canRotate = permissions.includes("merchant_accounts:write");
  return (
    <>
      <PageHeader title="Integrations" sub="Processors with their merchant accounts, health and credential references. Credentials are references; values never reach the console." />
      {message ? <p role="status" className="mb-3 rounded-md bg-wash px-3 py-2 text-sm">{message}</p> : null}
      <div className="grid gap-4 xl:grid-cols-2">
        {[...byProcessor.entries()].map(([processor, list]) => {
          const open = list.filter((a) => a.health?.circuit === "open").length;
          return (
            <Card key={processor}>
              <CardHeader title={processor} sub={`${list.length} merchant accounts · ${list[0]?.acquirerGroup ?? "acquirer not set"}`} action={<Badge tone={open ? "bad" : "ok"}>{open ? `${open} circuit open` : "connected"}</Badge>} />
              <table className="w-full text-sm">
                <thead className="text-left text-xs text-muted"><tr><th className="px-4 py-2">Account</th><th>Circuit</th><th>Approval</th><th>Credential</th><th /></tr></thead>
                <tbody>
                  {list.map((a) => (
                    <tr key={a.id} className="border-t border-line">
                      <td className="px-4 py-2 font-mono text-xs">{a.id}</td>
                      <td>{a.enabled ? <StateBadge value={a.health?.circuit ?? "closed"} /> : <Badge tone="muted">disabled</Badge>}</td>
                      <td className="tabular">{pct(a.health?.approvalRate)}</td>
                      <td className="text-xs text-muted">{a.credential?.rotatedAt ? `rotated ${when(a.credential.rotatedAt)}${a.credential.rotatedBy ? ` by ${a.credential.rotatedBy}` : ""}` : "not rotated yet"}</td>
                      <td className="pr-4 text-right">{canRotate ? <Button size="sm" variant="outline" aria-label={`Rotate credential for ${a.id}`} onClick={() => rotate.mutate(a.id)}>Rotate</Button> : null}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {routingRules.length ? (
                <div className="border-t border-line px-4 py-3 text-xs text-muted">Routing rules that send traffic to configs using these accounts: {routingRules.map((r) => r.name).join(", ")}</div>
              ) : null}
            </Card>
          );
        })}
      </div>
    </>
  );
}
