/**
 * Demo backend: answers the subset of the public API the dashboard uses, from deterministic data,
 * with the same conventions as the real cores (plural envelope keys, SCIM filter, opaque page
 * tokens, requestId replay, RFC 9457 problems, state transitions). It lets the dashboard run with
 * no core, and it is what the Playwright suite drives. It is never used when CORE_BASE_URL is set.
 */
import type { components } from "@/lib/api/schema";
import { validate } from "../rule-filter";
import { evaluate, FilterError, parse } from "./filter";

type S = components["schemas"];
type Payment = S["Payment"];
type Attempt = S["PaymentAttempt"];
type Refund = S["Refund"];
type MerchantAccount = S["MerchantAccount"];
type Decision = S["RoutingDecision"];
type Payout = S["Payout"];
type Endpoint = S["WebhookEndpoint"];
type Delivery = S["WebhookDelivery"];
type Rule = S["Rule"];
type AlertGroup = S["AlertGroup"];
type Event = S["Event"];
type Case = S["Case"];

export type DemoResponse = { status: number; body: unknown; headers?: Record<string, string> };

// deterministic data

function rng(seed: number) {
  let s = seed >>> 0;
  return () => ((s = (s * 1664525 + 1013904223) >>> 0) / 2 ** 32);
}

const BASE = Date.UTC(2026, 10, 12, 15, 0, 0);
const iso = (ms: number) => new Date(ms).toISOString();
const id = (p: string, n: number) => `${p}_${n.toString(36).padStart(6, "0")}`;

const PROCESSORS = ["proc_atlas", "proc_beacon", "proc_cobalt"] as const;

function buildAccounts(): MerchantAccount[] {
  const r = rng(7);
  const names = ["Atlas US 1", "Atlas US 2", "Beacon Main", "Beacon Intl", "Cobalt Rebill", "Cobalt Failover"];
  return names.map((name, i) => {
    const daily = [250_000_00, 250_000_00, 400_000_00, 150_000_00, 300_000_00, 100_000_00][i]!;
    const used = Math.round(daily * [0.42, 0.71, 0.55, 0.83, 0.37, 0.12][i]!);
    return {
      id: id("ma", 100 + i),
      processorId: PROCESSORS[Math.floor(i / 2)]!,
      displayName: name,
      acquirerGroup: ["acq_north", "acq_north", "acq_west", "acq_west", "acq_east", "acq_south"][i],
      currencies: i === 3 ? ["USD", "EUR", "GBP"] : ["USD"],
      enabled: i !== 5 || true,
      enabledBrands: i === 4 ? ["visa", "mastercard"] : ["visa", "mastercard", "amex", "discover"],
      caps: { daily, monthly: daily * 25, rebillDaily: Math.round(daily * 0.6), trialDaily: Math.round(daily * 0.1), internationalPercent: i === 3 ? 60 : 15 },
      credential: { rotatedAt: iso(BASE - (30 + i * 9) * 86_400_000), rotatedBy: "usr_ops" },
      health: {
        circuit: i === 3 ? "half_open" : "closed",
        approvalRate: Math.round((0.84 + r() * 0.1 - (i === 3 ? 0.12 : 0)) * 1000) / 1000,
        utilization: [{ cap: "daily", limit: daily, used }, { cap: "monthly", limit: daily * 25, used: used * 17 }],
      },
      createdAt: iso(BASE - (200 - i * 20) * 86_400_000),
    };
  });
}

const DECLINES: S["Decline"][] = [
  { category: "soft", code: "insufficient_funds", advice: "retry_later", rawCode: "51" },
  { category: "soft", code: "do_not_honor", advice: "cascade", rawCode: "05" },
  { category: "hard", code: "lost_or_stolen", advice: "do_not_retry", rawCode: "43" },
  { category: "soft", code: "issuer_unavailable", advice: "cascade", rawCode: "91" },
];

