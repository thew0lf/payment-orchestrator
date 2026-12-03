import { describe, expect, it } from "vitest";

import { authorize, PASS_QUERY } from "@/lib/server/bff";
import { PERSONAS, type Session } from "@/lib/server/session";

const as = (role: keyof typeof PERSONAS): Session => ({ ...PERSONAS[role]!, exp: Date.now() / 1000 + 600 });

describe("BFF allow list", () => {
  it("returns 404 for any route not on the list, signed in or not", () => {
    expect(authorize(as("ops"), "GET", "customers")).toEqual({ ok: false, status: 404 });
    expect(authorize(null, "DELETE", "payments/pay_1")).toEqual({ ok: false, status: 404 });
    expect(authorize(as("ops"), "POST", "payments")).toEqual({ ok: false, status: 404 });
    expect(authorize(as("ops"), "GET", "payments/../admin")).toEqual({ ok: false, status: 404 });
  });

  it("returns 401 without a session", () => {
    expect(authorize(null, "GET", "payments")).toEqual({ ok: false, status: 401 });
  });

  it("applies role permissions", () => {
    expect(authorize(as("viewer"), "GET", "payments").ok).toBe(true);
    expect(authorize(as("viewer"), "POST", "payments/pay_1:capture")).toEqual({ ok: false, status: 403 });
    expect(authorize(as("finance"), "POST", "payments/pay_1:refund")).toEqual({ ok: false, status: 403 });
    expect(authorize(as("ops"), "POST", "payments/pay_1:refund").ok).toBe(true);
    expect(authorize(as("viewer"), "GET", "payouts")).toEqual({ ok: false, status: 403 });
    expect(authorize(as("finance"), "GET", "payouts").ok).toBe(true);
    expect(authorize(as("risk"), "GET", "routingDecisions").ok).toBe(true);
    expect(authorize(as("finance"), "GET", "webhookDeliveries")).toEqual({ ok: false, status: 403 });
    expect(authorize(as("risk"), "POST", "cases/case_1:decide").ok).toBe(true);
    expect(authorize(as("ops"), "GET", "cases").ok).toBe(true);
    expect(authorize(as("ops"), "POST", "cases/case_1:decide")).toEqual({ ok: false, status: 403 });
    expect(authorize(as("viewer"), "GET", "cases")).toEqual({ ok: false, status: 403 });
  });

  it("passes only known query parameters", () => {
    expect(PASS_QUERY.has("filter")).toBe(true);
    expect(PASS_QUERY.has("tenantId")).toBe(false);
  });
});
