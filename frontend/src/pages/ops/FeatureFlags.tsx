import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  History,
  OctagonX,
  RotateCcw,
  ShieldAlert,
  SlidersHorizontal,
  ToggleLeft,
  ToggleRight,
} from "lucide-react";
import { useState } from "react";

import { api, type AuditEntry, type FeatureFlagRow, type FlagWrite } from "../../api/client";
import Card from "../../components/Card";
import ConfirmDialog from "../../components/ConfirmDialog";
import EmptyState from "../../components/EmptyState";
import ErrorState from "../../components/ErrorState";
import { Labeled } from "../../components/Field";
import Modal from "../../components/Modal";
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

  { key: "messaging", label: "All messaging", hint: "Outer switch covering BOTH channels. Turning this off stops SMS and email regardless of their individual switches below.", enforced: true, highBlast: true, group: "Messaging" },
  { key: "sms", label: "SMS", hint: "SMS only. Also requires “All messaging” to be on.", enforced: true, highBlast: true, group: "Messaging" },
  { key: "email", label: "Email", hint: "Email only. Also requires “All messaging” to be on.", enforced: true, group: "Messaging" },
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

/** Derived from CONTROLS so the two cannot drift; mirrors HIGH_BLAST_KEYS on the server. */
const HIGH_BLAST_KEYS = new Set(CONTROLS.filter((c) => c.highBlast).map((c) => c.key));

/**
 * Mirror of flags.py `_pick` for the GLOBAL view: most-specific matching row with both ids
 * nulled. The page shows platform-level effective state, so tenant/user overrides are listed
 * separately rather than folded in — otherwise "off" here could mean "off for one tenant".
 *
 * `env` is the environment the SERVER is running as, and skipping a non-matching row is not
 * a refinement — it is the resolver's first filter (flags.py:64-65,
 * `if row.environment and row.environment != env: continue`). Omitting it made a row scoped
 * to staging drive the production display, including the red platform-stop banner.
 */
function pickGlobal(
  rows: FeatureFlagRow[],
  key: string,
  env: string,
): FeatureFlagRow | undefined {
  const candidates = rows.filter(
    (r) => r.key === key && r.scope === "global" && (!r.environment || r.environment === env),
  );
  // env-specific outranks env-blank, matching the resolver's rank.
  return candidates.sort((a, b) => (b.environment ? 1 : 0) - (a.environment ? 1 : 0))[0];
}

