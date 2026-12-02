"use client";

import Link from "next/link";
import { useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { PageHeader } from "@/components/page-header";
import { QueryState } from "@/components/query-state";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { api, ApiError, newRequestId } from "@/lib/client/api";
import { label, when } from "@/lib/client/format";
import type { Case, Page } from "@/lib/client/types";

/** The decisions each kind of case takes, with what each one does. */
const DECISIONS: Record<Case["kind"], { value: Case["decision"] & string; text: string; tone: "primary" | "outline" }[]> = {
  review: [
    { value: "approve", text: "Approve", tone: "primary" },
    { value: "decline", text: "Decline", tone: "outline" },
  ],
  alert: [
    { value: "confirm_fraud", text: "Confirm fraud", tone: "outline" },
    { value: "dismiss", text: "Dismiss", tone: "primary" },
  ],
};

function Subject({ c }: { c: Case }) {
  if (c.subjectType === "payment") return <Link href={`/payments/${c.subjectId}`} className="font-mono text-xs underline">{c.subjectId}</Link>;
  return <span className="font-mono text-xs">{label(c.subjectType)} {c.subjectId}</span>;
}

function Decide({ c, onDone }: { c: Case; onDone: (m: string) => void }) {
  const [note, setNote] = useState("");
  // A requestId belongs to one request (this decision with this note). It is reused only to retry
  // that same request after a network error, a 5xx or request-in-progress; any answer the core gave keeps its receipt, so
  // a new decision, a new note or a retry after a 4xx gets a new id.
  const pending = useRef<{ key: string; id: string } | null>(null);
  const qc = useQueryClient();
  const decide = useMutation({
    mutationFn: (decision: string) => {
      const body = { decision, note: note.trim() || undefined };
      const key = JSON.stringify(body);
      if (pending.current?.key !== key) pending.current = { key, id: newRequestId() };
      return api<Case>(`cases/${c.id}:decide`, { method: "POST", query: { requestId: pending.current.id }, ifMatch: c.etag, body });
    },
    onSuccess: (r) => {
      pending.current = null;
      onDone(`${r.id} closed: ${label(r.decision ?? "")}${r.label ? `, labeled ${r.label}` : ""}`);
      void qc.invalidateQueries({ queryKey: ["cases"] });
      void qc.invalidateQueries({ queryKey: ["payments"] });
    },
    onError: (e) => {
      // 409 request-in-progress means the same request is still running: keep its id for the retry.
      if (e instanceof ApiError && e.status < 500 && e.problem?.type !== "urn:payorch:problem:request-in-progress") pending.current = null;
      onDone((e as ApiError).problem?.title ?? e.message);
      void qc.invalidateQueries({ queryKey: ["cases"] });
    },
  });
  return (
    <div className="space-y-2">
      <label className="block text-xs text-muted">Note
        <textarea aria-label={`Note for ${c.id}`} value={note} maxLength={2000} onChange={(e) => setNote(e.target.value)} rows={2} className="mt-1 block w-full rounded border border-line px-2 py-1 text-sm" />
      </label>
      <div className="flex gap-2">
        {DECISIONS[c.kind].map((d) => (
          <Button key={d.value} size="sm" variant={d.tone} disabled={decide.isPending} onClick={() => decide.mutate(d.value)}>{d.text}</Button>
        ))}
      </div>
    </div>
  );
}

/** Manual reviews and live detector alerts. An analyst's decision closes the case and becomes a training label. */
export function Cases({ permissions }: { permissions: string[] }) {
  const [status, setStatus] = useState<"open" | "closed">("open");
  const [message, setMessage] = useState<string | null>(null);
  const q = useQuery({ queryKey: ["cases", status], queryFn: () => api<Page<"cases", Case>>("cases", { query: { filter: `status eq "${status}"` } }) });
  const canDecide = permissions.includes("cases:write");
  const rows = q.data?.cases ?? [];
  return (
    <>
      <PageHeader title="Cases" sub="Payments held for manual review and live detector alerts. A decision closes the case and becomes a training label for the payment." />
      <div role="tablist" aria-label="Case status" className="mb-3 flex gap-2">
        {(["open", "closed"] as const).map((s) => (
          <Button key={s} role="tab" aria-selected={status === s} size="sm" variant={status === s ? "primary" : "outline"} onClick={() => setStatus(s)}>{label(s)}</Button>
        ))}
      </div>
      {message ? <p role="status" className="mb-3 rounded-md bg-wash px-3 py-2 text-sm">{message}</p> : null}
      <QueryState q={q} empty={status === "open" ? "No open cases." : "No closed cases."} count={rows.length} />
      <div className="grid gap-4 xl:grid-cols-2">
        {rows.map((c) => (
          <Card key={c.id}>
            <CardHeader
              title={c.kind === "review" ? "Manual review" : `Alert: ${c.ruleId ?? "rule"}`}
              sub={<span className="font-mono text-xs">{c.id} · opened {when(c.openedAt)}</span>}
              action={<Badge tone={c.kind === "review" ? "warn" : "info"}>{c.kind}</Badge>}
            />
            <div className="space-y-2 p-4 text-sm">
              <p>Subject: <Subject c={c} /></p>
              {c.reasons?.length ? <ul className="list-disc pl-5">{c.reasons.map((r, i) => <li key={i}>{r}</li>)}</ul> : null}
              {typeof c.risk?.score === "number" ? <p className="text-muted">Risk score {c.risk.score} from {c.risk.modelVersion}</p> : null}
              {c.status === "closed" ? (
                <p>
                  {label(c.decision ?? "")} by <span className="font-mono text-xs">{c.decidedBy}</span>, {when(c.decidedAt ?? c.openedAt)}
                  {c.label ? <> · label {c.label}{c.labelReportedAt ? "" : " (not yet reported)"}</> : null}
                  {c.note ? <span className="block text-muted">{c.note}</span> : null}
                </p>
              ) : canDecide ? (
                <Decide c={c} onDone={setMessage} />
              ) : null}
            </div>
          </Card>
        ))}
      </div>
    </>
  );
}
