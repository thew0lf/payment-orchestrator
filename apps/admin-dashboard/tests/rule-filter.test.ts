import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { parse } from "yaml";

import { matches, type Node, preview, validate } from "@/lib/rule-filter";

type Fixtures = { valid: { name: string; filter: Node; cases: { facts: Record<string, unknown>; match: boolean }[] }[]; invalid: { name: string; filter: unknown }[] };
const fixtures = parse(readFileSync(new URL("../../../contracts/rules/fixtures.yaml", import.meta.url), "utf8")) as Fixtures;

describe("the shared RuleFilter fixtures", () => {
  for (const g of fixtures.valid) {
    it(`evaluates: ${g.name}`, () => {
      validate(g.filter);
      for (const c of g.cases) expect(matches(g.filter, c.facts), JSON.stringify(c.facts)).toBe(c.match);
    });
  }
  for (const b of fixtures.invalid) {
    it(`refuses: ${b.name}`, () => expect(() => validate(b.filter)).toThrow());
  }
});

it("reads a rule back as a sentence", () => {
  const f: Node = { op: "all", children: [{ field: "card_brand", op: "is_any_of", values: ["amex", "discover"] }, { field: "amount_usd", op: "is_over", value: 500 }] };
  expect(preview(f, "step_up")).toBe("When all of (card brand is any of amex, discover; amount usd is over 500) then step up.");
});