function buildPayments(accounts: MerchantAccount[]) {
  const r = rng(42);
  const payments: Payment[] = [];
  const attempts = new Map<string, Attempt[]>();
  const decisions: Decision[] = [];
  const refunds = new Map<string, Refund[]>();
  for (let n = 0; n < 140; n++) {
    const created = BASE - Math.floor(r() * 6 * 86_400_000);
    const amount = Math.round(500 + r() ** 2 * 60_000);
    const roll = r();
    const state: Payment["state"] =
      roll < 0.62 ? "captured" : roll < 0.7 ? "authorized" : roll < 0.8 ? "declined" : roll < 0.85 ? "refunded" : roll < 0.88 ? "partially_refunded" : roll < 0.91 ? "pending" : roll < 0.93 ? "voided" : roll < 0.95 ? "requires_action" : roll < 0.975 ? "unknown" : "failed";
    const pid = id("pay", 5000 + n);
    const method = r() < 0.86 ? "card" : r() < 0.6 ? "ach_debit" : r() < 0.5 ? "apple_pay" : "google_pay";
    // One plan per payment: a primary account plus a cascade that skips the primary's acquirer group.
    // Hops walk the plan in order; a hop only cascades after a soft decline that advises it.
    const primary = accounts[Math.floor(r() * accounts.length)]!;
    const groups = new Set([primary.acquirerGroup]);
    const cascade = accounts
      .filter((a) => a.enabled && a.acquirerGroup !== primary.acquirerGroup)
      .sort(() => r() - 0.5)
      .filter((a) => (groups.has(a.acquirerGroup) ? false : (groups.add(a.acquirerGroup), true)))
      .slice(0, 2);
    const plan = [primary, ...cascade];
    const hops = state === "declined" ? 1 + Math.floor(r() * plan.length) : r() < 0.12 && plan.length > 1 ? 2 : 1;
    const configName = r() < 0.7 ? "default" : "rebill-pool";
    const rule = configName === "rebill-pool" ? "rebill-continuity" : undefined;
    const decision: Decision = {
      id: id("rd", 9000 + n),
      paymentId: pid,
      decision: "routed",
      selectedMerchantAccountId: primary.id,
      cascade: cascade.map((a) => a.id),
      configName,
      configVersion: 4,
      selectedByRule: rule,
      reasons: [`weight ${[400, 300, 200][n % 3]} of 1000`, `daily cap ${20 + (n % 60)}% used`, hops === 1 && r() < 0.3 ? "sticky window hit" : "sticky window miss"],
      createdAt: iso(created),
    };
    decisions.push(decision);
    const tried: Attempt[] = [];
    let last: MerchantAccount = primary;
    for (let h = 0; h < hops; h++) {
      last = plan[h]!;
      const finalHop = h === hops - 1;
      const declined = !finalHop || state === "declined";
      // A non-final hop must be a soft decline that advises a cascade. A declined payment that stops
      // early stopped because the last decline said not to go on.
      const decline = !declined
        ? undefined
        : !finalHop
          ? DECLINES[r() < 0.5 ? 1 : 3]!
          : hops < plan.length
            ? DECLINES[r() < 0.5 ? 0 : 2]!
            : DECLINES[Math.floor(r() * 4)]!;
      tried.push({
        attemptNumber: h + 1,
        cascadeHop: h,
        merchantAccountId: last.id,
        processorId: last.processorId,
        outcome: state === "unknown" && finalHop ? "unknown" : declined ? "declined" : state === "pending" ? "pending" : state === "requires_action" ? "action_required" : "approved",
        decline,
        routingDecisionId: decision.id,
        configSnapshot: { configName, configVersion: 4, selectedByRule: h > 0 ? "cascade" : rule },
        processorLatencyMs: Math.round(180 + r() * 600),
        createdAt: iso(created + h * 1200),
      });
    }
    attempts.set(pid, tried);
    const captured = ["captured", "refunded", "partially_refunded"].includes(state);
    const refundedAmt = state === "refunded" ? amount : state === "partially_refunded" ? Math.round(amount / 3) : 0;
    const score = Math.min(Math.round(r() ** 3 * 1000) / 1000, state === "declined" ? 1 : 0.84);
    payments.push({
      id: pid,
      etag: `"v1"`,
      state,
      amount: { amountMinor: amount, currency: "USD" },
      amountCaptured: { amountMinor: captured ? amount : 0, currency: "USD" },
      amountRefunded: { amountMinor: refundedAmt, currency: "USD" },
      customerId: id("cus", 300 + Math.floor(r() * 60)),
      paymentMethodId: id("pm", 700 + n),
      paymentMethodType: method as Payment["paymentMethodType"],
      merchantAccountId: last.id,
      processorId: last.processorId,
      processorTransactionId: state === "failed" ? undefined : `ptx_${(n * 7919).toString(16)}`,
      decline: state === "declined" ? tried[tried.length - 1]!.decline : undefined,
      nextAction: state === "requires_action" ? { kind: "three_ds_challenge" } : undefined,
      settlement: captured
        ? { rail: method === "ach_debit" ? "ach_standard" : "card", expectedSettlementAt: iso(created + 2 * 86_400_000), settledAt: created + 2 * 86_400_000 < BASE ? iso(created + 2 * 86_400_000 + 3_600_000) : undefined, status: created + 2 * 86_400_000 < BASE ? "settled" : "pending" }
        : undefined,
      risk: {
        decision: score > 0.85 ? "decline" : score > 0.55 ? "step_up" : score > 0.35 ? "review" : "approve", score, modelVersion: "risk-2026.12.1",
        contributions: [
          { feature: "log_amount_usd", weight: +(score * 1.4 - 0.3).toFixed(3) },
          { feature: "velocity_card_1h", weight: +(score * 0.9 - 0.2).toFixed(3) },
          { feature: "country_mismatch", weight: +(score * 0.6 - 0.15).toFixed(3) },
        ],
      },
      reference: `ord-${20000 + n}`,
      createdAt: iso(created),
      updatedAt: iso(created + hops * 1200),
    });
    if (refundedAmt) {
      refunds.set(pid, [{ id: id("re", 800 + n), paymentId: pid, amount: { amountMinor: refundedAmt, currency: "USD" }, state: "succeeded", reason: "customer request", createdAt: iso(created + 86_400_000) }]);
    }
  }
  payments.sort((a, b) => b.createdAt.localeCompare(a.createdAt));
  return { payments, attempts, decisions, refunds };
}

