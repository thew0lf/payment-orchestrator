"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useRef, useState } from "react";

import { PageHeader } from "@/components/page-header";
import { QueryState } from "@/components/query-state";
import { Badge, type Tone } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { api, ApiError, newRequestId } from "@/lib/client/api";
import { label, when } from "@/lib/client/format";
import type { Page, Rule } from "@/lib/client/types";
import { type Condition, matches, OPS, type Node, preview, validate } from "@/lib/rule-filter";

const STAGE: Record<string, Tone> = { draft: "muted", shadow: "warn", live: "ok", archived: "muted" };
const EFFECTS: Record<Rule["kind"], string[]> = {
  risk: ["approve", "review", "step_up", "decline"],
  routing: ["default", "rebill-pool", "international"],
  alert: ["alg_ops", "alg_risk"],
};

/** "500" becomes 500 and "true" becomes true; text in quotes ("411111") stays text; lists are comma separated. */
function parseValue(text: string): unknown {
  const t = text.trim();
  const quoted = /^"(.*)"$/.exec(t);
  if (quoted) return quoted[1];
  if (t === "true" || t === "false") return t === "true";
  return t !== "" && !Number.isNaN(Number(t)) ? Number(t) : t;
}

type Row = { field: string; op: string; value: string };

function toCondition(r: Row): Condition {
  if (r.op === "is_true") return { field: r.field, op: r.op };
  if (["is_any_of", "is_none_of", "starts_with", "between"].includes(r.op)) return { field: r.field, op: r.op, values: r.value.split(",").map((v) => (r.op === "starts_with" ? v.trim() : parseValue(v))) };
  return { field: r.field, op: r.op, value: parseValue(r.value) };
}

function Builder({ onSaved }: { onSaved: () => void }) {
  const [kind, setKind] = useState<Rule["kind"]>("risk");
  const [name, setName] = useState("");
  const [group, setGroup] = useState<"all" | "any">("all");
  const [effect, setEffect] = useState("step_up");
  const [rows, setRows] = useState<Row[]>([{ field: "card_brand", op: "is_any_of", value: "amex, discover" }, { field: "amount_usd", op: "is_over", value: "500" }]);
  const [facts, setFacts] = useState('{"card_brand": "amex", "amount_usd": 640}');
  const requestId = useRef(newRequestId());

  const tree: Node = { op: group, children: rows.map(toCondition) };
  const problem = useMemo(() => {
    try {
      validate(tree);
      return null;
    } catch (e) {
      return (e as Error).message;
    }
  }, [JSON.stringify(tree)]); // eslint-disable-line react-hooks/exhaustive-deps
  let simulation: string;
  try {
    simulation = problem ? "Fix the conditions first." : matches(tree, JSON.parse(facts) as Record<string, unknown>) ? "The rule fires for these facts." : "The rule does not fire for these facts.";
  } catch {
    simulation = "The facts are not a JSON object.";
  }

  const save = useMutation({
    mutationFn: () => api<Rule>("rules", { method: "POST", query: { requestId: requestId.current }, body: { kind, name, when: tree, effect } }),
    onSuccess: () => {
      requestId.current = newRequestId();
      setName("");
      onSaved();
    },
  });
  const set = (i: number, patch: Partial<Row>) => setRows(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));

  return (
    <Card>
      <CardHeader title="New rule" sub="Starts as a draft; shadow and live each take a request and a second person's approval." />
      <div className="space-y-3 p-4 text-sm">
        <div className="flex flex-wrap gap-2">
          <label className="flex items-center gap-1">Kind
            <select aria-label="Kind" value={kind} onChange={(e) => { const k = e.target.value as Rule["kind"]; setKind(k); setEffect(EFFECTS[k][0]!); }} className="rounded border border-line px-2 py-1">
              {Object.keys(EFFECTS).map((k) => <option key={k}>{k}</option>)}
            </select>
          </label>
          <input aria-label="Rule name" placeholder="Name" value={name} onChange={(e) => setName(e.target.value)} className="min-w-48 flex-1 rounded border border-line px-2 py-1" />
        </div>
        <div className="flex items-center gap-2">When
          <select aria-label="Match" value={group} onChange={(e) => setGroup(e.target.value as "all" | "any")} className="rounded border border-line px-2 py-1"><option>all</option><option>any</option></select> of
        </div>
        {rows.map((r, i) => (
          <div key={i} className="flex flex-wrap gap-2 pl-4">
            <input aria-label={`Field ${i + 1}`} value={r.field} onChange={(e) => set(i, { field: e.target.value })} className="w-44 rounded border border-line px-2 py-1 font-mono text-xs" />
            <select aria-label={`Operator ${i + 1}`} value={r.op} onChange={(e) => set(i, { op: e.target.value })} className="rounded border border-line px-2 py-1">
              {OPS.map((o) => <option key={o} value={o}>{label(o)}</option>)}
            </select>
            {r.op !== "is_true" ? <input aria-label={`Value ${i + 1}`} placeholder={'500, true, or "text"'} value={r.value} onChange={(e) => set(i, { value: e.target.value })} className="min-w-40 flex-1 rounded border border-line px-2 py-1" /> : null}
            <Button size="sm" variant="ghost" aria-label={`Remove condition ${i + 1}`} onClick={() => setRows(rows.filter((_, j) => j !== i))} disabled={rows.length === 1}>Remove</Button>
          </div>
        ))}
        <Button size="sm" variant="outline" onClick={() => setRows([...rows, { field: "", op: "equals", value: "" }])}>Add condition</Button>
        <div className="flex items-center gap-2">Then
          <select aria-label="Effect" value={effect} onChange={(e) => setEffect(e.target.value)} className="rounded border border-line px-2 py-1">
            {EFFECTS[kind].map((e) => <option key={e}>{e}</option>)}
          </select>
        </div>
        <p aria-label="Preview" className="rounded bg-wash px-3 py-2">{problem ? <span role="alert" className="text-bad">{problem}</span> : preview(tree, effect)}</p>
        <label className="block">Simulate with facts (JSON)
          <textarea aria-label="Facts" value={facts} onChange={(e) => setFacts(e.target.value)} rows={2} className="mt-1 block w-full rounded border border-line px-2 py-1 font-mono text-xs" />
        </label>
        <p role="status">{simulation}</p>
        {save.error ? <p role="alert" className="text-bad">{(save.error as ApiError).problem?.title ?? save.error.message}</p> : null}
        <Button onClick={() => save.mutate()} disabled={!!problem || !name.trim() || save.isPending}>Save draft</Button>
      </div>
    </Card>
  );
}

