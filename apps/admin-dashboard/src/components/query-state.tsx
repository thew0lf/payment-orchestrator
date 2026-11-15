"use client";

import type { UseQueryResult } from "@tanstack/react-query";

import { ApiError } from "@/lib/client/api";

/** Loading, error (with the problem title from the API) and empty states for a list. */
export function QueryState({ q, empty, count }: { q: UseQueryResult<unknown>; empty: string; count: number }) {
  if (q.isLoading) return <p role="status" className="text-sm text-muted">Loading…</p>;
  if (q.isError) {
    const e = q.error;
    return <p role="alert" className="rounded-md bg-bad/10 px-3 py-2 text-sm text-bad">{e instanceof ApiError ? (e.problem.title ?? e.message) : e.message}</p>;
  }
  if (count === 0) return <p className="text-sm text-muted">{empty}</p>;
  return null;
}