function buildPayouts(): Payout[] {
  const r = rng(99);
  return Array.from({ length: 36 }, (_, n): Payout => {
    const created = BASE - Math.floor(r() * 5 * 86_400_000);
    const speed = (["standard", "same_day", "instant"] as const)[Math.floor(r() * 3)]!;
    const rail = speed === "standard" ? "ach_standard" : speed === "same_day" ? "ach_same_day" : r() < 0.5 ? "rtp" : "fednow";
    const days = speed === "standard" ? 1 : 0;
    const arrived = created + days * 86_400_000 + (speed === "instant" ? 20_000 : 6 * 3_600_000) < BASE;
    const state: Payout["state"] = r() < 0.05 ? "returned" : arrived ? "paid" : "in_transit";
    const amount = Math.round(5_000 + r() * 400_000);
    return {
      id: id("po", 400 + n),
      payeeId: id("pye", 50 + Math.floor(r() * 12)),
      destinationId: id("dst", 60 + n),
      batchId: speed === "standard" && r() < 0.5 ? id("pob", 7) : undefined,
      amount: { amountMinor: amount, currency: "USD" },
      fee: { amountMinor: speed === "instant" ? 150 : speed === "same_day" ? 50 : 0, currency: "USD" },
      feeBearer: r() < 0.3 ? ("payee" as const) : ("tenant" as const),
      speed,
      rail: rail as Payout["rail"],
      providerId: r() < 0.5 ? "payout_north" : "payout_east",
      state,
      settlement: { rail: rail as S["Rail"], expectedSettlementAt: iso(created + days * 86_400_000 + (speed === "instant" ? 20_000 : 6 * 3_600_000)), settledAt: arrived ? iso(created + days * 86_400_000 + 7 * 3_600_000) : undefined, status: state === "returned" ? "returned" : arrived ? "settled" : "submitted" },
      remittance: r() < 0.4 ? { invoices: [{ invoiceNumber: `INV-${3000 + n}`, amount: { amountMinor: amount, currency: "USD" } }] } : undefined,
      traceNumber: rail.startsWith("ach") ? `0910000${(1000000 + n * 37).toString()}` : undefined,
      createdAt: iso(created),
    };
  }).sort((a, b) => b.createdAt.localeCompare(a.createdAt));
}

function buildWebhooks(): { endpoints: Endpoint[]; deliveries: Delivery[] } {
  const endpoints: Endpoint[] = [
    { id: "we_000001", url: "https://hooks.tenant.example/payments", eventTypes: ["payment.*", "refund.*", "dispute.*"], enabled: true, apiVersion: "v1", health: { consecutiveFailures: 0, lastSuccessAt: iso(BASE - 60_000) }, createdAt: iso(BASE - 90 * 86_400_000) },
    { id: "we_000002", url: "https://erp.tenant.example/webhooks/payouts", eventTypes: ["payout.*", "settlement.*"], enabled: true, apiVersion: "v1", health: { consecutiveFailures: 4, lastSuccessAt: iso(BASE - 3 * 3_600_000) }, createdAt: iso(BASE - 40 * 86_400_000) },
  ];
  const r = rng(5);
  const types = ["payment.captured", "payment.declined", "refund.succeeded", "payout.arrived", "settlement.confirmed", "settlement.delayed"];
  const deliveries: Delivery[] = Array.from({ length: 40 }, (_, n) => {
    const ep = n % 3 === 0 ? endpoints[1]! : endpoints[0]!;
    const failing = ep.id === "we_000002" && n < 12;
    const at = BASE - n * 7 * 60_000;
    return {
      id: id("wd", 1000 + n),
      endpointId: ep.id,
      eventId: id("evt", 50_000 + n),
      eventType: types[Math.floor(r() * types.length)]!,
      state: failing ? (n < 3 ? "failed" : "pending") : "delivered",
      attempts: failing
        ? [{ attemptedAt: iso(at), statusCode: 503, durationMs: 10_000, error: "timeout after 10s" }, { attemptedAt: iso(at + 60_000), statusCode: 503, durationMs: 412 }]
        : [{ attemptedAt: iso(at), statusCode: 200, durationMs: Math.round(40 + r() * 200) }],
      nextAttemptAt: failing ? iso(at + 30 * 60_000) : undefined,
      createdAt: iso(at),
    };
  });
  return { endpoints, deliveries };
}

