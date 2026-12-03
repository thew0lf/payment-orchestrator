/**
 * RFC 7644 (SCIM) filter subset used by the public API: attribute operators eq ne gt ge lt le pr,
 * logical and / or / not( ), parentheses, JSON literals. The demo backend evaluates it; the cores
 * compile the same grammar to a query against per-field allow lists.
 */

export type Node =
  | { kind: "cmp"; field: string; op: "eq" | "ne" | "gt" | "ge" | "lt" | "le"; value: string | number | boolean | null }
  | { kind: "pr"; field: string }
  | { kind: "and" | "or"; left: Node; right: Node }
  | { kind: "not"; inner: Node };

export class FilterError extends Error {
  constructor(message: string, readonly offset: number) {
    super(message);
  }
}

type Tok = { t: "word" | "str" | "num" | "lp" | "rp"; v: string; at: number };

function lex(src: string): Tok[] {
  const out: Tok[] = [];
  let i = 0;
  while (i < src.length) {
    const ch = src[i]!;
    if (ch === " " || ch === "\t") { i++; continue; }
    if (ch === "(") { out.push({ t: "lp", v: ch, at: i++ }); continue; }
    if (ch === ")") { out.push({ t: "rp", v: ch, at: i++ }); continue; }
    if (ch === '"') {
      let j = i + 1, s = "";
      while (j < src.length && src[j] !== '"') {
        if (src[j] === "\\" && j + 1 < src.length) { s += src[j + 1]; j += 2; continue; }
        s += src[j++];
      }
      if (j >= src.length) throw new FilterError("unterminated string", i);
      out.push({ t: "str", v: s, at: i });
      i = j + 1;
      continue;
    }
    const m = /^-?\d+(\.\d+)?/.exec(src.slice(i));
    if (m && (out.length === 0 || out[out.length - 1]!.t === "word")) {
      out.push({ t: "num", v: m[0], at: i });
      i += m[0].length;
      continue;
    }
    const w = /^[A-Za-z_][A-Za-z0-9_.]*/.exec(src.slice(i));
    if (!w) throw new FilterError(`unexpected character ${JSON.stringify(ch)}`, i);
    out.push({ t: "word", v: w[0], at: i });
    i += w[0].length;
  }
  return out;
}

const CMP = new Set(["eq", "ne", "gt", "ge", "lt", "le"]);
const MAX_NODES = 64;

export function parse(src: string, allowedFields: ReadonlySet<string>): Node {
  if (src.length > 2000) throw new FilterError("filter too long", 2000);
  const toks = lex(src);
  let p = 0, nodes = 0;
  const peek = () => toks[p];
  const take = () => toks[p++];
  const bump = () => { if (++nodes > MAX_NODES) throw new FilterError("filter too complex", peek()?.at ?? src.length); };

  const expr = (): Node => {
    let left = term();
    while (peek()?.t === "word" && peek()!.v.toLowerCase() === "or") { take(); bump(); left = { kind: "or", left, right: term() }; }
    return left;
  };
  const term = (): Node => {
    let left = factor();
    while (peek()?.t === "word" && peek()!.v.toLowerCase() === "and") { take(); bump(); left = { kind: "and", left, right: factor() }; }
    return left;
  };
  const factor = (): Node => {
    const t = take();
    if (!t) throw new FilterError("unexpected end of filter", src.length);
    if (t.t === "word" && t.v.toLowerCase() === "not") {
      const lp = take();
      if (lp?.t !== "lp") throw new FilterError("not must be followed by (", t.at);
      const inner = expr();
      if (take()?.t !== "rp") throw new FilterError("missing )", src.length);
      bump();
      return { kind: "not", inner };
    }
    if (t.t === "lp") {
      const inner = expr();
      if (take()?.t !== "rp") throw new FilterError("missing )", src.length);
      return inner;
    }
    if (t.t !== "word") throw new FilterError("expected an attribute", t.at);
    // Unknown and hidden fields fail identically, so a caller cannot probe the schema.
    if (!allowedFields.has(t.v)) throw new FilterError("unknown or unavailable field", t.at);
    const op = take();
    if (op?.t !== "word") throw new FilterError("expected an operator", op?.at ?? src.length);
    const o = op.v.toLowerCase();
    bump();
    if (o === "pr") return { kind: "pr", field: t.v };
    if (!CMP.has(o)) throw new FilterError(`operator ${op.v} is not supported`, op.at);
    const lit = take();
    if (!lit) throw new FilterError("expected a value", src.length);
    let value: string | number | boolean | null;
    if (lit.t === "str") value = lit.v;
    else if (lit.t === "num") value = Number(lit.v);
    else if (lit.t === "word" && ["true", "false", "null"].includes(lit.v)) value = lit.v === "null" ? null : lit.v === "true";
    else throw new FilterError("expected a JSON literal", lit.at);
    return { kind: "cmp", field: t.v, op: o as "eq", value };
  };

  const node = expr();
  if (p !== toks.length) throw new FilterError("unexpected token", toks[p]!.at);
  return node;
}

function get(obj: unknown, path: string): unknown {
  return path.split(".").reduce<unknown>((o, k) => (o && typeof o === "object" ? (o as Record<string, unknown>)[k] : undefined), obj);
}

export function evaluate(node: Node, row: unknown): boolean {
  switch (node.kind) {
    case "and": return evaluate(node.left, row) && evaluate(node.right, row);
    case "or": return evaluate(node.left, row) || evaluate(node.right, row);
    case "not": return !evaluate(node.inner, row);
    case "pr": { const v = get(row, node.field); return v !== undefined && v !== null && v !== ""; }
    case "cmp": {
      const v = get(row, node.field) as string | number | boolean | null | undefined;
      if (v === undefined) return false;
      const a = v as string | number, b = node.value as string | number;
      switch (node.op) {
        case "eq": return v === node.value;
        case "ne": return v !== node.value;
        case "gt": return a > b;
        case "ge": return a >= b;
        case "lt": return a < b;
        case "le": return a <= b;
      }
    }
  }
}
