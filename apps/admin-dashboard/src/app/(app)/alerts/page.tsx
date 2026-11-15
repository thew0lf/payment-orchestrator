"use client";

import { useQuery } from "@tanstack/react-query";

import { PageHeader } from "@/components/page-header";
import { QueryState } from "@/components/query-state";
import { Badge } from "@/components/ui/badge";
import { Card, CardHeader } from "@/components/ui/card";
import { api } from "@/lib/client/api";
import { label, when } from "@/lib/client/format";
import type { AlertGroup, Event, Page } from "@/lib/client/types";

type Fired = { rule_id: string; rule_version: number; mode: string; subject_type: string; subject_id: string; effects: string[] };

/** Alert groups with their channels, and recent rule.fired events. */
export default function Alerts() {
  const groups = useQuery({ queryKey: ["alertGroups"], queryFn: () => api<Page<"alertGroups", AlertGroup>>("alertGroups") });
  const fires = useQuery({ queryKey: ["events", "rule.fired"], queryFn: () => api<Page<"events", Event>>("events", { query: { filter: 'type eq "rule.fired"' } }) });
  return (
    <>
      <PageHeader title="Alerts" sub="Alert groups with their channels, and recent rule.fired events. Shadow fires are recorded and notify no one." />
      <QueryState q={groups} empty="No alert groups." count={groups.data?.alertGroups?.length ?? 0} />
      <div className="grid gap-4 xl:grid-cols-2">
        {(groups.data?.alertGroups ?? []).map((g) => (
          <Card key={g.id}>
            <CardHeader title={g.name} sub={<span className="font-mono text-xs">{g.id}</span>} action={g.dependentRuleIds?.length ? <Badge tone="info">{g.dependentRuleIds.length} rules</Badge> : <Badge tone="muted">no rules</Badge>} />
            <ul className="space-y-1 p-4 text-sm">
              {g.channels.map((c, i) => (
                <li key={i} className="flex justify-between"><span>{label(c.kind)} <span className="font-mono text-xs text-muted">{c.target}</span></span><span className="text-xs text-muted">{c.severityMin ?? "info"} and above</span></li>
              ))}
            </ul>
          </Card>
        ))}
      </div>
      <Card className="mt-4">
        <CardHeader title="Recent rule fires" sub="From rule.fired events" />
        <div className="px-4"><QueryState q={fires} empty="No rule fires." count={fires.data?.events?.length ?? 0} /></div>
        <table className="w-full text-sm">
          <thead className="text-left text-xs text-muted"><tr><th className="px-4 py-2">When</th><th>Rule</th><th>Mode</th><th>Subject</th><th>Effects</th></tr></thead>
          <tbody>
            {(fires.data?.events ?? []).map((e) => {
              const d = e.data as unknown as Fired;
              return (
                <tr key={e.id} className="border-t border-line">
                  <td className="px-4 py-2 text-xs">{when(e.occurredAt)}</td>
                  <td className="font-mono text-xs">{d.rule_id} v{d.rule_version}</td>
                  <td><Badge tone={d.mode === "live" ? "ok" : "warn"}>{d.mode}</Badge></td>
                  <td className="text-xs">{label(d.subject_type)} <span className="font-mono">{d.subject_id}</span></td>
                  <td className="text-xs">{(d.effects ?? []).length ? d.effects.join(", ") : d.mode === "shadow" ? "none (shadow)" : "none"}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </Card>
    </>
  );
}
