"use client";

/** Browser-side client: calls the BFF only, never the core. */
export class ApiError extends Error {
  constructor(readonly status: number, readonly problem: { type?: string; title?: string; detail?: string; state?: { current: string; allowed?: string[] } }) {
    super(problem.title ?? `HTTP ${status}`);
  }
}

export async function api<T>(path: string, init?: { method?: "GET" | "POST"; query?: Record<string, string | undefined>; body?: unknown; ifMatch?: string }): Promise<T> {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(init?.query ?? {})) if (v) q.set(k, v);
  const res = await fetch(`/api/core/${path}${q.size ? `?${q}` : ""}`, {
    method: init?.method ?? "GET",
    headers: { "content-type": "application/json", ...(init?.ifMatch ? { "if-match": init.ifMatch } : {}) },
    body: init?.body ? JSON.stringify(init.body) : undefined,
  });
  const json = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(res.status, json);
  return json as T;
}

/** One requestId per user intent, reused on retry, so a retried click never double-acts. */
export const newRequestId = () => crypto.randomUUID();
