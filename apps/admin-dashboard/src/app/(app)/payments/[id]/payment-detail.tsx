"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRef, useState } from "react";

import { AssistantPanel } from "@/components/assistant-panel";
import { PageHeader } from "@/components/page-header";
import { StateBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardHeader, Field } from "@/components/ui/card";
import { api, ApiError, newRequestId } from "@/lib/client/api";
import { label, money, when } from "@/lib/client/format";
import type { Attempt, Decision, Page, Payment, Refund } from "@/lib/client/types";

type Verb = "capture" | "void" | "refund";

export function PaymentDetail({ id, permissions, assistant = false }: { id: string; permissions: string[]; assistant?: boolean }) {
  const qc = useQueryClient();
  const payment = useQuery({ queryKey: ["payment", id], queryFn: () => api<Payment>(`payments/${id}`) });
  const attempts = useQuery({ queryKey: ["payment", id, "attempts"], queryFn: () => api<Page<"attempts", Attempt>>(`payments/${id}/attempts`) });
  const refunds = useQuery({ queryKey: ["payment", id, "refunds"], queryFn: () => api<Page<"refunds", Refund>>(`payments/${id}/refunds`) });
  const canRoute = permissions.includes("routing:read");
  const decisions = useQuery({
    queryKey: ["payment", id, "decisions"],
    enabled: canRoute,
    queryFn: () => api<Page<"routingDecisions", Decision>>("routingDecisions", { query: { filter: `paymentId eq "${id}"` } }),
  });

  // One requestId per intent. A retry after a timeout reuses it, so the core replays instead of acting twice.
  const intent = useRef<{ verb: Verb; requestId: string; body: string } | null>(null);
  const [refundAmount, setRefundAmount] = useState("");
  const [message, setMessage] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);

  const act = useMutation({
    mutationFn: async ({ verb, body }: { verb: Verb; body?: Record<string, unknown> }) => {
      const key = JSON.stringify(body ?? {});
      if (!intent.current || intent.current.verb !== verb || intent.current.body !== key) intent.current = { verb, requestId: newRequestId(), body: key };
      return api<unknown>(`payments/${id}:${verb}`, { method: "POST", query: { requestId: intent.current.requestId }, body: body ?? {}, ifMatch: payment.data?.etag });
    },
    onSuccess: (_, { verb }) => {
      intent.current = null;
      setRefundAmount("");
      setMessage({ tone: "ok", text: `${label(verb)} accepted.` });
      void qc.invalidateQueries({ queryKey: ["payment", id] });
      void qc.invalidateQueries({ queryKey: ["payments"] });
    },
    onError: (e) => {
      // A definite answer ends the intent. 409 (still in flight), any 5xx and network errors are
      // not definite: the next click retries with the same requestId, so the core replays.
      if (e instanceof ApiError && e.status < 500 && e.status !== 409) intent.current = null;
      const p = e instanceof ApiError ? e.problem : null;
      const allowed = p?.state?.allowed ? ` Allowed from: ${p.state.allowed.map(label).join(", ")}.` : "";
      setMessage({ tone: "bad", text: `${p?.title ?? "Request failed"}.${allowed}` });
      if (e instanceof ApiError && e.status === 412) void qc.invalidateQueries({ queryKey: ["payment", id] });
    },
  });

  const p = payment.data;
  if (payment.isError) return <PageHeader title="Payment not found" sub={id} />;
  if (!p) return <p className="text-sm text-muted">Loading…</p>;

  const refundable = p.amount.amountMinor - (p.amountRefunded?.amountMinor ?? 0);
  const canWrite = permissions.includes("payments:write");
  const canRefund = permissions.includes("payments:refund");

  return (
    <>
      <PageHeader title={money(p.amount)} sub={p.id}>
        <StateBadge value={p.state} />
      </PageHeader>
      {message ? <p role="status" className={`mb-4 rounded-md px-3 py-2 text-sm ${message.tone === "ok" ? "bg-ok/10 text-ok" : "bg-bad/10 text-bad"}`}>{message.text}</p> : null}

      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader title="Summary" />
          <dl className="grid grid-cols-2 gap-x-6 gap-y-3 p-4 sm:grid-cols-3">
            <Field label="Customer"><span className="font-mono text-xs">{p.customerId}</span></Field>
            <Field label="Method">{label(p.paymentMethodType)}</Field>
            <Field label="Reference">{p.reference ?? "None"}</Field>
            <Field label="Merchant account"><span className="font-mono text-xs">{p.merchantAccountId ?? "None"}</span></Field>
            <Field label="Processor">{p.processorId ?? "None"}</Field>
            <Field label="Processor transaction"><span className="font-mono text-xs">{p.processorTransactionId ?? "None"}</span></Field>
            <Field label="Captured">{money(p.amountCaptured)}</Field>
            <Field label="Refunded">{money(p.amountRefunded)}</Field>
            <Field label="Created">{when(p.createdAt)}</Field>
            {p.decline ? <Field label="Decline">{label(p.decline.code)} ({p.decline.category}{p.decline.advice ? `, ${label(p.decline.advice)}` : ""})</Field> : null}
            {p.risk ? <Field label="Risk"><StateBadge value={p.risk.decision} /> <span className="tabular ml-1 text-xs text-muted">{p.risk.score?.toFixed(2)} · {p.risk.modelVersion}{p.risk.policy ? ` · ${label(p.risk.policy)}` : ""}</span></Field> : null}
            {p.risk?.reasons?.length ? <Field label="Risk reasons">{p.risk.reasons.join("; ")}</Field> : null}
            {p.risk?.contributions?.length ? (
              <Field label="Score drivers">
                <ul className="space-y-0.5 text-xs">
                  {p.risk.contributions.map((c) => (
                    <li key={c.feature} className="flex justify-between gap-3">
                      <span className="font-mono">{c.feature}</span>
                      <span className={`tabular ${(c.weight ?? 0) > 0 ? "text-bad" : "text-ok"}`}>{(c.weight ?? 0) > 0 ? "+" : ""}{(c.weight ?? 0).toFixed(2)}</span>
                    </li>
                  ))}
                </ul>
              </Field>
            ) : null}
            {p.risk?.shadowRules?.length ? <Field label="Shadow rules">{p.risk.shadowRules.map((r) => r.id).join(", ")}</Field> : null}
            {p.settlement ? <Field label="Settlement">{label(p.settlement.status)} · expected {when(p.settlement.expectedSettlementAt)}</Field> : null}
          </dl>
          {p.state === "unknown" ? (
            <p className="mx-4 mb-4 rounded-md bg-warn/10 px-3 py-2 text-sm text-warn">The processor did not answer. The reconciler owns this payment and will resolve it from the processor&apos;s records; no one re-charges it.</p>
          ) : null}
        </Card>

        <Card>
          <CardHeader title="Actions" sub="Each action carries a requestId and If-Match" />
          <div className="space-y-3 p-4">
            {canWrite ? (
              <div className="flex gap-2">
                <Button disabled={p.state !== "authorized" || act.isPending} onClick={() => act.mutate({ verb: "capture" })}>Capture</Button>
                <Button variant="outline" disabled={p.state !== "authorized" || act.isPending} onClick={() => act.mutate({ verb: "void" })}>Void</Button>
              </div>
            ) : null}
            {canRefund ? (
              <form
                className="flex gap-2"
                onSubmit={(e) => {
                  e.preventDefault();
                  const minor = refundAmount ? Math.round(Number(refundAmount) * 100) : refundable;
                  act.mutate({ verb: "refund", body: { amount: { amountMinor: minor, currency: p.amount.currency } } });
                }}
              >
                <input aria-label="Refund amount" inputMode="decimal" placeholder={(refundable / 100).toFixed(2)} value={refundAmount} onChange={(e) => setRefundAmount(e.target.value)} className="h-9 w-28 rounded-md border border-line px-2 text-sm tabular" />
                <Button variant="danger" type="submit" disabled={!["captured", "partially_refunded"].includes(p.state) || act.isPending}>Refund</Button>
              </form>
            ) : null}
            {!canWrite && !canRefund ? <p className="text-sm text-muted">Your role is read only.</p> : null}
          </div>
        </Card>

        <Card className="lg:col-span-3">
          <CardHeader title="Attempts" sub="Every hop of the cascade, with the routing config that chose it" />
          <table className="w-full text-sm">
            <thead className="bg-wash text-left text-xs uppercase tracking-wide text-muted">
              <tr><th className="px-4 py-2">#</th><th className="px-4 py-2">Hop</th><th className="px-4 py-2">Merchant account</th><th className="px-4 py-2">Outcome</th><th className="px-4 py-2">Decline</th><th className="px-4 py-2">Config</th><th className="px-4 py-2 text-right">Latency</th></tr>
            </thead>
            <tbody className="divide-y divide-line">
              {(attempts.data?.attempts ?? []).map((a) => (
                <tr key={a.attemptNumber}>
                  <td className="px-4 py-2 tabular">{a.attemptNumber}</td>
                  <td className="px-4 py-2 tabular">{a.cascadeHop ?? 0}</td>
                  <td className="px-4 py-2 font-mono text-xs">{a.merchantAccountId}</td>
                  <td className="px-4 py-2"><StateBadge value={a.outcome} /></td>
                  <td className="px-4 py-2">{a.decline ? `${label(a.decline.code)} (${a.decline.advice ? label(a.decline.advice) : a.decline.category})` : ""}</td>
                  <td className="px-4 py-2 text-xs text-muted">{a.configSnapshot ? `${a.configSnapshot.configName} v${a.configSnapshot.configVersion} · ${a.configSnapshot.selectedByRule ?? "default"}` : ""}</td>
                  <td className="px-4 py-2 text-right tabular text-muted">{a.processorLatencyMs != null ? `${a.processorLatencyMs} ms` : ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>

        {canRoute ? (
          <Card className="lg:col-span-2">
            <CardHeader title="Routing decision" />
            {(decisions.data?.routingDecisions ?? []).map((d) => (
              <div key={d.id} className="space-y-2 p-4 text-sm">
                <div className="flex items-center gap-2"><StateBadge value={d.decision} /><span className="text-muted">{d.configName} v{d.configVersion} · rule {d.selectedByRule ?? "default"}</span></div>
                <div>Cascade: <span className="font-mono text-xs">{(d.cascade ?? []).join(" → ") || "none"}</span></div>
                {d.reasons?.length ? <ul className="list-disc pl-5 text-muted">{d.reasons.map((r) => <li key={r}>{r}</li>)}</ul> : null}
              </div>
            ))}
            {decisions.data && !decisions.data.routingDecisions.length ? <p className="p-4 text-sm text-muted">No decision recorded.</p> : null}
          </Card>
        ) : null}

        <Card className={canRoute ? "" : "lg:col-span-3"}>
          <CardHeader title="Refunds" />
          <ul className="divide-y divide-line">
            {(refunds.data?.refunds ?? []).map((r) => (
              <li key={r.id} className="flex items-center justify-between px-4 py-2 text-sm">
                <span className="tabular">{money(r.amount)}</span>
                <StateBadge value={r.state} />
                <span className="text-xs text-muted">{when(r.createdAt)}</span>
              </li>
            ))}
            {refunds.data && !refunds.data.refunds.length ? <li className="px-4 py-6 text-center text-sm text-muted">No refunds.</li> : null}
          </ul>
        </Card>
      </div>
      {assistant ? (
        <div className="mt-4">
          <AssistantPanel mode="fraud-case" initialQuestion={`Summarize payment ${id}, explain its risk score and list related activity.`} />
        </div>
      ) : null}
      <p className="mt-6 text-sm"><Link href="/payments" className="text-blue hover:underline">Back to payments</Link></p>
    </>
  );
}
