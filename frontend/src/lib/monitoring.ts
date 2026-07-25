/**
 * Frontend error tracking (Phase 2, 2K). Sentry initializes ONLY when VITE_SENTRY_DSN is
 * set — local dev and deployments without Sentry run exactly as before. Release/environment
 * tags mirror the backend's so one Sentry project correlates both sides of an incident.
 * PII guard: no default PII, no session replay — errors only.
 */
import * as Sentry from "@sentry/react";

let initialized = false;

export function initMonitoring(): void {
  const dsn = import.meta.env.VITE_SENTRY_DSN as string | undefined;
  if (!dsn || initialized) return;
  Sentry.init({
    dsn,
    environment: (import.meta.env.VITE_ENVIRONMENT as string) || "local",
    release: (import.meta.env.VITE_GIT_SHA as string) || undefined,
    sendDefaultPii: false,
    tracesSampleRate: 0,
  });
  initialized = true;
}

export function captureError(error: unknown, context?: Record<string, unknown>): void {
  if (!initialized) return;
  Sentry.captureException(error, context ? { extra: context } : undefined);
}