function buildRules(): Rule[] {
  const at = new Date(Date.now() - 20 * 86_400_000).toISOString();
  const rule = (id: string, kind: Rule["kind"], name: string, when: Rule["when"], effect: string, lifecycle: Rule["lifecycle"], version: number, fired: number, disputed: number): Rule => ({
    id, kind, name, when, effect, lifecycle, version, scope: { level: "tenant", id: "ten_demo" }, createdBy: "usr_risk", createdAt: at, etag: `"v${version}"`,
    shadow: lifecycle === "shadow" ? { fired24h: fired, laterDisputed: disputed } : undefined,
  });
  return [
    rule("rul_blocklist", "risk", "Blocklisted email", { op: "all", children: [{ field: "email_blocklisted", op: "is_true" }] }, "decline", "live", 1, 0, 0),
    rule("rul_velocity", "risk", "Card velocity", { op: "all", children: [{ field: "velocity_card_1h", op: "is_over", value: 5 }] }, "decline", "live", 1, 0, 0),
    rule("rul_crossborder", "risk", "Large cross-border first charge", { op: "all", children: [{ field: "attempt_kind", op: "is_any_of", values: ["initial", "trial"] }, { field: "amount_usd", op: "is_over", value: 500 }, { field: "country_mismatch", op: "is_true" }] }, "step_up", "live", 2, 0, 0),
    rule("rul_cardtesting", "risk", "Card testing on a BIN", { op: "all", children: [{ field: "velocity_bin_1m", op: "is_over", value: 10 }, { field: "amount_usd", op: "is_under", value: 5 }] }, "step_up", "shadow", 1, 213, 9),
    rule("rul_rebill", "routing", "Rebill continuity", { op: "all", children: [{ field: "attempt_kind", op: "equals", value: "rebill" }] }, "rebill-pool", "live", 1, 0, 0),
    rule("rul_international", "routing", "Non-US customers", { op: "all", children: [{ field: "customer_country", op: "is_any_of", values: ["GB", "IE", "FR", "DE", "NL", "ES", "IT"] }] }, "international", "live", 1, 0, 0),
    rule("rul_disputealert", "alert", "Dispute ratio early warning", { op: "all", children: [{ field: "dispute_ratio", op: "is_at_least", value: 0.0065 }] }, "alg_risk", "live", 1, 0, 0),
  ];
}

function buildAlerts(): { groups: AlertGroup[]; events: Event[] } {
  const at = (h: number) => new Date(Date.now() - h * 3_600_000).toISOString();
  const groups: AlertGroup[] = [
    { id: "alg_ops", name: "Payments operations", channels: [{ kind: "email", target: "payments-ops@example.com", severityMin: "warning" }, { kind: "pager", target: "pd:payments", severityMin: "critical" }], dependentRuleIds: [], createdAt: at(900), etag: '"v1"' },
    { id: "alg_risk", name: "Risk team", channels: [{ kind: "chat_webhook", target: "secret://chat/risk", severityMin: "info" }], dependentRuleIds: ["rul_disputealert"], createdAt: at(900), etag: '"v1"' },
  ];
  const fired = (i: number, rule: string, version: number, mode: string, subjectType: string, subjectId: string, h: number): Event => ({
    id: `evt_fire_${i}`, type: "rule.fired", schemaVersion: 1, aggregateType: "rule", aggregateId: rule, occurredAt: at(h),
    data: { rule_id: rule, rule_version: version, mode, scope_type: "tenant", scope_id: "ten_demo", subject_type: subjectType, subject_id: subjectId, effects: mode === "live" ? ["alert"] : [] } as unknown as Event["data"],
  });
  const events = [
    fired(1, "rul_disputealert", 1, "live", "merchant_account", "ma_atlas_1", 2),
    fired(2, "rul_cardtesting", 1, "shadow", "bin", "411111", 3),
    fired(3, "rul_cardtesting", 1, "shadow", "bin", "520000", 7),
    fired(4, "rul_velocity", 1, "live", "card", "fp_7d1c", 11),
  ];
  return { groups, events };
}