/** Human label for a row's scope, including the environment the plain `scope` field drops. */
function scopeLabel(r: FeatureFlagRow): string {
  const base =
    r.scope === "tenant" ? `Tenant · ${r.tenant}`
    : r.scope === "user" ? `User · ${r.user_email ?? r.user_id}`
    : "Platform-wide";
  return r.environment ? `${base} · ${r.environment} only` : base;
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

  // Scope editor (Phase 3, P3-02). The toggles above only ever write GLOBAL rows; this is
  // how an operator creates the environment/tenant/user/percentage scopes the resolver has
  // always supported.
  const [scopeOpen, setScopeOpen] = useState(false);
  const [sKey, setSKey] = useState(CONTROLS[0].key);
  const [sEnabled, setSEnabled] = useState(false);
  const [sScope, setSScope] = useState<"global" | "environment" | "tenant" | "user">("tenant");
  const [sEnvironment, setSEnvironment] = useState("");
  const [sTenant, setSTenant] = useState("");
  const [sUser, setSUser] = useState("");
  const [sRollout, setSRollout] = useState("");
  const [sReason, setSReason] = useState("");
  const [sConfirm, setSConfirm] = useState("");

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["admin-flags"],
    queryFn: () => api.adminFlags(),
  });
  const rows = data?.flags;
  const runningEnv = data?.environment ?? "";

  const invalidate = () => qc.invalidateQueries({ queryKey: ["admin-flags"] });

  /** Clears the typed confirmation too — a stale one must never survive into a later edit. */
  const closeScopeEditor = () => {
    setScopeOpen(false);
    setSConfirm("");
  };

  const write = useMutation({
    mutationFn: (body: FlagWrite) => api.adminSetFlag(body),
    onSuccess: () => {
      toast.success("Flag updated.");
      setPending(null);
      setEmergency(null);
      closeScopeEditor();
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

  // The server rejects a blank reason and an out-of-range rollout; mirror both here so the
  // operator finds out before the round-trip, not after.
  const rolloutOk =
    !sRollout.trim() ||
    (/^\d+$/.test(sRollout.trim()) && Number(sRollout) >= 0 && Number(sRollout) <= 100);
  const scopeTargetOk =
    (sScope === "tenant" && !!sTenant.trim()) ||
    (sScope === "user" && !!sUser.trim()) ||
    (sScope === "environment" && !!sEnvironment.trim()) ||
    sScope === "global";
  /**
   * The modal is a second write path into the same endpoint as the toggles, and it was
   * missing the typed confirmation those have (S8) — with scope defaulted to a global
   * disable it could stop outbound calling platform-wide in one click. The server enforces
   * this too; mirroring it here is so the operator finds out before the round-trip.
   *
   * An environment-scoped row is NOT global — it only binds where ENVIRONMENT matches — so
   * it deliberately does not trip the confirmation.
   */
  const scopeNeedsConfirm =
    sScope === "global" && !sEnabled && HIGH_BLAST_KEYS.has(sKey);
  const scopeValid =
    !!sReason.trim() &&
    scopeTargetOk &&
    rolloutOk &&
    (!scopeNeedsConfirm || sConfirm.trim() === sKey);

  const all = rows ?? [];
  const stopRow = pickGlobal(all, EMERGENCY_STOP, runningEnv);
  const stopEngaged = !!stopRow?.enabled;
  // An environment-scoped row is an override too. Filtering on `scope !== "global"` hid
  // every one of them: they are `scope: "global"` with a non-empty `environment`, so they
  // appeared in no list at all while still being able to change behaviour (S9).
  const overrides = all.filter((r) => r.scope !== "global" || !!r.environment);
  const disabledCount = CONTROLS.filter((c) => {
    const row = pickGlobal(all, c.key, runningEnv);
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
              <div className="flex justify-end">
                <button className="btn-outline btn-sm" onClick={() => setScopeOpen(true)}>
                  <SlidersHorizontal className="h-3.5 w-3.5" /> Add scoped override
                </button>
              </div>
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
                          const row = pickGlobal(all, c.key, runningEnv);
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
                  <h2 className="section-title px-1">Tenant, user &amp; environment overrides</h2>
                  <p className="px-1 text-xs text-muted">
                    Rows that apply to one tenant, user or environment rather than the whole
                    platform. An environment override only takes effect where{" "}
                    <span className="font-mono text-faint">ENVIRONMENT</span> matches; this
                    server is running as{" "}
                    <span className="font-mono text-ink">{runningEnv || "unknown"}</span>.
                  </p>
                  <div className="table-wrap">
                    <table className="table">
                      <thead>
                        <tr>
                          <th>Key</th>
                          <th className="w-56">Scope</th>
                          <th className="w-24">State</th>
                          <th className="w-24">Rollout</th>
                          <th>Reason</th>
                          <th className="w-44">Changed by</th>
                          <th className="w-20" />
                        </tr>
                      </thead>
                      <tbody>
                        {overrides.map((r) => {
                          // An env-scoped row that does not match this server changes
                          // nothing here — say so rather than letting it read as live.
                          const inert = !!r.environment && r.environment !== runningEnv;
                          return (
                          <tr key={r.id} className={inert ? "opacity-60" : undefined}>
                            <td className="font-mono text-xs text-accent">{r.key}</td>
                            <td>
                              <span className="badge bg-raised text-muted">{scopeLabel(r)}</span>
                              {inert && (
                                <span
                                  className="badge ml-1 bg-warning/15 text-warning"
                                  title={`Scoped to "${r.environment}" — no effect on this ${runningEnv || "server"}.`}
                                >
                                  inactive here
                                </span>
                              )}
                            </td>
                            <td className="text-xs">
                              {r.enabled ? (
                                <span className="text-success">On</span>
                              ) : (
                                <span className="text-danger">Off</span>
                              )}
                            </td>
                            <td className="text-xs text-muted">
                              {r.rollout_percent == null ? "—" : `${r.rollout_percent}%`}
                            </td>
                            <td className="text-xs text-muted">{r.note || "—"}</td>
                            <td className="text-xs text-muted">
                              <div>{r.updated_by ?? "—"}</div>
                              <div className="text-[11px] text-faint">{fmt(r.updated_at)}</div>
                            </td>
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
                          );
                        })}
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

      {/* Scope editor — the only way to create a non-global row (P3-02). */}
      <Modal
        open={scopeOpen}
        onClose={closeScopeEditor}
        title="Add a scoped override"
        footer={
          <>
            <button className="btn-ghost" onClick={closeScopeEditor}>
              Cancel
            </button>
            <button
              className={scopeNeedsConfirm ? "btn-danger" : "btn-primary"}
              disabled={!scopeValid || write.isPending}
              onClick={() =>
                write.mutate({
                  key: sKey,
                  enabled: sEnabled,
                  note: sReason.trim(),
                  ...(sScope === "tenant" ? { tenant_slug: sTenant.trim() } : {}),
                  ...(sScope === "user" ? { user_email: sUser.trim() } : {}),
                  ...(sScope === "environment" ? { environment: sEnvironment.trim() } : {}),
                  ...(sRollout.trim() ? { rollout_percent: Number(sRollout) } : {}),
                  ...(scopeNeedsConfirm ? { confirm: sConfirm.trim() } : {}),
                })
              }
            >
              {write.isPending ? "Saving…" : scopeNeedsConfirm ? "Disable platform-wide" : "Save override"}
            </button>
          </>
        }
      >
        <div className="space-y-3">
          <Labeled label="Control" htmlFor="scope-key" required>
            <select
              id="scope-key"
              className="select"
              value={sKey}
              onChange={(e) => setSKey(e.target.value)}
            >
              {CONTROLS.map((c) => (
                <option key={c.key} value={c.key}>
                  {c.label} — {c.key}
                </option>
              ))}
            </select>
          </Labeled>

          <Labeled label="Scope" htmlFor="scope-kind" required>
            <select
              id="scope-kind"
              className="select"
              value={sScope}
              onChange={(e) => setSScope(e.target.value as typeof sScope)}
            >
              <option value="tenant">One tenant</option>
              <option value="user">One user</option>
              <option value="environment">One environment</option>
              <option value="global">Global (all tenants)</option>
            </select>
          </Labeled>

          {sScope === "tenant" && (
            <Labeled label="Tenant slug" htmlFor="scope-tenant" required>
              <input id="scope-tenant" className="input" value={sTenant}
                     onChange={(e) => setSTenant(e.target.value)} autoComplete="off" />
            </Labeled>
          )}
          {sScope === "user" && (
            <Labeled label="User email" htmlFor="scope-user" required>
              <input id="scope-user" className="input" value={sUser}
                     onChange={(e) => setSUser(e.target.value)} autoComplete="off" />
            </Labeled>
          )}
          {sScope === "environment" && (
            <Labeled
              label="Environment"
              htmlFor="scope-env"
              required
              hint="Matches DJANGO_ENV — e.g. staging. An environment-specific row outranks a blank one."
            >
              <input id="scope-env" className="input" value={sEnvironment}
                     onChange={(e) => setSEnvironment(e.target.value)} autoComplete="off" />
            </Labeled>
          )}

          <Labeled label="State" htmlFor="scope-enabled">
            <select
              id="scope-enabled"
              className="select"
              value={sEnabled ? "on" : "off"}
              onChange={(e) => setSEnabled(e.target.value === "on")}
            >
              <option value="off">Off — disable for this scope</option>
              <option value="on">On — enable for this scope</option>
            </select>
          </Labeled>

          <Labeled
            label="Rollout percent (optional)"
            htmlFor="scope-rollout"
            hint="0–100. Gates an ENABLED flag to a stable hash bucket; leave blank for all."
          >
            <input id="scope-rollout" className="input w-24" inputMode="numeric"
                   value={sRollout} onChange={(e) => setSRollout(e.target.value)} />
          </Labeled>

          <Labeled label="Reason" htmlFor="scope-reason" required
                   hint="Required by the server, not just this form.">
            <input id="scope-reason" className="input" value={sReason}
                   onChange={(e) => setSReason(e.target.value)} />
          </Labeled>

          {scopeNeedsConfirm && (
            <div className="rounded-md border border-danger/40 bg-danger/10 p-3">
              <p className="flex items-center gap-2 text-sm font-medium text-danger">
                <AlertTriangle className="h-4 w-4" />
                This turns “{CONTROLS.find((c) => c.key === sKey)?.label ?? sKey}” off for
                every tenant on the platform.
              </p>
              <p className="mt-1 text-xs text-muted">
                Scope is set to “Whole platform”. Pick a tenant, user or environment above if
                you meant to limit it.
              </p>
              <Labeled
                label={`Type ${sKey} to confirm`}
                htmlFor="scope-confirm"
                required
              >
                <input
                  id="scope-confirm"
                  className="input font-mono"
                  autoComplete="off"
                  value={sConfirm}
                  onChange={(e) => setSConfirm(e.target.value)}
                />
              </Labeled>
            </div>
          )}
        </div>
      </Modal>

      {/* Toggling a control */}
      <ConfirmDialog
        open={!!pending}
        onClose={() => setPending(null)}
        onConfirm={(reason) =>
          pending &&
          write.mutate({
            key: pending.control.key,
            enabled: pending.next,
            note: reason,
            // The server now requires this for a global high-blast disable (S8). The
            // operator has already typed the key into the dialog below; pass it through
            // rather than making them type it twice.
            ...(!pending.next && pending.control.highBlast
              ? { confirm: pending.control.key }
              : {}),
          })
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
