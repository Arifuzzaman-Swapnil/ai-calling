import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  History,
  OctagonX,
  RotateCcw,
  ShieldAlert,
  ToggleLeft,
  ToggleRight,
} from "lucide-react";
import { useState } from "react";

import { api, type AuditEntry, type FeatureFlagRow, type FlagWrite } from "../../api/client";
import Card from "../../components/Card";
import ConfirmDialog from "../../components/ConfirmDialog";
import EmptyState from "../../components/EmptyState";
import ErrorState from "../../components/ErrorState";
import { TableSkeleton } from "../../components/Skeleton";
import { useToast } from "../../components/Toast";
import { apiError } from "../../lib/errors";

const EMERGENCY_STOP = "emergency_stop";

interface Control {
  key: string;
  label: string;
  hint: string;
  /** false = documented in flags.py but with zero is_enabled() call sites. */
  enforced: boolean;
  /** Turning this OFF has a wide blast radius → typed confirmation. */
  highBlast?: boolean;
  group: string;
}

/**
 * The catalog. Mirrors the known-keys list in backend/tenants/flags.py:26-29.
 * `enforced: false` keys are shown rather than hidden on purpose: an operator who reads the
 * docs, flips "inbound calls" off and believes it worked is the worst of the three options.
 */
const CONTROLS: Control[] = [
  { key: "outbound_calls", label: "Outbound calls", hint: "Placing new outbound calls.", enforced: true, highBlast: true, group: "Calling" },
  { key: "inbound_calls", label: "Inbound calls", hint: "Documented but not yet enforced anywhere.", enforced: false, group: "Calling" },
  { key: "provider:twilio", label: "Twilio dispatch", hint: "Dialling via Twilio.", enforced: true, highBlast: true, group: "Calling" },
  { key: "provider:telnyx", label: "Telnyx dispatch", hint: "Dialling via Telnyx.", enforced: true, highBlast: true, group: "Calling" },
  { key: "provider:retell", label: "Retell dispatch", hint: "Legacy managed provider.", enforced: true, group: "Calling" },
  { key: "auto_retries", label: "Automatic retries", hint: "Scheduled re-dials after no answer.", enforced: true, group: "Calling" },

  { key: "messaging", label: "SMS & email", hint: "One switch covers both channels — the backend gates them on the same key.", enforced: true, highBlast: true, group: "Messaging" },
  { key: "auto_reminders", label: "Appointment reminders", hint: "Scheduled reminder sends.", enforced: true, group: "Messaging" },

  { key: "calendar_writes", label: "Calendar writes", hint: "Creating and patching Google Calendar events.", enforced: true, group: "Integrations" },
  { key: "recording_ingestion", label: "Recording ingestion", hint: "Downloading and storing call audio.", enforced: true, group: "Integrations" },
  { key: "recording_downloads", label: "Recording downloads", hint: "Serving stored audio to the dashboard.", enforced: true, group: "Integrations" },
  { key: "kb_ingestion", label: "Knowledge ingestion", hint: "Crawling and embedding knowledge sources.", enforced: true, group: "Integrations" },

  { key: "function_endpoints", label: "Agent function endpoints", hint: "The /api/functions/* tool surface.", enforced: true, highBlast: true, group: "Platform" },
  { key: "sample_twiml", label: "Sample TwiML", hint: "The voice-sample preview endpoint.", enforced: true, group: "Platform" },
  { key: "scheduler_fallback", label: "Scheduler fallback", hint: "Documented but not yet enforced anywhere.", enforced: false, group: "Platform" },
];

const GROUPS = ["Calling", "Messaging", "Integrations", "Platform"];

/**
 * Mirror of flags.py `_pick` for the GLOBAL view: most-specific matching row with both ids
 * nulled. The page shows platform-level effective state, so tenant/user overrides are listed
 * separately rather than folded in — otherwise "off" here could mean "off for one tenant".
 */
function pickGlobal(rows: FeatureFlagRow[], key: string): FeatureFlagRow | undefined {
  const candidates = rows.filter((r) => r.key === key && r.scope === "global");
  // env-specific outranks env-blank, matching the resolver.
  return candidates.sort((a, b) => (b.environment ? 1 : 0) - (a.environment ? 1 : 0))[0];
}

function fmt(ts: string) {
  return new Date(ts).toLocaleString();
}

