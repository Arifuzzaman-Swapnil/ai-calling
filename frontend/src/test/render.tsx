/**
 * The one render helper for component/page tests (Phase 3, S0).
 *
 * Wraps in the same provider stack `main.tsx` uses, minus Sentry and the real AuthProvider —
 * AuthProvider calls `api.me()` on mount, so tests supply the auth state directly through
 * the exported context instead.
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, type RenderResult } from "@testing-library/react";
import type { ReactElement, ReactNode } from "react";
import { MemoryRouter, Route, Routes } from "react-router-dom";

import type { Me } from "../api/client";
import { AuthCtx } from "../auth/AuthContext";
import { ToastProvider } from "../components/Toast";

export const staffUser: Me = {
  email: "staff@example.test",
  is_staff: true,
  tenant: null,
};

export const tenantUser: Me = {
  email: "owner@example.test",
  is_staff: false,
  tenant: { name: "Acme Realty", slug: "acme" },
};

interface Options {
  /** null = signed out. Defaults to a staff user, since most Phase 3 pages are staff-only. */
  user?: Me | null;
  /** Initial URL. Use with `path` when the component reads route params. */
  route?: string;
  /** Route pattern to mount `ui` at, e.g. "/calls/:id". Defaults to a catch-all. */
  path?: string;
}

export function renderWithProviders(ui: ReactElement, opts: Options = {}): RenderResult {
  const { user = staffUser, route = "/", path } = opts;

  // retry:false so a rejected query surfaces as an error immediately instead of
  // burning the test's timeout on backoff.
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });

  const auth = {
    user,
    ready: true,
    login: async () => {},
    signup: async () => {},
    logout: () => {},
  };

  function Wrapper({ children }: { children: ReactNode }) {
    return (
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={[route]}>
          <AuthCtx.Provider value={auth}>
            <ToastProvider>
              {path ? <Routes><Route path={path} element={children} /></Routes> : children}
            </ToastProvider>
          </AuthCtx.Provider>
        </MemoryRouter>
      </QueryClientProvider>
    );
  }

  return render(ui, { wrapper: Wrapper });
}
