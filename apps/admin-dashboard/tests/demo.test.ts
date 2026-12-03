import { beforeEach, describe, expect, it } from "vitest";

import { handle, resetDemo, store } from "@/lib/server/demo";

const H = (h: Record<string, string> = {}) => new Headers(h);
const Q = (q: Record<string, string> = {}) => new URLSearchParams(q);
const rid = () => crypto.randomUUID();
const get = (path: string, q: Record<string, string> = {}) => handle("GET", path, Q(q), null, "usr_ops", H());
const post = (path: string, requestId: string, body: Record<string, unknown> = {}, h: Record<string, string> = {}, who = "usr_ops") =>
  handle("POST", path, Q({ requestId }), body, who, H(h));
const first = (state: string) => store().payments.find((p) => p.state === state)!;

describe("demo backend", () => {
  beforeEach(() => resetDemo());

  it("is deterministic", () => {
    const a = JSON.stringify(store().payments.slice(0, 5));
    resetDemo();
    expect(JSON.stringify(store().payments.slice(0, 5))).toBe(a);
  });

  it("pages with tokens bound to the query", () => {
    const one = get("payments", { pageSize: "10" }) as { body: { payments: unknown[]; nextPageToken: string } };
    expect(one.body.payments).toHaveLength(10);
    const two = get("payments", { pageSize: "10", pageToken: one.body.nextPageToken });
    expect(two.status).toBe(200);
    const swapped = get("payments", { pageSize: "10", pageToken: one.body.nextPageToken, filter: 'state eq "captured"' });
    expect(swapped.status).toBe(400);
  });

  it("rejects a bad filter as a problem", () => {
    expect(get("payments", { filter: 'customerSecret eq "x"' }).status).toBe(400);
  });

  it("captures once and replays the same requestId", () => {
    const p = first("authorized");
    const id = rid();
    const a = post(`payments/${p.id}:capture`, id);
    expect(a.status).toBe(200);
    expect(store().payments.find((x) => x.id === p.id)!.state).toBe("captured");
    const b = post(`payments/${p.id}:capture`, id);
    expect(b.status).toBe(200);
    expect(b.headers?.["idempotency-replayed"]).toBe("true");
  });

  it("returns 422 when a requestId is reused with a different body", () => {
    const p = first("captured");
    const id = rid();
    expect(post(`payments/${p.id}:refund`, id, { amount: { amountMinor: 100, currency: "USD" } }).status).toBe(201);
    expect(post(`payments/${p.id}:refund`, id, { amount: { amountMinor: 200, currency: "USD" } }).status).toBe(422);
  });

  it("scopes receipts to the caller", () => {
    const p = first("authorized");
    const id = rid();
    expect(post(`payments/${p.id}:capture`, id).status).toBe(200);
    expect(post(`payments/${p.id}:capture`, id, {}, {}, "usr_other").status).toBe(409);
  });

  it("enforces state transitions with 409 and lists allowed states", () => {
    const p = first("declined");
    const res = post(`payments/${p.id}:capture`, rid()) as { status: number; body: { state: { allowed: string[] } } };
    expect(res.status).toBe(409);
    expect(res.body.state.allowed).toEqual(["authorized"]);
  });

  it("enforces If-Match with 412", () => {
    const p = first("authorized");
    expect(post(`payments/${p.id}:void`, rid(), {}, { "if-match": '"v999"' }).status).toBe(412);
    expect(post(`payments/${p.id}:void`, rid(), {}, { "if-match": p.etag ?? '"v1"' }).status).toBe(200);
  });

  it("requires a v4 UUID requestId", () => {
    const p = first("authorized");
    expect(handle("POST", `payments/${p.id}:capture`, Q(), {}, "usr_ops", H()).status).toBe(400);
    expect(post(`payments/${p.id}:capture`, "not-a-uuid").status).toBe(400);
  });

  it("caps refunds at the refundable amount", () => {
    const p = first("captured");
    expect(post(`payments/${p.id}:refund`, rid(), { amount: { amountMinor: p.amount.amountMinor + 1, currency: "USD" } }).status).toBe(422);
    expect(post(`payments/${p.id}:refund`, rid()).status).toBe(201);
    expect(store().payments.find((x) => x.id === p.id)!.state).toBe("refunded");
  });

  it("promotes a rule only with a second person, and refuses an invalid tree", () => {
    const bad = post("rules", rid(), { kind: "risk", name: "x", effect: "decline", when: { op: "all", children: [] } }, {}, "usr_risk");
    expect(bad.status).toBe(422);
    const made = post("rules", rid(), { kind: "risk", name: "Large", effect: "review", when: { op: "all", children: [{ field: "amount_usd", op: "is_over", value: 900 }] } }, {}, "usr_risk");
    expect(made.status).toBe(201);
    const id = (made.body as { id: string }).id;
    expect(post(`rules/${id}:requestPromotion`, rid(), {}, {}, "usr_risk").status).toBe(200);
    expect(post(`rules/${id}:approvePromotion`, rid(), {}, {}, "usr_risk").status).toBe(403);
    const ok = post(`rules/${id}:approvePromotion`, rid(), {}, {}, "usr_risk_2");
    expect(ok.status).toBe(200);
    expect((ok.body as { lifecycle: string; version: number }).lifecycle).toBe("shadow");
    expect(post(`rules/${id}:approvePromotion`, rid(), {}, {}, "usr_risk_2").status).toBe(409);
  });

  it("closes a review case once, moves its payment and labels it", () => {
    const open = get("cases", { filter: 'status eq "open"' }).body as { cases: { id: string; kind: string; subjectId: string; etag: string }[] };
    const review = open.cases.find((c) => c.kind === "review")!;
    expect(store().payments.find((p) => p.id === review.subjectId)!.state).toBe("risk_review");
    expect(post(`cases/${review.id}:decide`, rid(), { decision: "dismiss" }, {}, "usr_risk").status).toBe(400);
    expect(post(`cases/${review.id}:decide`, rid(), { decision: "approve" }, { "if-match": '"stale"' }, "usr_risk").status).toBe(412);
    const id = rid();
    const ok = post(`cases/${review.id}:decide`, id, { decision: "decline", note: "stolen card" }, { "if-match": review.etag }, "usr_risk");
    expect(ok.status).toBe(200);
    expect(ok.body).toMatchObject({ status: "closed", decision: "decline", label: "fraud", decidedBy: "usr_risk" });
    expect(store().payments.find((p) => p.id === review.subjectId)!.state).toBe("declined");
    expect(post(`cases/${review.id}:decide`, id, { decision: "decline", note: "stolen card" }, {}, "usr_risk").headers?.["idempotency-replayed"]).toBe("true");
    expect(post(`cases/${review.id}:decide`, rid(), { decision: "approve" }, {}, "usr_risk").status).toBe(409);
    const refused = rid();
    expect(post(`cases/${review.id}:decide`, refused, { decision: "dismiss" }, {}, "usr_risk").status).toBe(409);
    expect(post(`cases/${review.id}:decide`, refused, { decision: "approve" }, {}, "usr_risk").status).toBe(422);
  });

  it("closes an alert about something other than a payment without a label", () => {
    const alert = (get("cases").body as { cases: { id: string; kind: string; subjectType: string }[] }).cases.find((c) => c.kind === "alert" && c.subjectType !== "payment")!;
    const res = post(`cases/${alert.id}:decide`, rid(), { decision: "dismiss" }, {}, "usr_risk");
    expect(res.status).toBe(200);
    expect((res.body as { label?: string }).label).toBeUndefined();
  });

  it("rotates a credential once per requestId", () => {
    const a = store().accounts[0]!;
    const r = rid();
    expect(post(`merchantAccounts/${a.id}:rotateCredential`, rid()).status).toBe(422);
    const one = post(`merchantAccounts/${a.id}:rotateCredential`, r, { credentialRef: "secret://x/v2" });
    const again = post(`merchantAccounts/${a.id}:rotateCredential`, r, { credentialRef: "secret://x/v2" });
    expect(one.status).toBe(200);
    expect(again.headers?.["idempotency-replayed"]).toBe("true");
  });
});
