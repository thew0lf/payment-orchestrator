import { cn } from "@/lib/utils";

const TONES = {
  ok: "bg-ok/10 text-ok ring-ok/20",
  warn: "bg-warn/10 text-warn ring-warn/25",
  bad: "bg-bad/10 text-bad ring-bad/20",
  info: "bg-blue/10 text-blue ring-blue/20",
  muted: "bg-wash text-muted ring-line",
} as const;

export type Tone = keyof typeof TONES;

export function Badge({ tone = "muted", className, children }: { tone?: Tone; className?: string; children: React.ReactNode }) {
  return <span className={cn("inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset", TONES[tone], className)}>{children}</span>;
}

const STATE_TONE: Record<string, Tone> = {
  captured: "ok", settled: "ok", paid: "ok", delivered: "ok", closed: "ok", approved: "ok", succeeded: "ok", cleared: "ok", routed: "ok",
  authorized: "info", pending: "info", in_transit: "info", submitted: "info", authorizing: "info", processing: "info", half_open: "warn",
  requires_action: "warn", risk_review: "warn", partially_refunded: "warn", review: "warn", step_up: "warn", delayed: "warn", retry_later: "warn",
  declined: "bad", failed: "bad", returned: "bad", open: "bad", decline: "bad", exhausted: "bad", unknown: "bad",
  refunded: "muted", voided: "muted", canceled: "muted", created: "muted", approve: "ok",
};

export function StateBadge({ value }: { value?: string | null }) {
  if (!value) return null;
  return <Badge tone={STATE_TONE[value] ?? "muted"}>{value.replaceAll("_", " ")}</Badge>;
}