export function Rules({ permissions, sub }: { permissions: string[]; sub: string }) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["rules"], queryFn: () => api<Page<"rules", Rule>>("rules") });
  const [message, setMessage] = useState<string | null>(null);
  const act = useMutation({
    mutationFn: ({ id, verb }: { id: string; verb: "requestPromotion" | "approvePromotion" }) => api<Rule>(`rules/${id}:${verb}`, { method: "POST", query: { requestId: newRequestId() } }),
    onSuccess: (r, v) => {
      setMessage(v.verb === "requestPromotion" ? `Promotion of ${r.name} to ${r.promotion?.to} requested` : `${r.name} is now ${r.lifecycle}`);
      void qc.invalidateQueries({ queryKey: ["rules"] });
    },
    onError: (e) => setMessage((e as ApiError).problem?.title ?? e.message),
  });
  const canWrite = permissions.includes("rules:write");
  const canPromote = permissions.includes("rules:promote");
  return (
    <>
      <PageHeader title="Rules" sub="Routing, risk and alert rules on one condition tree. Shadow rules record what they would do without acting." />
      {message ? <p role="status" className="mb-3 rounded-md bg-wash px-3 py-2 text-sm">{message}</p> : null}
      <div className="grid gap-4 xl:grid-cols-[1fr_28rem]">
        <div className="space-y-3">
          <QueryState q={q} empty="No rules yet." count={q.data?.rules?.length ?? 0} />
          {(q.data?.rules ?? []).map((r) => (
            <Card key={r.id}>
              <CardHeader title={r.name} sub={<span className="font-mono text-xs">{r.id} · {r.kind} · v{r.version}</span>} action={<Badge tone={STAGE[r.lifecycle]}>{r.lifecycle}</Badge>} />
              <div className="space-y-2 p-4 text-sm">
                <p>{preview(r.when as Node, r.effect)}</p>
                {r.shadow ? <p className="text-muted">Shadow, last 24 hours: would have fired on {r.shadow.fired24h} payments, {r.shadow.laterDisputed} of them later disputed.</p> : null}
                {r.promotion && !r.promotion.approvedBy ? (
                  <p className="text-warn">Promotion to {r.promotion.to} requested by {r.promotion.requestedBy}, {when(r.promotion.requestedAt)}; waiting for a second person.</p>
                ) : null}
                <div className="flex gap-2">
                  {canWrite && r.lifecycle !== "live" && r.lifecycle !== "archived" && !(r.promotion && !r.promotion.approvedBy) ? (
                    <Button size="sm" variant="outline" onClick={() => act.mutate({ id: r.id, verb: "requestPromotion" })}>Request promotion</Button>
                  ) : null}
                  {canPromote && r.promotion && !r.promotion.approvedBy && r.promotion.requestedBy !== sub ? (
                    <Button size="sm" onClick={() => act.mutate({ id: r.id, verb: "approvePromotion" })}>Approve promotion</Button>
                  ) : null}
                </div>
              </div>
            </Card>
          ))}
        </div>
        {canWrite ? <Builder onSaved={() => void qc.invalidateQueries({ queryKey: ["rules"] })} /> : null}
      </div>
    </>
  );
}
