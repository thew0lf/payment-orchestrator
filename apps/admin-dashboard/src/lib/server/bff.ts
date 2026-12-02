/**
 * The BFF rules. The dashboard's server is the only thing the browser talks to; it forwards a
 * closed list of operations to the core with the session's token. No business logic lives here:
 * the allow list only decides which routes the dashboard needs at all, and the core enforces
 * permissions again on every call.
 */
import type { Session } from "./session";
import { can } from "./session";

type Rule = { method: "GET" | "POST"; pattern: RegExp; permission: string };

const ID = "[a-z]+_[A-Za-z0-9]+";

export const RULES: Rule[] = [
  { method: "GET", pattern: /^payments$/, permission: "payments:read" },
  { method: "GET", pattern: new RegExp(`^payments/${ID}$`), permission: "payments:read" },
  { method: "GET", pattern: new RegExp(`^payments/${ID}/(attempts|refunds)$`), permission: "payments:read" },
  { method: "POST", pattern: new RegExp(`^payments/${ID}:(capture|void)$`), permission: "payments:write" },
  { method: "POST", pattern: new RegExp(`^payments/${ID}:refund$`), permission: "payments:refund" },
  { method: "GET", pattern: /^merchantAccounts$/, permission: "merchant_accounts:read" },
  { method: "GET", pattern: new RegExp(`^merchantAccounts/${ID}$`), permission: "merchant_accounts:read" },
  { method: "GET", pattern: /^routingDecisions$/, permission: "routing:read" },
  { method: "GET", pattern: /^payouts$/, permission: "payouts:read" },
  { method: "GET", pattern: new RegExp(`^payouts/${ID}$`), permission: "payouts:read" },
  { method: "GET", pattern: /^webhookEndpoints$/, permission: "webhooks:read" },
  { method: "GET", pattern: /^webhookDeliveries$/, permission: "webhooks:read" },
  { method: "GET", pattern: /^bankingCalendar:next$/, permission: "payouts:read" },
  { method: "POST", pattern: new RegExp(`^merchantAccounts/${ID}:rotateCredential$`), permission: "merchant_accounts:write" },
  { method: "GET", pattern: /^rules$/, permission: "rules:read" },
  { method: "GET", pattern: new RegExp(`^rules/${ID}$`), permission: "rules:read" },
  { method: "POST", pattern: /^rules$/, permission: "rules:write" },
  { method: "POST", pattern: new RegExp(`^rules/${ID}:requestPromotion$`), permission: "rules:write" },
  { method: "POST", pattern: new RegExp(`^rules/${ID}:approvePromotion$`), permission: "rules:promote" },
  { method: "GET", pattern: /^alertGroups$/, permission: "alert_groups:read" },
  { method: "GET", pattern: /^events$/, permission: "events:read" },
  { method: "GET", pattern: /^cases$/, permission: "cases:read" },
  { method: "GET", pattern: new RegExp(`^cases/${ID}$`), permission: "cases:read" },
  { method: "POST", pattern: new RegExp(`^cases/${ID}:decide$`), permission: "cases:write" },
];

/** Query parameters the BFF passes through; everything else is dropped. */
export const PASS_QUERY = new Set(["pageSize", "pageToken", "filter", "orderBy", "fields", "requestId"]);

export type Verdict = { ok: true; rule: Rule } | { ok: false; status: 401 | 403 | 404 };

export function authorize(session: Session | null, method: string, path: string): Verdict {
  const rule = RULES.find((r) => r.method === method && r.pattern.test(path));
  if (!rule) return { ok: false, status: 404 };
  if (!session) return { ok: false, status: 401 };
  if (!can(session, rule.permission)) return { ok: false, status: 403 };
  return { ok: true, rule };
}

export function cleanQuery(q: URLSearchParams): URLSearchParams {
  const out = new URLSearchParams();
  for (const [k, v] of q) if (PASS_QUERY.has(k)) out.append(k, v);
  return out;
}
