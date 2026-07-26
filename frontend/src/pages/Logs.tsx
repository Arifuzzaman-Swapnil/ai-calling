import { useQuery, keepPreviousData, useMutation } from "@tanstack/react-query";
import {
  Activity,
  AlertTriangle,
  Download,
  PhoneCall,
  ScrollText,
  SlidersHorizontal,
  X,
} from "lucide-react";
import { Fragment, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import {
  api,
  type ActivityLogRow,
  type CallLogRow,
  type LogQuery,
  type SystemLogRow,
} from "../api/client";
import { useAuth } from "../auth/AuthContext";
import EmptyState from "../components/EmptyState";
import ErrorState from "../components/ErrorState";
import Pager from "../components/Pager";
import { RecordingBlock } from "../components/RecordingPlayer";
import { TableSkeleton } from "../components/Skeleton";
import { useToast } from "../components/Toast";
import { apiError } from "../lib/errors";

type Tab = "system" | "activity" | "calls";
const PAGE = 50;

const SINCE_OPTS: { label: string; value: number | undefined }[] = [
  { label: "Last 24h", value: 24 },
  { label: "Last 7 days", value: 24 * 7 },
  { label: "Last 30 days", value: 24 * 30 },
  { label: "All time", value: undefined },
];

/** Friendly alias over logger_name prefixes — see _SOURCE_PREFIXES in api/log_views.py. */
const SOURCE_OPTS = [
  { label: "All sources", value: "" },
  { label: "API", value: "api" },
  { label: "Voice relay", value: "relay" },
  { label: "Worker", value: "worker" },
  { label: "Provider", value: "provider" },
];

const ERROR_CATEGORIES = [
  "TEMPORARY_EXTERNAL_FAILURE", "PERMANENT_EXTERNAL_FAILURE", "RATE_LIMITED",
  "VALIDATION_ERROR", "AUTHENTICATION_FAILURE", "AUTHORIZATION_FAILURE",
  "TENANT_ISOLATION_FAILURE", "POLICY_DENIAL", "CONFLICT",
  "UNKNOWN_EXTERNAL_OUTCOME", "DATA_INTEGRITY_FAILURE", "SECURITY_FAILURE", "INTERNAL_BUG",
];

const LEVEL_CLASS: Record<string, string> = {
  CRITICAL: "bg-danger/15 text-danger",
  ERROR: "bg-danger/15 text-danger",
  WARNING: "bg-warning/15 text-warning",
  INFO: "bg-accent/15 text-accent",
  DEBUG: "bg-raised text-faint",
};

const STATUS_CLASS: Record<string, string> = {
  ended: "bg-success/15 text-success",       // success terminal state (CallStatus.ENDED)
  completed: "bg-success/15 text-success",
  ongoing: "bg-accent/15 text-accent",
  registered: "bg-accent/15 text-accent",
  calling: "bg-accent/15 text-accent",
  no_answer: "bg-warning/15 text-warning",
  failed: "bg-danger/15 text-danger",
  error: "bg-danger/15 text-danger",
};

export default function Logs() {
  const { user } = useAuth();
  const toast = useToast();
  // Seed from the URL (Phase 3 remediation S13). CallDetail links here with
  // `?correlation_id=…` to trace one call across Django, the relay and Celery — but this
  // page used a plain useState("") and never looked, so every one of those links landed on
  // an unfiltered list. A link that silently ignores its own parameter is worse than no
  // link: the operator believes they are looking at one call's trace.
  const [searchParams] = useSearchParams();
  const [tab, setTab] = useState<Tab>(() => {
    const t = searchParams.get("tab");
    return t === "activity" || t === "calls" ? (t as Tab) : "system";
  });
  const [q, setQ] = useState("");
  const [level, setLevel] = useState("");
  const [since, setSince] = useState<number | undefined>(24 * 7);
  // Platform admins default to the all-tenants view (their own tenant is usually null,
  // so a tenant-scoped default would look empty); tenant users always see just their own.
  const [scopeAll, setScopeAll] = useState(!!user?.is_staff);
  const [offset, setOffset] = useState(0);

  // ── advanced filters (Phase 3, P3-06) ──
  // Open the advanced panel when the URL pre-filled one of its fields, so the operator can
  // see WHY the list is filtered rather than wondering where the rest of the rows went.
  const [showAdvanced, setShowAdvanced] = useState(
    () => !!(searchParams.get("correlation_id") || searchParams.get("lead_id") ||
             searchParams.get("call_id") || searchParams.get("tenant_id")),
  );
  const [correlationId, setCorrelationId] = useState(() => searchParams.get("correlation_id") ?? "");
  const [errorCategory, setErrorCategory] = useState("");
  const [source, setSource] = useState("");
  const [action, setAction] = useState("");
  const [provider, setProvider] = useState("");
  const [direction, setDirection] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  // P3-06 names ten filters. These four worked server-side and had no control at all (S13),
  // which put them out of an operator's reach — and the requirement is about what the page
  // can do, not what the API accepts.
  const [tenantId, setTenantId] = useState(() => searchParams.get("tenant_id") ?? "");
  const [leadId, setLeadId] = useState(() => searchParams.get("lead_id") ?? "");
  const [callId, setCallId] = useState(() => searchParams.get("call_id") ?? "");
  const [userFilter, setUserFilter] = useState(() => searchParams.get("user") ?? "");

  // Reset paging whenever a filter or tab changes.
  const resetTo = (fn: () => void) => {
    fn();
    setOffset(0);
  };

  const clearAdvanced = () =>
    resetTo(() => {
      setCorrelationId("");
      setErrorCategory("");
      setSource("");
      setAction("");
      setProvider("");
      setDirection("");
      setFrom("");
      setTo("");
      setTenantId("");
      setLeadId("");
      setCallId("");
      setUserFilter("");
    });

  const advanced: LogQuery = {
    ...(correlationId.trim() ? { correlation_id: correlationId.trim() } : {}),
    ...(errorCategory ? { error_category: errorCategory } : {}),
    ...(source ? { source } : {}),
    ...(action.trim() ? { action: action.trim() } : {}),
    ...(provider ? { provider } : {}),
    ...(direction ? { direction } : {}),
    ...(from ? { from } : {}),
    ...(to ? { to } : {}),
    ...(tenantId.trim() ? { tenant_id: Number(tenantId) } : {}),
    // Lead/call/user resolve differently per table, so send them only where the server can
    // honour them (S13). SystemLog has no lead or call column — those rows are reached by
    // correlation ID — and only AuditLog has an actor. Sending a param the view ignores is
    // what produced the original defect: a control that looks like it filters and does not.
    ...(tab !== "system" && leadId.trim() ? { lead_id: Number(leadId) } : {}),
    ...(tab !== "system" && callId.trim() ? { call_id: Number(callId) } : {}),
    ...(tab === "activity" && userFilter.trim() ? { actor: userFilter.trim() } : {}),
  };
  const activeAdvanced = Object.entries(advanced);

  const base: LogQuery = {
    q: q.trim() || undefined,
    since_hours: since,
    limit: PAGE,
    offset,
    ...advanced,
    ...(user?.is_staff && scopeAll ? { scope: "all" as const } : {}),
  };

  const exportCsv = useMutation({
    mutationFn: () => api.exportLogs(tab, { ...base, limit: undefined, offset: undefined }),
    onSuccess: ({ blob, truncated }) => {
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${tab}-logs.csv`;
      a.click();
      URL.revokeObjectURL(url);
      // The server caps very large exports; saying so beats silently handing over a
      // partial file the operator will treat as complete.
      if (truncated)
        toast.info("Export was capped at the row limit — narrow the date range for the rest.");
      else toast.success("Export downloaded.");
    },
    onError: (e) => toast.error(apiError(e, "Couldn’t export these logs")),
  });

  const tabs: { key: Tab; label: string; icon: typeof Activity }[] = [
    { key: "system", label: "System", icon: AlertTriangle },
    { key: "activity", label: "Activity", icon: Activity },
    { key: "calls", label: "Calls", icon: PhoneCall },
  ];

  return (
    <div className="space-y-5">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-semibold text-ink">
          <ScrollText className="h-6 w-6 text-accent" /> Logs
        </h1>
        <p className="mt-1 text-sm text-muted">
          System errors, the audit trail, and call events — searchable and filterable.
        </p>
      </div>

      {/* Tabs */}
      <div className="flex flex-wrap items-center gap-2">
        {tabs.map((t) => {
          const Icon = t.icon;
          const active = tab === t.key;
          return (
            <button
              key={t.key}
              onClick={() => resetTo(() => setTab(t.key))}
              className={`inline-flex items-center gap-2 rounded-lg px-3 py-1.5 text-sm font-medium transition ${
                active
                  ? "bg-accent/10 text-ink ring-1 ring-inset ring-accent/30"
                  : "text-muted hover:bg-raised hover:text-ink"
              }`}
            >
              <Icon className={`h-4 w-4 ${active ? "text-accent" : "text-faint"}`} />
              {t.label}
            </button>
          );
        })}
      </div>

      {/* Filters */}
      <div className="flex flex-wrap items-center gap-2">
        <input
          className="input max-w-xs"
          placeholder={tab === "calls" ? "Search lead / phone / summary…" : "Search messages…"}
          value={q}
          onChange={(e) => resetTo(() => setQ(e.target.value))}
        />
        {tab === "system" && (
          <select className="select w-auto" value={level} onChange={(e) => resetTo(() => setLevel(e.target.value))}>
            <option value="">All levels</option>
            <option value="CRITICAL">Critical</option>
            <option value="ERROR">Error</option>
            <option value="WARNING">Warning</option>
            <option value="INFO">Info</option>
          </select>
        )}
        <select
          className="select w-auto"
          value={since ?? ""}
          onChange={(e) => resetTo(() => setSince(e.target.value ? Number(e.target.value) : undefined))}
        >
          {SINCE_OPTS.map((o) => (
            <option key={o.label} value={o.value ?? ""}>
              {o.label}
            </option>
          ))}
        </select>
        {user?.is_staff && (
          <label className="chip cursor-pointer select-none">
            <input
              type="checkbox"
              className="accent-accent"
              checked={scopeAll}
              onChange={(e) => resetTo(() => setScopeAll(e.target.checked))}
            />
            All tenants
          </label>
        )}

        <div className="ml-auto flex items-center gap-2">
          <button
            className="btn-outline btn-sm"
            onClick={() => setShowAdvanced((v) => !v)}
            aria-expanded={showAdvanced}
          >
            <SlidersHorizontal className="h-3.5 w-3.5" />
            More filters
            {activeAdvanced.length > 0 && (
              <span className="chip tabular-nums">{activeAdvanced.length}</span>
            )}
          </button>
          <button
            className="btn-outline btn-sm"
            onClick={() => exportCsv.mutate()}
            disabled={exportCsv.isPending}
            title="Download the current view as CSV (redacted; never includes tracebacks)"
          >
            <Download className={`h-3.5 w-3.5 ${exportCsv.isPending ? "animate-spin" : ""}`} />
            {exportCsv.isPending ? "Exporting…" : "Export CSV"}
          </button>
        </div>
      </div>

      {showAdvanced && (
        <div className="card space-y-3 p-4">
          <div className="flex flex-wrap items-center gap-2">
            <input
              className="input max-w-xs"
              placeholder="Correlation ID…"
              aria-label="Correlation ID"
              value={correlationId}
              onChange={(e) => resetTo(() => setCorrelationId(e.target.value))}
            />
            {/* The four P3-06 filters that had no control (S13). Entity ids rather than
                pickers: an operator arrives here from a lead or call page with an id in
                hand, and these are also the fields the deep links pre-fill. */}
            {user?.is_staff && (
              <input
                className="input w-auto"
                type="number"
                min={1}
                placeholder="Tenant ID"
                aria-label="Tenant ID"
                value={tenantId}
                onChange={(e) => resetTo(() => setTenantId(e.target.value))}
              />
            )}
            {tab !== "system" && (
              <>
                <input
                  className="input w-auto"
                  type="number"
                  min={1}
                  placeholder="Lead ID"
                  aria-label="Lead ID"
                  value={leadId}
                  onChange={(e) => resetTo(() => setLeadId(e.target.value))}
                />
                <input
                  className="input w-auto"
                  type="number"
                  min={1}
                  placeholder="Call ID"
                  aria-label="Call ID"
                  value={callId}
                  onChange={(e) => resetTo(() => setCallId(e.target.value))}
                />
              </>
            )}
            {tab === "activity" && (
              <input
                className="input w-auto max-w-[14rem]"
                placeholder="User email…"
                aria-label="User"
                value={userFilter}
                onChange={(e) => resetTo(() => setUserFilter(e.target.value))}
              />
            )}
            {tab === "system" && (
              <span className="text-xs text-muted">
                System rows carry no lead or call column — use the correlation ID to follow one
                call across Django, the relay and Celery.
              </span>
            )}
            {tab === "system" && (
              <>
                <select
                  className="select w-auto"
                  value={source}
                  onChange={(e) => resetTo(() => setSource(e.target.value))}
                >
                  {SOURCE_OPTS.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
                <select
                  className="select w-auto max-w-[16rem]"
                  value={errorCategory}
                  onChange={(e) => resetTo(() => setErrorCategory(e.target.value))}
                >
                  <option value="">All error categories</option>
                  {ERROR_CATEGORIES.map((c) => (
                    <option key={c} value={c}>
                      {c.replace(/_/g, " ").toLowerCase()}
                    </option>
                  ))}
                </select>
              </>
            )}
            {tab === "activity" && (
              <input
                className="input max-w-xs"
                placeholder="Action prefix, e.g. webhook."
                value={action}
                onChange={(e) => resetTo(() => setAction(e.target.value))}
              />
            )}
            {tab === "calls" && (
              <>
                <select
                  className="select w-auto"
                  value={provider}
                  onChange={(e) => resetTo(() => setProvider(e.target.value))}
                >
                  <option value="">All providers</option>
                  <option value="twilio">Twilio</option>
                  <option value="telnyx">Telnyx</option>
                  <option value="retell">Retell</option>
                </select>
                <select
                  className="select w-auto"
                  value={direction}
                  onChange={(e) => resetTo(() => setDirection(e.target.value))}
                >
                  <option value="">Any direction</option>
                  <option value="outbound">Outbound</option>
                  <option value="inbound">Inbound</option>
                </select>
              </>
            )}
          </div>

          <div className="flex flex-wrap items-end gap-2">
            <div>
              <label className="label" htmlFor="from">
                From
              </label>
              <input
                id="from"
                type="date"
                className="input w-auto"
                value={from}
                onChange={(e) => resetTo(() => setFrom(e.target.value))}
              />
            </div>
            <div>
              <label className="label" htmlFor="to">
                To
              </label>
              <input
                id="to"
                type="date"
                className="input w-auto"
                value={to}
                onChange={(e) => resetTo(() => setTo(e.target.value))}
              />
            </div>
            {activeAdvanced.length > 0 && (
              <button className="btn-ghost btn-sm" onClick={clearAdvanced}>
                <X className="h-3.5 w-3.5" /> Clear
              </button>
            )}
          </div>
        </div>
      )}

      {activeAdvanced.length > 0 && !showAdvanced && (
        <div className="flex flex-wrap items-center gap-2">
          {activeAdvanced.map(([k, v]) => (
            <span key={k} className="chip">
              {k.replace(/_/g, " ")}: <span className="text-ink">{String(v)}</span>
            </span>
          ))}
          <button className="btn-ghost btn-sm" onClick={clearAdvanced}>
            <X className="h-3.5 w-3.5" /> Clear
          </button>
        </div>
      )}

      {tab === "system" && (
        <SystemTable params={{ ...base, level: level || undefined }} staff={!!user?.is_staff} offset={offset} setOffset={setOffset} />
      )}
      {tab === "activity" && <ActivityTable params={base} offset={offset} setOffset={setOffset} />}
      {tab === "calls" && <CallsTable params={base} offset={offset} setOffset={setOffset} />}
    </div>
  );
}

/** Copy a correlation id, and offer the one action worth taking with it. */
function TraceCell({ id, callId }: { id: string; callId?: number }) {
  if (!id) return <span className="text-xs text-faint">—</span>;
  return (
    <div className="flex items-center gap-1.5">
      <span className="font-mono text-[11px] text-muted" title={id}>
        {id.slice(0, 8)}…
      </span>
      {callId && (
        <Link to={`/calls/${callId}`} className="text-[11px] text-accent hover:text-accent-hover">
          trace
        </Link>
      )}
    </div>
  );
}

function Badge({ text, cls }: { text: string; cls?: string }) {
  return <span className={`badge ${cls ?? "bg-raised text-faint"}`}>{text}</span>;
}

function fmt(ts: string) {
  return new Date(ts).toLocaleString();
}

function SystemTable({
  params,
  staff,
  offset,
  setOffset,
}: {
  params: LogQuery;
  staff: boolean;
  offset: number;
  setOffset: (n: number) => void;
}) {
  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["logs-system", params],
    queryFn: () => api.getSystemLogs(params),
    placeholderData: keepPreviousData,
  });
  const [open, setOpen] = useState<number | null>(null);

  if (isLoading) return <TableSkeleton rows={8} />;
  if (isError) return <ErrorState title="Couldn’t load system logs" onRetry={refetch} />;
  if (!data || data.count === 0)
    return <EmptyState title="No system logs" hint="Application warnings and errors show up here." icon={<AlertTriangle className="h-5 w-5" />} />;

  return (
    <div className="space-y-1">
      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              <th className="w-24">Level</th>
              <th>Message</th>
              <th className="w-40">Source</th>
              <th className="w-28">Trace</th>
              {staff && <th className="w-32">Tenant</th>}
              <th className="w-44">Time</th>
            </tr>
          </thead>
          <tbody>
            {data.results.map((r: SystemLogRow) => (
              <Fragment key={r.id}>
                <tr
                  className={r.has_traceback && staff ? "cursor-pointer" : ""}
                  onClick={() => r.has_traceback && staff && setOpen(open === r.id ? null : r.id)}
                >
                  <td>
                    <Badge text={r.level} cls={LEVEL_CLASS[r.level]} />
                  </td>
                  <td>
                    <span className="text-ink">{r.message}</span>
                    {r.has_traceback && staff && (
                      <span className="ml-2 text-xs text-accent">{open === r.id ? "hide trace" : "trace"}</span>
                    )}
                  </td>
                  <td className="text-xs text-muted">
                    <span className="font-mono">{r.logger_name || r.module}</span>
                    {r.line ? <span className="text-faint">:{r.line}</span> : null}
                    {r.error_category && (
                      <div className="text-[11px] text-warning">
                        {r.error_category.replace(/_/g, " ").toLowerCase()}
                      </div>
                    )}
                  </td>
                  <td>
                    <TraceCell id={r.correlation_id} />
                  </td>
                  {staff && <td className="text-xs text-muted">{r.tenant?.name ?? "—"}</td>}
                  <td className="whitespace-nowrap text-xs text-faint tabular-nums">{fmt(r.created_at)}</td>
                </tr>
                {open === r.id && r.traceback && (
                  <tr>
                    <td colSpan={staff ? 6 : 5} className="bg-raised/40">
                      <pre className="max-h-72 overflow-auto whitespace-pre-wrap break-words text-xs text-muted">{r.traceback}</pre>
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
      <Pager count={data.count} limit={data.limit} offset={offset} setOffset={setOffset} />
    </div>
  );
}

function ActivityTable({ params, offset, setOffset }: { params: LogQuery; offset: number; setOffset: (n: number) => void }) {
  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["logs-activity", params],
    queryFn: () => api.getActivityLogs(params),
    placeholderData: keepPreviousData,
  });
  if (isLoading) return <TableSkeleton rows={8} />;
  if (isError) return <ErrorState title="Couldn’t load activity log" onRetry={refetch} />;
  if (!data || data.count === 0)
    return <EmptyState title="No activity yet" hint="Security-relevant actions are recorded here." icon={<Activity className="h-5 w-5" />} />;

  return (
    <div className="space-y-1">
      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              <th className="w-48">Action</th>
              <th>Actor</th>
              <th className="w-48">Target</th>
              <th className="w-28">Trace</th>
              <th className="w-32">Tenant</th>
              <th className="w-44">Time</th>
            </tr>
          </thead>
          <tbody>
            {data.results.map((r: ActivityLogRow) => (
              <tr key={r.id}>
                <td>
                  <span className="font-mono text-xs text-accent">{r.action}</span>
                </td>
                <td className="text-sm text-muted">
                  {r.actor ?? "system"}
                  {r.ip ? <span className="text-faint"> · {r.ip}</span> : null}
                </td>
                <td className="text-xs text-muted">{r.target_type ? `${r.target_type}#${r.target_id}` : "—"}</td>
                <td>
                  <TraceCell id={r.correlation_id} />
                </td>
                <td className="text-xs text-muted">{r.tenant?.name ?? "—"}</td>
                <td className="whitespace-nowrap text-xs text-faint tabular-nums">{fmt(r.created_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <Pager count={data.count} limit={data.limit} offset={offset} setOffset={setOffset} />
    </div>
  );
}

function CallsTable({ params, offset, setOffset }: { params: LogQuery; offset: number; setOffset: (n: number) => void }) {
  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["logs-calls", params],
    queryFn: () => api.getCallLogs(params),
    placeholderData: keepPreviousData,
  });
  const [open, setOpen] = useState<number | null>(null);
  if (isLoading) return <TableSkeleton rows={8} />;
  if (isError) return <ErrorState title="Couldn’t load call log" onRetry={refetch} />;
  if (!data || data.count === 0)
    return <EmptyState title="No calls yet" hint="Outbound and inbound call events appear here." icon={<PhoneCall className="h-5 w-5" />} />;

  return (
    <div className="space-y-1">
      <p className="px-1 text-xs text-faint">Every call across your leads — click a row to play its recording.</p>
      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              <th>Lead</th>
              <th className="w-28">Type</th>
              <th className="w-28">Status</th>
              <th className="w-28">Disposition</th>
              <th className="w-20">Dur.</th>
              <th className="w-28">Trace</th>
              <th className="w-40">Time</th>
              <th className="w-28">Recording</th>
            </tr>
          </thead>
          <tbody>
            {data.results.map((r: CallLogRow) => (
              <Fragment key={r.id}>
                <tr className="cursor-pointer" onClick={() => setOpen(open === r.id ? null : r.id)}>
                  <td>
                    <span className="text-ink">{r.lead?.name || "—"}</span>
                    {r.lead?.phone && <span className="ml-2 text-xs text-faint">{r.lead.phone}</span>}
                    {r.summary && <div className="truncate text-xs text-muted">{r.summary}</div>}
                  </td>
                  <td className="text-xs text-muted">{r.call_type || "—"}</td>
                  <td>
                    <Badge text={r.status || "—"} cls={STATUS_CLASS[r.status]} />
                  </td>
                  <td className="text-xs text-muted">{r.disposition || "—"}</td>
                  <td className="text-xs tabular-nums text-muted">{r.duration_seconds ? `${r.duration_seconds}s` : "—"}</td>
                  <td>
                    <TraceCell id={r.correlation_id} callId={r.id} />
                  </td>
                  <td className="whitespace-nowrap text-xs text-faint tabular-nums">{fmt(r.created_at)}</td>
                  <td>
                    {r.has_recording ? (
                      <span className="badge bg-accent/15 text-accent">▶ audio</span>
                    ) : r.recording_status === "pending" ? (
                      <span className="text-xs text-muted">processing…</span>
                    ) : (
                      <span className="text-xs text-faint">none</span>
                    )}
                  </td>
                </tr>
                {open === r.id && (
                  <tr>
                    <td colSpan={8} className="bg-raised/30">
                      <div className="flex flex-col gap-2 p-1">
                        <RecordingBlock call={r} />
                        {r.lead && (
                          <Link to={`/leads/${r.lead.id}`} className="text-xs text-accent hover:text-accent-hover">
                            Open lead →
                          </Link>
                        )}
                      </div>
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
      <Pager count={data.count} limit={data.limit} offset={offset} setOffset={setOffset} />
    </div>
  );
}
