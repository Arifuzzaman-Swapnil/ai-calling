import { useQuery, keepPreviousData } from "@tanstack/react-query";
import { Activity, AlertTriangle, PhoneCall, ScrollText } from "lucide-react";
import { Fragment, useState } from "react";
import { Link } from "react-router-dom";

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
import { RecordingBlock } from "../components/RecordingPlayer";
import { TableSkeleton } from "../components/Skeleton";

type Tab = "system" | "activity" | "calls";
const PAGE = 50;

const SINCE_OPTS: { label: string; value: number | undefined }[] = [
  { label: "Last 24h", value: 24 },
  { label: "Last 7 days", value: 24 * 7 },
  { label: "Last 30 days", value: 24 * 30 },
  { label: "All time", value: undefined },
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
  const [tab, setTab] = useState<Tab>("system");
  const [q, setQ] = useState("");
  const [level, setLevel] = useState("");
  const [since, setSince] = useState<number | undefined>(24 * 7);
  // Platform admins default to the all-tenants view (their own tenant is usually null,
  // so a tenant-scoped default would look empty); tenant users always see just their own.
  const [scopeAll, setScopeAll] = useState(!!user?.is_staff);
  const [offset, setOffset] = useState(0);

  // Reset paging whenever a filter or tab changes.
  const resetTo = (fn: () => void) => {
    fn();
    setOffset(0);
  };

  const base: LogQuery = {
    q: q.trim() || undefined,
    since_hours: since,
    limit: PAGE,
    offset,
    ...(user?.is_staff && scopeAll ? { scope: "all" as const } : {}),
  };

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
      </div>

      {tab === "system" && (
        <SystemTable params={{ ...base, level: level || undefined }} staff={!!user?.is_staff} offset={offset} setOffset={setOffset} />
      )}
      {tab === "activity" && <ActivityTable params={base} offset={offset} setOffset={setOffset} />}
      {tab === "calls" && <CallsTable params={base} offset={offset} setOffset={setOffset} />}
    </div>
  );
}

function Pager({
  count,
  limit,
  offset,
  setOffset,
}: {
  count: number;
  limit: number;
  offset: number;
  setOffset: (n: number) => void;
}) {
  const from = count === 0 ? 0 : offset + 1;
  const to = Math.min(offset + limit, count);
  return (
    <div className="flex items-center justify-between px-1 py-2 text-xs text-muted">
      <span className="tabular-nums">
        {from}–{to} of {count}
      </span>
      <div className="flex gap-2">
        <button className="btn-outline btn-sm" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - limit))}>
          Prev
        </button>
        <button className="btn-outline btn-sm" disabled={to >= count} onClick={() => setOffset(offset + limit)}>
          Next
        </button>
      </div>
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
                  </td>
                  {staff && <td className="text-xs text-muted">{r.tenant?.name ?? "—"}</td>}
                  <td className="whitespace-nowrap text-xs text-faint tabular-nums">{fmt(r.created_at)}</td>
                </tr>
                {open === r.id && r.traceback && (
                  <tr>
                    <td colSpan={staff ? 5 : 4} className="bg-raised/40">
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
                    <td colSpan={7} className="bg-raised/30">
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
