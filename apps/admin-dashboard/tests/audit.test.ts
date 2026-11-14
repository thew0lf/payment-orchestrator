import { describe, expect, it } from "vitest";

import { outcome, record, route } from "@/lib/server/audit";

describe("console audit records", () => {
  it("groups actions by route and keeps the resource id apart", () => {
    expect(route(["payments", "pay_7k2mQ:refund"])).toEqual({ route: "payments/{id}:refund", resource: "pay_7k2mQ" });
    expect(route(["payments", "pay_1", "attempts"])).toEqual({ route: "payments/{id}/attempts", resource: "pay_1" });
    expect(route(["payments"])).toEqual({ route: "payments", resource: undefined });
  });

  it("classifies outcomes for PCI 10.2.1.4", () => {
    expect([outcome(200), outcome(401), outcome(403), outcome(409), outcome(502)]).toEqual(["success", "denied", "denied", "failure", "failure"]);
  });

  it("writes one JSON line with who, what, when, where and outcome, and nothing else", () => {
    const lines: string[] = [];
    record({ actor: "usr_ops", tenantId: "ten_demo", role: "ops", action: "POST /payments/{id}:refund", resource: "pay_1", status: 403, source: "203.0.113.9" }, (l) => lines.push(l));
    const r = JSON.parse(lines[0] ?? "{}");
    expect(Object.keys(r).sort()).toEqual(["action", "actor", "actor_type", "event", "outcome", "resource", "role", "source", "status", "tenant_id", "time"]);
    expect(r).toMatchObject({ event: "console.audit", actor: "usr_ops", outcome: "denied", resource: "pay_1" });
  });
});