/** Two payments held for review and two live alerts, each an open case. */
function buildCases(payments: Payment[]): Case[] {
  const at = (h: number) => new Date(Date.now() - h * 3_600_000).toISOString();
  const held = payments.filter((p) => p.state === "authorized").slice(0, 2);
  const reviews: Case[] = held.map((p, i) => {
    p.state = "risk_review" as Payment["state"];
    p.risk = { ...p.risk, decision: "review" } as Payment["risk"];
    return {
      id: `case_rev${i + 1}`, etag: '"v1"', kind: "review", status: "open", subjectType: "payment", subjectId: p.id!,
      reasons: [i === 0 ? "Prepaid card on a trial signup" : "First charge over $500 with card country different from billing country"],
      risk: p.risk, openedAt: at(i + 1),
    };
  });
  const alerts: Case[] = [
    { id: "case_alr1", etag: '"v1"', kind: "alert", status: "open", subjectType: "merchant_account", subjectId: "ma_atlas_1", ruleId: "rul_disputealert", reasons: [], openedAt: at(2) },
    { id: "case_alr2", etag: '"v1"', kind: "alert", status: "open", subjectType: "card", subjectId: "fp_7d1c", ruleId: "rul_velocity", reasons: [], openedAt: at(11) },
  ];
  return [...reviews, ...alerts];
}

const CASE_DECISIONS: Record<string, string[]> = { review: ["approve", "decline"], alert: ["confirm_fraud", "dismiss"] };

function decideCase(s: Store, c: Case, body: Record<string, unknown>, principal: string): DemoResponse {
  if (c.status !== "open") return problem(409, "case-closed", "The case is already closed");
  const decision = String(body.decision ?? "");
  if (!CASE_DECISIONS[c.kind]!.includes(decision)) {
    return problem(400, "invalid-argument", `A ${c.kind} case takes ${CASE_DECISIONS[c.kind]!.join(" or ")}`, { errors: [{ field: "decision", code: "invalid", message: "not allowed for this case" }] });
  }
  const note = typeof body.note === "string" ? body.note : undefined;
  if ((note?.length ?? 0) > 2000) return problem(400, "invalid-argument", "note is at most 2000 characters");
  const label = c.subjectType === "payment" ? (decision === "approve" || decision === "dismiss" ? "good" : "fraud") : undefined;
  const now = new Date().toISOString();
  Object.assign(c, { status: "closed", decision, label, labelReportedAt: label ? now : undefined, note, decidedBy: principal, decidedAt: now, etag: '"v2"' });
  if (c.kind === "review") {
    const p = s.payments.find((x) => x.id === c.subjectId);
    if (p && (p.state as string) === "risk_review") p.state = decision === "approve" ? "captured" : "declined";
  }
  return { status: 200, body: c, headers: { etag: c.etag! } };
}

// store

class Store {
  accounts = buildAccounts();
  payments: Payment[];
  attempts: Map<string, Attempt[]>;
  decisions: Decision[];
  refunds: Map<string, Refund[]>;
  payouts = buildPayouts();
  endpoints: Endpoint[];
  deliveries: Delivery[];
  rules = buildRules();
  alerts = buildAlerts();
  cases: Case[];
  receipts = new Map<string, { fingerprint: string; status: number; resource: () => unknown }>();
  version = new Map<string, number>();

  constructor() {
    const p = buildPayments(this.accounts);
    this.payments = p.payments;
    this.attempts = p.attempts;
    this.decisions = p.decisions;
    this.refunds = p.refunds;
    this.cases = buildCases(this.payments);
    const w = buildWebhooks();
    this.endpoints = w.endpoints;
    this.deliveries = w.deliveries;
  }
}

const g = globalThis as unknown as { __payorchDemo?: Store };
export const store = (): Store => (g.__payorchDemo ??= new Store());
export const resetDemo = () => { g.__payorchDemo = new Store(); };

// protocol helpers

const problem = (status: number, slug: string, title: string, extra: Record<string, unknown> = {}): DemoResponse => ({
  status,
  body: { type: `urn:payorch:problem:${slug}`, title, status, ...extra },
  headers: { "content-type": "application/problem+json", "cache-control": "no-store" },
});

const FIELDS: Record<string, ReadonlySet<string>> = {
  payments: new Set(["state", "merchantAccountId", "processorId", "customerId", "paymentMethodType", "createdAt", "amount.amountMinor", "risk.decision", "reference"]),
  merchantAccounts: new Set(["processorId", "enabled", "health.circuit"]),
  routingDecisions: new Set(["merchantAccountId", "selectedMerchantAccountId", "configName", "decision", "paymentId", "createdAt"]),
  payouts: new Set(["state", "speed", "rail", "payeeId", "providerId", "batchId", "createdAt"]),
  webhookDeliveries: new Set(["state", "endpointId", "eventType"]),
};

