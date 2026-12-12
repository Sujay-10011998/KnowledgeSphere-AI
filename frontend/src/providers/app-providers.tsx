"use client";

import { MutationCache, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { getApiError } from "@/lib/api";
import { BackendStatusBanner } from "@/components/layout/backend-status";
import { Toaster, toast } from "@/components/ui/toaster";

declare module "@tanstack/react-query" {
  interface Register {
    mutationMeta: {
      /** Toast shown when the mutation succeeds. */
      successToast?: string;
      /** Title of the toast shown when it fails (the API error is the description). */
      errorToast?: string;
    };
  }
}

export function AppProviders({ children }: { children: ReactNode }) {
  const [queryClient] = useState(
    () =>
      new QueryClient({
        mutationCache: new MutationCache({
          onSuccess: (_data, _variables, _context, mutation) => {
            if (mutation.meta?.successToast) toast.success(mutation.meta.successToast);
          },
          onError: (error, _variables, _context, mutation) => {
            if (mutation.meta?.errorToast) toast.error(mutation.meta.errorToast, { description: getApiError(error) });
          },
        }),
        defaultOptions: {
          queries: { staleTime: 30_000, retry: 1, refetchOnWindowFocus: false },
          mutations: { retry: false },
        },
      }),
  );
  return (
    <QueryClientProvider client={queryClient}>
      <BackendStatusBanner />
      {children}
      <Toaster />
    </QueryClientProvider>
  );
}
