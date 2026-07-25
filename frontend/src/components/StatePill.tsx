/**
 * Status pills for the two Phase 3 state machines: the four-state health model (P3-04)
 * and the seven-state recording lifecycle (P3-07).
 *
 * Every map keeps an explicit fallback so an unrecognised server value renders neutral
 * rather than unstyled — the same discipline as StatusBadge.tsx:16 and Logs.tsx:193.
 */

export type HealthState = "healthy" | "degraded" | "unavailable" | "unknown";

const HEALTH: Record<HealthState, { cls: string; dot: string; label: string }> = {
  healthy: { cls: "bg-success/15 text-success", dot: "bg-success", label: "Healthy" },
  degraded: { cls: "bg-warning/15 text-warning", dot: "bg-warning", label: "Degraded" },
  unavailable: { cls: "bg-danger/15 text-danger", dot: "bg-danger", label: "Unavailable" },
  // NEUTRAL, never green. "Not probed" must never read as "fine" — this is the invariant
  // the whole four-state model exists to protect.
  unknown: { cls: "bg-raised text-faint", dot: "bg-faint", label: "Unknown" },
};

export function StatePill({ state, label }: { state: string; label?: string }) {
  const s = HEALTH[state as HealthState] ?? HEALTH.unknown;
  return (
    <span className={`badge ${s.cls}`}>
      <span className={`dot ${s.dot}`} />
      {label ?? s.label}
    </span>
  );
}

/** All seven CallLog.RecordingStatus values, including the legacy `ready`. */
const RECORDING: Record<string, { cls: string; label: string }> = {
  pending: { cls: "bg-warning/15 text-warning", label: "Processing" },
  stored: { cls: "bg-info/15 text-info", label: "Stored" },
  verified: { cls: "bg-success/15 text-success", label: "Verified" },
  ready: { cls: "bg-info/15 text-info", label: "Ready" },
  failed: { cls: "bg-danger/15 text-danger", label: "Failed" },
  expired: { cls: "bg-raised text-faint", label: "Expired" },
  deleted: { cls: "bg-raised text-faint", label: "Deleted" },
};

export function RecordingStatePill({ status }: { status?: string | null }) {
  if (!status) return <span className="badge bg-raised text-faint">No recording</span>;
  const s = RECORDING[status] ?? { cls: "bg-raised text-muted", label: status };
  return <span className={`badge ${s.cls}`}>{s.label}</span>;
}

/** Ledger states for the idempotency viewer (P3-01).
 *  Keys are UPPERCASE — crm.models.IdempotencyStatus stores "SUCCEEDED", not "succeeded". */
const LEDGER: Record<string, { cls: string; label: string }> = {
  SUCCEEDED: { cls: "bg-success/15 text-success", label: "Succeeded" },
  PROCESSING: { cls: "bg-accent/15 text-accent", label: "Processing" },
  FAILED_RETRYABLE: { cls: "bg-warning/15 text-warning", label: "Retryable" },
  FAILED_FINAL: { cls: "bg-danger/15 text-danger", label: "Failed" },
  EXPIRED: { cls: "bg-raised text-faint", label: "Expired" },
};

export function LedgerStatePill({ status }: { status: string }) {
  const s = LEDGER[status] ?? { cls: "bg-raised text-muted", label: status };
  return <span className={`badge ${s.cls}`}>{s.label}</span>;
}