function list<T>(collection: string, rows: T[], q: URLSearchParams): DemoResponse {
  let out = rows;
  const filter = q.get("filter");
  if (filter) {
    try {
      const node = parse(filter, FIELDS[collection] ?? new Set());
      out = out.filter((r) => evaluate(node, r));
    } catch (e) {
      if (e instanceof FilterError) return problem(400, "invalid-filter", "Invalid filter", { errors: [{ code: "syntax", message: e.message, field: "filter" }] });
      throw e;
    }
  }
  const size = Math.min(Math.max(Number(q.get("pageSize") ?? 50) || 50, 1), 200);
  const binding = `${collection}|${filter ?? ""}|${q.get("orderBy") ?? ""}`;
  let offset = 0;
  const token = q.get("pageToken");
  if (token) {
    try {
      const t = JSON.parse(Buffer.from(token, "base64url").toString()) as { o: number; b: string };
      if (t.b !== binding) throw new Error("binding");
      offset = t.o;
    } catch {
      return problem(400, "invalid-page-token", "Invalid page token");
    }
  }
  const page = out.slice(offset, offset + size);
  const next = offset + size < out.length ? Buffer.from(JSON.stringify({ o: offset + size, b: binding })).toString("base64url") : undefined;
  return { status: 200, body: { [collection]: page, nextPageToken: next, totalSize: out.length }, headers: { "cache-control": "private, no-store" } };
}

function bump(p: Payment, s: Store) {
  const v = (s.version.get(p.id) ?? 1) + 1;
  s.version.set(p.id, v);
  p.etag = `"v${v}"`;
  p.updatedAt = new Date().toISOString();
}

const TRANSITIONS: Record<string, Payment["state"][]> = {
  capture: ["authorized"],
  void: ["authorized"],
  refund: ["captured", "partially_refunded"],
};

function mutatePayment(s: Store, p: Payment, verb: string, body: Record<string, unknown>): DemoResponse {
  if (!TRANSITIONS[verb]?.includes(p.state)) {
    return problem(409, "invalid-state-transition", "The resource is not in a state that allows this action", { state: { current: p.state, allowed: TRANSITIONS[verb] } });
  }
  if (verb === "capture") {
    p.state = "captured";
    p.amountCaptured = p.amount;
    p.settlement = { rail: "card", expectedSettlementAt: new Date(Date.now() + 2 * 86_400_000).toISOString(), status: "pending" };
  } else if (verb === "void") {
    p.state = "voided";
  } else {
    const remaining = p.amount.amountMinor - (p.amountRefunded?.amountMinor ?? 0);
    const amt = (body.amount as S["Money"] | undefined)?.amountMinor ?? remaining;
    if (amt <= 0 || amt > remaining) return problem(422, "invalid-request", "Refund exceeds the refundable amount", { errors: [{ field: "amount", code: "out-of-range", message: `at most ${remaining}` }] });
    const refund: Refund = { id: `re_${Date.now().toString(36)}`, paymentId: p.id, amount: { amountMinor: amt, currency: p.amount.currency }, state: "pending", reason: (body.reason as string) ?? undefined, createdAt: new Date().toISOString() };
    s.refunds.set(p.id, [...(s.refunds.get(p.id) ?? []), refund]);
    p.amountRefunded = { amountMinor: (p.amountRefunded?.amountMinor ?? 0) + amt, currency: p.amount.currency };
    p.state = p.amountRefunded.amountMinor === p.amount.amountMinor ? "refunded" : "partially_refunded";
    bump(p, s);
    return { status: 201, body: refund, headers: { etag: p.etag! } };
  }
  bump(p, s);
  return { status: 200, body: p, headers: { etag: p.etag! } };
}

// Router

