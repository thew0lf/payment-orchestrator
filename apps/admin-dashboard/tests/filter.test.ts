import { describe, expect, it } from "vitest";

import { evaluate, FilterError, parse } from "@/lib/server/filter";

const F = new Set(["state", "amount.amountMinor", "risk.decision", "reference"]);
const row = { state: "captured", amount: { amountMinor: 12_500 }, risk: { decision: "approve" }, reference: "order-77" };

describe("filter", () => {
  it.each([
    ['state eq "captured"', true],
    ['state ne "captured"', false],
    ["amount.amountMinor gt 10000", true],
    ["amount.amountMinor le 10000", false],
    ['state eq "captured" and risk.decision eq "approve"', true],
    ['state eq "voided" or (amount.amountMinor ge 12500 and not (risk.decision eq "decline"))', true],
    ["reference pr", true],
  ])("%s", (src, expected) => {
    expect(evaluate(parse(src, F), row)).toBe(expected);
  });

  it("rejects unknown and hidden fields with the same message", () => {
    const unknown = () => parse('nope eq "x"', F);
    const hidden = () => parse('customerId eq "x"', F);
    expect(unknown).toThrow(FilterError);
    let a = "", b = "";
    try { unknown(); } catch (e) { a = (e as Error).message.replace(/nope/g, "X"); }
    try { hidden(); } catch (e) { b = (e as Error).message.replace(/customerId/g, "X"); }
    expect(a).toBe(b);
  });

  it("bounds size and complexity", () => {
    expect(() => parse("x".repeat(2001), F)).toThrow(FilterError);
    const big = Array.from({ length: 80 }, () => 'state eq "a"').join(" or ");
    expect(() => parse(big, F)).toThrow(FilterError);
  });

  it("rejects co, sw and ew, which the contract leaves to :search", () => {
    for (const op of ["co", "sw", "ew"]) expect(() => parse(`reference ${op} "x"`, F)).toThrow(FilterError);
  });

  it("rejects syntax errors", () => {
    expect(() => parse('state eq "unterminated', F)).toThrow(FilterError);
    expect(() => parse("state eq", F)).toThrow(FilterError);
    expect(() => parse('(state eq "a"', F)).toThrow(FilterError);
  });
});
