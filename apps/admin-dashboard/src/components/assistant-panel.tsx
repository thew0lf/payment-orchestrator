"use client";

import { useMutation } from "@tanstack/react-query";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";

type Answer = {
  text: string;
  citations: { id: string; title: string }[];
  proposals: { id: string; action: string; target: string; reason: string; state: string }[];
  tools_called: string[];
  records_read: string[];
  stopped: string;
};

/** Investigates and proposes; every proposal waits for a person (ADR 13). */
export function AssistantPanel({ mode, initialQuestion }: { mode: "fraud-case" | "operations"; initialQuestion: string }) {
  const [question, setQuestion] = useState(initialQuestion);
  const ask = useMutation({
    mutationFn: async (): Promise<Answer> => {
      const res = await fetch("/api/assistant", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ mode, question }) });
      const json = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error((json as { title?: string }).title ?? `The assistant answered ${res.status}`);
      return json as Answer;
    },
  });
  return (
    <Card>
      <CardHeader title="Assistant" sub="Reads with your permissions. Suggestions are proposals for you to approve." />
      <form
        className="space-y-2 px-4 py-3"
        onSubmit={(e) => {
          e.preventDefault();
          ask.mutate();
        }}
      >
        <textarea aria-label="Question for the assistant" value={question} onChange={(e) => setQuestion(e.target.value)} rows={2} maxLength={4000} className="w-full rounded-md border border-line px-3 py-2 text-sm" />
        <Button type="submit" disabled={ask.isPending || !question.trim()}>{ask.isPending ? "Working…" : "Ask"}</Button>
      </form>
      {ask.error ? <p role="alert" className="mx-4 mb-4 rounded-md bg-warn/10 px-3 py-2 text-sm text-warn">{ask.error.message}</p> : null}
      {ask.data ? (
        <div className="space-y-3 border-t border-line px-4 py-3 text-sm">
          <p className="whitespace-pre-wrap">{ask.data.text}</p>
          {ask.data.proposals.length ? (
            <div>
              <h3 className="text-xs font-semibold uppercase text-muted">Proposals awaiting approval</h3>
              <ul className="mt-1 space-y-1">
                {ask.data.proposals.map((p) => (
                  <li key={p.id} className="rounded-md bg-wash px-3 py-2"><span className="font-mono text-xs">{p.action}</span> on <span className="font-mono text-xs">{p.target}</span>: {p.reason}</li>
                ))}
              </ul>
            </div>
          ) : null}
          {ask.data.citations.length ? <p className="text-xs text-muted">Sources: {ask.data.citations.map((c) => c.title).join("; ")}</p> : null}
          {ask.data.records_read.length ? <p className="text-xs text-muted">Records read: <span className="font-mono">{ask.data.records_read.join(", ")}</span></p> : null}
        </div>
      ) : null}
    </Card>
  );
}