export default function FeatureFlags() {
  const toast = useToast();
  const qc = useQueryClient();
  const [tab, setTab] = useState<"controls" | "history">("controls");
  const [pending, setPending] = useState<null | { control: Control; next: boolean }>(null);
  const [emergency, setEmergency] = useState<null | "engage" | "clear">(null);
  const [toRemove, setToRemove] = useState<FeatureFlagRow | null>(null);

  const { data: rows, isLoading, isError, refetch } = useQuery({
    queryKey: ["admin-flags"],
    queryFn: () => api.adminFlags(),
  });

  const invalidate = () => qc.invalidateQueries({ queryKey: ["admin-flags"] });

  const write = useMutation({
    mutationFn: (body: FlagWrite) => api.adminSetFlag(body),
    onSuccess: () => {
      toast.success("Flag updated.");
      setPending(null);
      setEmergency(null);
      invalidate();
    },
    onError: (e) => toast.error(apiError(e, "Couldn’t update the flag")),
  });

  const remove = useMutation({
    mutationFn: (row: FeatureFlagRow) => api.adminDeleteFlag(row.id, row.key),
    onSuccess: () => {
      toast.success("Override removed — the key is back to its default.");
      setToRemove(null);
      invalidate();
    },
    onError: (e) => toast.error(apiError(e, "Couldn’t remove the override")),
  });

  const all = rows ?? [];
  const stopRow = pickGlobal(all, EMERGENCY_STOP);
  const stopEngaged = !!stopRow?.enabled;
  const overrides = all.filter((r) => r.scope !== "global");
  const disabledCount = CONTROLS.filter((c) => {
    const row = pickGlobal(all, c.key);
    return row && !row.enabled;
  }).length;

  return (
    <div className="space-y-5">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-semibold text-ink">
          <ShieldAlert className="h-6 w-6 text-accent" /> Feature flags &amp; emergency controls
        </h1>
        <p className="mt-1 text-sm text-muted">
          Server-enforced kill switches. Compliance gates (consent, DNC, quotas) are the inner
          layer — flags can only ever turn things off, never bypass those.
        </p>
      </div>

      {stopEngaged && (
        <div className="flex items-start gap-3 rounded-xl border border-danger/40 bg-danger/10 p-5">
          <OctagonX className="mt-0.5 h-5 w-5 shrink-0 text-danger" />
          <div className="min-w-0">
            <p className="font-semibold text-danger">Emergency stop is engaged.</p>
            <p className="mt-0.5 text-sm text-muted">
              Every gated surface — calls, messaging, calendar, recordings, agent functions — is
              off platform-wide. Engaged by {stopRow?.updated_by ?? "unknown"} at{" "}
              {stopRow ? fmt(stopRow.updated_at) : "—"}
              {stopRow?.note ? ` — “${stopRow.note}”` : ""}.
            </p>
          </div>
        </div>
      )}

      {isLoading ? (
        <TableSkeleton rows={10} />
      ) : isError ? (
        <ErrorState title="Couldn’t load feature flags" onRetry={refetch} />
      ) : (
        <>
          <Card
            tone={stopEngaged ? "danger" : "default"}
            title="Emergency stop"
            icon={<OctagonX className="h-4 w-4" />}
            subtitle="One switch that disables every gated surface across the whole platform."
            actions={
              stopEngaged ? (
                <button className="btn-outline" onClick={() => setEmergency("clear")}>
                  <RotateCcw className="h-4 w-4" /> Resume operations
                </button>
              ) : (
                <button className="btn-danger" onClick={() => setEmergency("engage")}>
                  <OctagonX className="h-4 w-4" /> Engage emergency stop
                </button>
              )
            }
          >
            <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
              <Stat label="Controls off" value={disabledCount} tone={disabledCount ? "warning" : undefined} />
              <Stat label="Scoped overrides" value={overrides.length} />
              <Stat label="Rows total" value={all.length} />
              <Stat
                label="Emergency stop"
                value={stopEngaged ? "ON" : "off"}
                tone={stopEngaged ? "danger" : undefined}
              />
            </div>
          </Card>

          <div className="flex flex-wrap items-center gap-2">
            {([["controls", "Controls", ToggleRight], ["history", "Change history", History]] as const).map(
              ([key, label, Icon]) => {
                const active = tab === key;
                return (
                  <button
                    key={key}
                    onClick={() => setTab(key)}
                    className={`inline-flex items-center gap-2 rounded-lg px-3 py-1.5 text-sm font-medium transition ${
                      active
                        ? "bg-accent/10 text-ink ring-1 ring-inset ring-accent/30"
                        : "text-muted hover:bg-raised hover:text-ink"
                    }`}
                  >
                    <Icon className={`h-4 w-4 ${active ? "text-accent" : "text-faint"}`} />
                    {label}
                  </button>
                );
              },
            )}
          </div>

          {tab === "controls" ? (
            <>
              {GROUPS.map((group) => (
                <div key={group} className="space-y-1">
                  <h2 className="section-title px-1">{group}</h2>
                  <div className="table-wrap">
                    <table className="table">
                      <thead>
                        <tr>
                          <th>Control</th>
                          <th className="w-28">State</th>
                          <th className="w-44">Last changed by</th>
                          <th className="w-44">When</th>
                          <th className="w-28" />
                        </tr>
                      </thead>
                      <tbody>
                        {CONTROLS.filter((c) => c.group === group).map((c) => {
                          const row = pickGlobal(all, c.key);
                          // No row → the key resolves to its code default, which is ON.
                          const on = row ? row.enabled : true;
                          return (
                            <tr key={c.key}>
                              <td>
                                <div className="flex items-center gap-2">
                                  <span className="text-ink">{c.label}</span>
                                  {!c.enforced && (
                                    <span
                                      className="badge bg-warning/15 text-warning"
                                      title="Documented in flags.py but no code path checks it yet — flipping this has no effect."
                                    >
                                      <AlertTriangle className="h-3 w-3" /> not enforced
                                    </span>
                                  )}
                                </div>
                                <p className="text-xs text-muted">{c.hint}</p>
                                <p className="font-mono text-[11px] text-faint">{c.key}</p>
                              </td>
                              <td>
                                {on ? (
                                  <span className="badge bg-success/15 text-success">
                                    <span className="dot bg-success" /> On
                                  </span>
                                ) : (
                                  <span className="badge bg-danger/15 text-danger">
                                    <span className="dot bg-danger" /> Off
                                  </span>
                                )}
                              </td>
                              <td className="text-xs text-muted">
                                {row?.updated_by ?? (row ? "—" : "default")}
                              </td>
                              <td className="whitespace-nowrap text-xs text-faint tabular-nums">
                                {row ? fmt(row.updated_at) : "—"}
                              </td>
                              <td>
                                <div className="flex items-center gap-1">
                                  <button
                                    className="btn-ghost btn-sm"
                                    onClick={() => setPending({ control: c, next: !on })}
                                    aria-label={`${on ? "Disable" : "Enable"} ${c.label}`}
                                  >
                                    {on ? (
                                      <ToggleRight className="h-4 w-4 text-success" />
                                    ) : (
                                      <ToggleLeft className="h-4 w-4 text-danger" />
                                    )}
                                  </button>
                                  {row && (
                                    <button
                                      className="btn-ghost btn-sm"
                                      onClick={() => setToRemove(row)}
                                      title="Remove the override and return this key to its default"
                                      aria-label={`Reset ${c.label} to default`}
                                    >
                                      <RotateCcw className="h-3.5 w-3.5" />
                                    </button>
                                  )}
                                </div>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </div>
              ))}

              {overrides.length > 0 && (
                <div className="space-y-1">
                  <h2 className="section-title px-1">Tenant &amp; user overrides</h2>
                  <div className="table-wrap">
                    <table className="table">
                      <thead>
                        <tr>
                          <th>Key</th>
                          <th className="w-28">Scope</th>
                          <th className="w-48">Applies to</th>
                          <th className="w-24">State</th>
                          <th>Reason</th>
                          <th className="w-20" />
                        </tr>
                      </thead>
                      <tbody>
                        {overrides.map((r) => (
                          <tr key={r.id}>
                            <td className="font-mono text-xs text-accent">{r.key}</td>
                            <td>
                              <span className="badge bg-raised text-muted">{r.scope}</span>
                            </td>
                            <td className="text-xs text-muted">{r.tenant ?? r.user_email ?? "—"}</td>
                            <td className="text-xs">
                              {r.enabled ? (
                                <span className="text-success">On</span>
                              ) : (
                                <span className="text-danger">Off</span>
                              )}
                            </td>
                            <td className="text-xs text-muted">{r.note || "—"}</td>
                            <td>
                              <button
                                className="btn-ghost btn-sm"
                                onClick={() => setToRemove(r)}
                                aria-label={`Remove override ${r.key}`}
                              >
                                <RotateCcw className="h-3.5 w-3.5" />
                              </button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </>
          ) : (
            <FlagHistory />
          )}
        </>
      )}

      {/* Toggling a control */}
      <ConfirmDialog
        open={!!pending}
        onClose={() => setPending(null)}
        onConfirm={(reason) =>
          pending &&
          write.mutate({ key: pending.control.key, enabled: pending.next, note: reason })
        }
        title={pending ? `${pending.next ? "Enable" : "Disable"} ${pending.control.label}?` : ""}
        tone={pending && !pending.next ? "danger" : "primary"}
        confirmLabel={pending?.next ? "Enable" : "Disable"}
        // Typed confirmation only for the wide-blast-radius kills, so routine toggles stay quick.
        confirmText={pending && !pending.next && pending.control.highBlast ? pending.control.key : undefined}
        requireReason
        reasonLabel="Reason (required — recorded on the flag and in the audit log)"
        pending={write.isPending}
        message={
          pending ? (
            <>
              {pending.next ? "Re-enables" : "Disables"} <strong className="text-ink">{pending.control.label}</strong>{" "}
              platform-wide. {pending.control.hint}
              {!pending.control.enforced && (
                <span className="mt-2 block text-warning">
                  Note: no code path checks this key yet, so this change will not actually take
                  effect.
                </span>
              )}
            </>
          ) : null
        }
      />

      {/* Emergency stop */}
      <ConfirmDialog
        open={!!emergency}
        onClose={() => setEmergency(null)}
        onConfirm={(reason) =>
          write.mutate({ key: EMERGENCY_STOP, enabled: emergency === "engage", note: reason })
        }
        title={emergency === "engage" ? "Engage the emergency stop?" : "Resume operations?"}
        tone={emergency === "engage" ? "danger" : "primary"}
        confirmLabel={emergency === "engage" ? "Stop everything" : "Resume"}
        confirmText={emergency === "engage" ? "EMERGENCY STOP" : undefined}
        requireReason
        pending={write.isPending}
        message={
          emergency === "engage" ? (
            <>
              This turns off <strong className="text-ink">every gated surface across all
              environments sharing this database</strong> — outbound and inbound calls, SMS and
              email, calendar writes, recordings, and the agent function endpoints. In-flight
              calls are not severed; new work stops within seconds. It is fully reversible.
            </>
          ) : (
            <>
              Clears the platform-wide stop. Any individual controls that were switched off
              separately stay off — check the list below after resuming.
            </>
          )
        }
      />

      {/* Removing an override */}
      <ConfirmDialog
        open={!!toRemove}
        onClose={() => setToRemove(null)}
        onConfirm={() => toRemove && remove.mutate(toRemove)}
        title="Return this key to its default?"
        tone="danger"
        confirmLabel="Remove override"
        confirmText={toRemove?.key}
        pending={remove.isPending}
        message={
          <>
            Deletes the <span className="font-mono text-ink">{toRemove?.key}</span>{" "}
            {toRemove?.scope} row, so the key falls back to its built-in default (on). Behaviour
            changes immediately for everyone this row scoped.
          </>
        }
      />
    </div>
  );
}

function Stat({
  label,
  value,
  tone,
}: {
  label: string;
  value: number | string;
  tone?: "danger" | "warning";
}) {
  const cls = tone === "danger" ? "text-danger" : tone === "warning" ? "text-warning" : "text-ink";
  return (
    <div className="rounded-lg border border-line bg-raised/40 p-3">
      <p className="text-xs text-muted">{label}</p>
      <p className={`mt-1 text-2xl font-bold tabular-nums ${cls}`}>{value}</p>
    </div>
  );
}

/** Every flag change, straight from the audit trail — no new endpoint needed. */
function FlagHistory() {
  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["admin-audit", "flag."],
    queryFn: () => api.adminAudit({ action: "flag." }),
  });

  if (isLoading) return <TableSkeleton rows={8} />;
  if (isError) return <ErrorState title="Couldn’t load the change history" onRetry={refetch} />;
  if (!data || data.length === 0)
    return (
      <EmptyState
        title="No flag changes recorded"
        hint="Every flip and removal is written to the audit trail and appears here."
        icon={<History className="h-5 w-5" />}
      />
    );

  return (
    <div className="table-wrap">
      <table className="table">
        <thead>
          <tr>
            <th className="w-32">Action</th>
            <th className="w-48">Key</th>
            <th className="w-24">Scope</th>
            <th className="w-24">To</th>
            <th>Reason</th>
            <th className="w-44">Who</th>
            <th className="w-44">When</th>
          </tr>
        </thead>
        <tbody>
          {data.map((e: AuditEntry) => {
            const m = (e.metadata ?? {}) as Record<string, unknown>;
            const enabled = m.enabled;
            return (
              <tr key={e.id}>
                <td className="font-mono text-xs text-accent">{e.action}</td>
                <td className="font-mono text-xs text-muted">{String(m.key ?? "—")}</td>
                <td className="text-xs text-muted">{String(m.scope ?? "—")}</td>
                <td className="text-xs">
                  {enabled === undefined ? (
                    "—"
                  ) : enabled ? (
                    <span className="text-success">On</span>
                  ) : (
                    <span className="text-danger">Off</span>
                  )}
                </td>
                <td className="text-xs text-muted">{String(m.note ?? "—")}</td>
                <td className="text-xs text-muted">{e.actor ?? "system"}</td>
                <td className="whitespace-nowrap text-xs text-faint tabular-nums">
                  {fmt(e.created_at)}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