export function handle(method: string, path: string, q: URLSearchParams, body: Record<string, unknown> | null, principal: string, headers: Headers): DemoResponse {
  const s = store();
  const seg = path.replace(/^\/+/, "").split("/");
  const [col, rawId, sub] = seg;
  const [itemId, verb] = (rawId ?? "").split(":");
  const [colName, colVerb] = (col ?? "").split(":");

  if (method === "GET") {
    switch (colName) {
      case "payments":
        if (!rawId) return list("payments", s.payments, q);
        {
          const p = s.payments.find((x) => x.id === itemId);
          if (!p) return problem(404, "not-found", "Not found");
          if (sub === "attempts") return { status: 200, body: { attempts: s.attempts.get(p.id) ?? [], totalSize: (s.attempts.get(p.id) ?? []).length } };
          if (sub === "refunds") return { status: 200, body: { refunds: s.refunds.get(p.id) ?? [], totalSize: (s.refunds.get(p.id) ?? []).length } };
          return { status: 200, body: p, headers: { etag: p.etag ?? '"v1"' } };
        }
      case "merchantAccounts":
        if (!rawId) return list("merchantAccounts", s.accounts, q);
        return s.accounts.find((a) => a.id === itemId) ? { status: 200, body: s.accounts.find((a) => a.id === itemId) } : problem(404, "not-found", "Not found");
      case "routingDecisions":
        return list("routingDecisions", [...s.decisions].sort((a, b) => b.createdAt.localeCompare(a.createdAt)), q);
      case "payouts":
        if (!rawId) return list("payouts", s.payouts, q);
        return s.payouts.find((p) => p.id === itemId) ? { status: 200, body: s.payouts.find((p) => p.id === itemId) } : problem(404, "not-found", "Not found");
      case "webhookEndpoints":
        return { status: 200, body: { webhookEndpoints: s.endpoints, totalSize: s.endpoints.length } };
      case "webhookDeliveries":
        return list("webhookDeliveries", s.deliveries, q);
      case "bankingCalendar":
        if (colVerb === "next") return { status: 200, body: { days: calendar() } };
        break;
      case "rules":
        if (!rawId) return { status: 200, body: { rules: s.rules, totalSize: s.rules.length } };
        return s.rules.find((r) => r.id === itemId) ? { status: 200, body: s.rules.find((r) => r.id === itemId) } : problem(404, "not-found", "Not found");
      case "alertGroups":
        return { status: 200, body: { alertGroups: s.alerts.groups, totalSize: s.alerts.groups.length } };
      case "cases": {
        if (rawId) {
          const c = s.cases.find((x) => x.id === itemId);
          return c ? { status: 200, body: c, headers: { etag: c.etag ?? '"v1"' } } : problem(404, "not-found", "Not found");
        }
        const status = /status eq "(open|closed)"/.exec(q.get("filter") ?? "")?.[1];
        const rows = status ? s.cases.filter((c) => c.status === status) : s.cases;
        return { status: 200, body: { cases: rows, totalSize: rows.length } };
      }
      case "events": {
        const type = /^type eq "([a-z_.]+)"$/.exec(q.get("filter") ?? "")?.[1];
        const rows = type ? s.alerts.events.filter((e) => e.type === type) : s.alerts.events;
        return { status: 200, body: { events: rows, totalSize: rows.length } };
      }
    }
    return problem(404, "not-found", "Not found");
  }

  if (method === "POST" && colName === "payments" && itemId && verb && TRANSITIONS[verb]) {
    const requestId = q.get("requestId");
    if (!requestId) return problem(400, "request-id-required", "Request id required");
    if (!/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(requestId)) return problem(400, "invalid-request-id", "Invalid request id");
    const p = s.payments.find((x) => x.id === itemId);
    if (!p) return problem(404, "not-found", "Not found");
    const key = `${principal}|POST|${itemId}:${verb}|${requestId}`;
    const fingerprint = JSON.stringify(body ?? {});
    const prior = s.receipts.get(key);
    if (prior) {
      if (prior.fingerprint !== fingerprint) return problem(422, "request-id-reused", "Request id reused with a different request");
      return { status: prior.status, body: prior.resource(), headers: { "idempotency-replayed": "true", etag: p.etag ?? '"v1"' } };
    }
    const ifMatch = headers.get("if-match");
    if (ifMatch && ifMatch !== (p.etag ?? '"v1"')) return problem(412, "precondition-failed", "ETag does not match");
    const res = mutatePayment(s, p, verb, body ?? {});
    if (res.status < 300) {
      const created = res.body;
      s.receipts.set(key, { fingerprint, status: res.status, resource: () => (verb === "refund" ? created : s.payments.find((x) => x.id === itemId)) });
    }
    return res;
  }

  if (method === "POST" && colName === "cases" && itemId && verb === "decide") {
    const requestId = q.get("requestId");
    if (!requestId) return problem(400, "request-id-required", "Request id required");
    const c = s.cases.find((x) => x.id === itemId);
    if (!c) return problem(404, "not-found", "Not found");
    const key = `${principal}|POST|${path}|${requestId}`;
    const fingerprint = JSON.stringify(body ?? {});
    const prior = s.receipts.get(key);
    if (prior) {
      if (prior.fingerprint !== fingerprint) return problem(422, "request-id-reused", "Request id reused with a different request");
      return { status: prior.status, body: prior.resource(), headers: { "idempotency-replayed": "true" } };
    }
    const ifMatch = headers.get("if-match");
    if (ifMatch && ifMatch !== (c.etag ?? '"v1"')) return problem(412, "precondition-failed", "The case changed since it was read");
    const res = decideCase(s, c, body ?? {}, principal);
    // Like the core, a definite answer (success or 4xx) is kept under the requestId.
    if (res.status < 500) {
      const answer = res.status < 300 ? null : res.body;
      s.receipts.set(key, { fingerprint, status: res.status, resource: () => answer ?? c });
    }
    return res;
  }

  if (method === "POST" && (colName === "rules" || colName === "merchantAccounts")) {
    const requestId = q.get("requestId");
    if (!requestId) return problem(400, "request-id-required", "Request id required");
    const key = `${principal}|POST|${path}|${requestId}`;
    const fingerprint = JSON.stringify(body ?? {});
    const prior = s.receipts.get(key);
    if (prior) {
      if (prior.fingerprint !== fingerprint) return problem(422, "request-id-reused", "Request id reused with a different request");
      return { status: prior.status, body: prior.resource(), headers: { "idempotency-replayed": "true" } };
    }
    const res = colName === "rules" ? mutateRule(s, itemId ?? "", verb, body ?? {}, principal) : rotateCredential(s, itemId ?? "", verb, body ?? {}, principal);
    if (res.status < 300) {
      const out = res.body;
      s.receipts.set(key, { fingerprint, status: res.status, resource: () => out });
    }
    return res;
  }

  return problem(405, "invalid-request", "Not supported by the demo backend");
}

