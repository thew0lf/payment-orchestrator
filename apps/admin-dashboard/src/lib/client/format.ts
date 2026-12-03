import type { components } from "@/lib/api/schema";

type Money = components["schemas"]["Money"];
const DIGITS: Record<string, number> = { JPY: 0 };

/** Money is integer minor units; format without ever going through a float sum. */
export function money(m?: Money | null): string {
  if (!m) return "";
  const d = DIGITS[m.currency] ?? 2;
  return new Intl.NumberFormat("en-US", { style: "currency", currency: m.currency, minimumFractionDigits: d, maximumFractionDigits: d }).format(m.amountMinor / 10 ** d);
}

export function when(iso?: string | null): string {
  if (!iso) return "";
  return new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", timeZone: "UTC", timeZoneName: "short" }).format(new Date(iso));
}

export function pct(x?: number | null): string {
  return x == null ? "" : `${(x * 100).toFixed(1)}%`;
}

export const label = (s?: string | null) => (s ?? "").replaceAll("_", " ");
