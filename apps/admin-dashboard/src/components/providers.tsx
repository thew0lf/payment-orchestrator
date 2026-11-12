"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";

import { ApiError } from "@/lib/client/api";

/** Retry only what might succeed on retry: network errors and 5xx. A 4xx is a definite answer. */
const retry = (n: number, e: unknown) => n < 2 && !(e instanceof ApiError && e.status < 500);

export function Providers({ children }: { children: React.ReactNode }) {
  const [client] = useState(() => new QueryClient({ defaultOptions: { queries: { staleTime: 15_000, retry }, mutations: { retry: false } } }));
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}