function mutateRule(s: Store, id: string, verb: string | undefined, body: Record<string, unknown>, principal: string): DemoResponse {
  if (!id) {
    const input = body as Partial<Rule>;
    try {
      validate(input.when);
    } catch (e) {
      return problem(422, "invalid-request", "The condition tree is not valid", { errors: [{ field: "when", code: "invalid", message: (e as Error).message }] });
    }
    if (!input.name || !input.effect || !["routing", "risk", "alert"].includes(String(input.kind))) return problem(422, "invalid-request", "kind, name and effect are required");
    const rule: Rule = { id: `rul_${Date.now().toString(36)}`, kind: input.kind!, name: input.name, when: input.when!, effect: input.effect, scope: { level: "tenant", id: "ten_demo" }, lifecycle: "draft", version: 1, createdBy: principal, createdAt: new Date().toISOString(), etag: '"v1"' };
    s.rules.unshift(rule);
    return { status: 201, body: rule };
  }
  const r = s.rules.find((x) => x.id === id);
  if (!r) return problem(404, "not-found", "Not found");
  const next = r.lifecycle === "draft" ? "shadow" : r.lifecycle === "shadow" ? "live" : undefined;
  if (verb === "requestPromotion") {
    if (!next) return problem(409, "invalid-state-transition", "The rule cannot move further", { state: { current: r.lifecycle, allowed: ["draft", "shadow"] } });
    if (r.promotion?.requestedBy && !r.promotion.approvedBy) return problem(409, "promotion-pending", "A promotion is already waiting for approval");
    r.promotion = { to: next, requestedBy: principal, requestedAt: new Date().toISOString() };
    return { status: 200, body: r };
  }
  if (verb === "approvePromotion") {
    if (!r.promotion || r.promotion.approvedBy) return problem(409, "no-pending-promotion", "No promotion is waiting for approval");
    if (r.promotion.requestedBy === principal) return problem(403, "two-person-rule", "The person who requested a promotion cannot approve it");
    r.lifecycle = r.promotion.to!;
    r.promotion = { ...r.promotion, approvedBy: principal, approvedAt: new Date().toISOString() };
    r.version += 1;
    r.etag = `"v${r.version}"`;
    return { status: 200, body: r };
  }
  return problem(404, "not-found", "Not found");
}

function rotateCredential(s: Store, id: string, verb: string | undefined, body: Record<string, unknown>, principal: string): DemoResponse {
  const a = s.accounts.find((x) => x.id === id);
  if (!a || verb !== "rotateCredential") return problem(404, "not-found", "Not found");
  if (typeof body.credentialRef !== "string" || !body.credentialRef.trim()) return problem(422, "invalid-request", "credentialRef is required", { errors: [{ field: "credentialRef", code: "required", message: "a secrets reference" }] });
  a.credential = { rotatedAt: new Date().toISOString(), rotatedBy: principal };
  return { status: 200, body: a };
}

function calendar(): S["BankingDay"][] {
  const now = new Date();
  const day = (d: number) => new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() + d)).toISOString().slice(0, 10);
  const at = (d: number, h: number, m: number) => new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() + d, h, m)).toISOString();
  return [
    { rail: "ach_same_day", submitBy: at(0, 19, 45), settlesOn: day(0), isBankingDay: true },
    { rail: "ach_standard", submitBy: at(0, 22, 15), settlesOn: day(1), clearsOn: day(3), isBankingDay: true },
    { rail: "rtp", submitBy: at(0, 23, 59), settlesOn: day(0), isBankingDay: true },
    { rail: "fednow", submitBy: at(0, 23, 59), settlesOn: day(0), isBankingDay: true },
    { rail: "wire", submitBy: at(0, 22, 0), settlesOn: day(0), isBankingDay: true },
    { rail: "card", submitBy: at(0, 23, 0), settlesOn: day(2), isBankingDay: true },
  ];
}
