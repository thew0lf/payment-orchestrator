/**
 * RuleFilter in the browser: the condition tree of routing rules, risk rules and alert subscriptions
 * (contracts/rules/filter.schema.json). The same semantics as the router (Go) and the risk rules
 * (Python), checked against contracts/rules/fixtures.yaml: a condition on a missing field is false,
 * numbers compare by value, a string never equals a number, a boolean is not a number. Used by the
 * rules builder for validation, the preview sentence and the simulator.
 */

export type Condition = { field: string; op: string; value?: unknown; values?: unknown[] };
export type Group = { op: "all" | "any"; children: Node[] };
export type Node = Group | Condition;

export const OPS = ["equals", "not_equals", "is_any_of", "is_none_of", "starts_with", "is_over", "is_under", "is_at_least", "is_at_most", "between", "is_true"] as const;
const LIST = new Set(["is_any_of", "is_none_of", "starts_with"]);
const NUMBER = new Set(["is_over", "is_under", "is_at_least", "is_at_most"]);

const isGroup = (n: Node): n is Group => n.op === "all" || n.op === "any";
const num = (x: unknown): x is number => typeof x === "number" && Number.isFinite(x);
const same = (a: unknown, b: unknown) => (num(a) && num(b) ? a === b : typeof a === typeof b && a === b);

/** Throws with a reason for anything the schema refuses. */
export function validate(node: unknown, depth = 0): asserts node is Node {
  if (typeof node !== "object" || node === null) throw new Error("not a filter");
  const n = node as Record<string, unknown>;
  if (n.op === "all" || n.op === "any") {
    if (depth > 1) throw new Error("nesting is limited to one level");
    if (Object.keys(n).some((k) => k !== "op" && k !== "children")) throw new Error("a group has only op and children");
    if (!Array.isArray(n.children) || n.children.length === 0) throw new Error("a group needs at least one condition");
    for (const c of n.children) validate(c, depth + 1);
    return;
  }
  if (depth === 0) throw new Error("a filter is a group, not a single condition");
  const extra = Object.keys(n).filter((k) => !["field", "op", "value", "values"].includes(k));
  if (extra.length) throw new Error(`unknown property ${extra[0]}`);
  if (typeof n.field === "string" && !/^[a-z][a-z0-9_]*$/.test(n.field)) throw new Error(`field ${n.field} must be lower case letters, digits and underscores`);
  if (!OPS.includes(n.op as (typeof OPS)[number]) || typeof n.field !== "string" || !n.field) throw new Error(`bad condition ${JSON.stringify(n)}`);
  const op = n.op as string;
  if (LIST.has(op) && (!Array.isArray(n.values) || n.values.length === 0)) throw new Error(`${op} needs values`);
  if (op === "between" && (!Array.isArray(n.values) || n.values.length !== 2 || !n.values.every(num))) throw new Error("between needs two numbers");
  if ((op === "equals" || op === "not_equals") && !("value" in n)) throw new Error(`${op} needs a value`);
  if (NUMBER.has(op) && !num(n.value)) throw new Error(`${op} needs a number`);
}

export function matches(node: Node, facts: Record<string, unknown>): boolean {
  if (isGroup(node)) return node.op === "all" ? node.children.every((c) => matches(c, facts)) : node.children.some((c) => matches(c, facts));
  const v = facts[node.field];
  if (v === undefined || v === null) return false;
  const vals = node.values ?? [];
  switch (node.op) {
    case "equals": return same(v, node.value);
    case "not_equals": return !same(v, node.value);
    case "is_any_of": return vals.some((x) => same(v, x));
    case "is_none_of": return !vals.some((x) => same(v, x));
    case "starts_with": return typeof v === "string" && vals.some((p) => typeof p === "string" && p !== "" && v.startsWith(p));
    case "is_true": return v === true;
  }
  if (!num(v)) return false;
  switch (node.op) {
    case "is_over": return v > (node.value as number);
    case "is_under": return v < (node.value as number);
    case "is_at_least": return v >= (node.value as number);
    case "is_at_most": return v <= (node.value as number);
    case "between": return (vals[0] as number) <= v && v <= (vals[1] as number);
  }
  return false;
}

const WORDS: Record<string, string> = {
  equals: "is", not_equals: "is not", is_any_of: "is any of", is_none_of: "is none of", starts_with: "starts with",
  is_over: "is over", is_under: "is under", is_at_least: "is at least", is_at_most: "is at most", between: "is between", is_true: "is true",
};
const show = (x: unknown) => (typeof x === "string" ? x : JSON.stringify(x));

/** The rule read back as a sentence: "When all of (card brand is any of amex, discover; amount is over 500) then step up". */
export function preview(node: Node, effect: string): string {
  const say = (n: Node): string => {
    if (isGroup(n)) return `${n.op} of (${n.children.map(say).join("; ")})`;
    const field = n.field.replaceAll("_", " ");
    if (n.op === "is_true") return `${field} is true`;
    if (n.op === "between") return `${field} is between ${show(n.values?.[0])} and ${show(n.values?.[1])}`;
    return `${field} ${WORDS[n.op] ?? n.op} ${n.values ? n.values.map(show).join(", ") : show(n.value)}`;
  };
  return `When ${say(node)} then ${effect.replaceAll("_", " ")}.`;
}
