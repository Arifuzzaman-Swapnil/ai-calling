import { keepPreviousData, useQuery } from "@tanstack/react-query";
import {
  Activity,
  AlertTriangle,
  ChevronDown,
  ChevronRight,
  PhoneCall,
  RefreshCw,
  ScrollText,
  Search,
} from "lucide-react";
import { Fragment, useEffect, useMemo, useState } from "react";

import { api, type LogPage, type LogParams } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import ErrorState from "../components/ErrorState";
import Spinner from "../components/Spinner";
import { formatDate, timeAgo } from "../lib/format";

type Tab = "system" | "activity" | "calls";

const TABS: { key: Tab; label: string; icon: typeof ScrollText }[] = [
  { key: "system", label: "System & errors", icon: AlertTriangle },
  { key: "activity", label: "Activity", icon: Activity },
  { key: "calls", label: "Calls", icon: PhoneCall },
];

const LEVEL_CLS: Record<string, string> = {
  CRITICAL: "bg-danger/15 text-danger",
  ERROR: "bg-danger/15 text-danger",
  WARNING: "bg-warning/15 text-warning",
  INFO: "bg-accent/15 text-accent",
  DEBUG: "bg-muted/15 text-muted",
};

const SINCE_OPTS = [
  { label: "Last hour", value: 1 },
  { label: "Last 24h", value: 24 },
  { label: "Last 7 days", value: 168 },
  { label: "All time", value: 0 },
];

const LIMIT = 50;

function fmtDuration(s: number | null): string {
  if (s == null) return "—";
  return `${Math.floor(s / 60)}m ${s % 60}s`;
}

export default function Logs() {
  const { user } = useAuth();
  const isStaff = !!user?.is_staff;

  const [tab, setTab] = useState<Tab>("system");
  const [rawQ, setRawQ] = useState("");
  const [q, setQ] = useState("");
  const [level, setLevel] = useState("");
  const [since, setSince] = useState(24);
  const [allTenants, setAllTenants] = useState(false);
  const [offset, setOffset] = useState(0);
  const [expanded, setExpanded] = useState<number | null>(null);

  // Debounce the search box.
  useEffect(() => {
    const t = setTimeout(() => setQ(rawQ.trim()), 400);
    return () => clearTimeout(t);
  }, [rawQ]);

  // Any filter change resets to the first page.
  useEffect(() => {
    setOffset(0);
  }, [tab, q, level, since, allTenants]);

  const params: LogParams = useMemo(() => {
    const p: LogParams = { limit: LIMIT, offset };
    if (q) p.q = q;
    if (since) p.since_hours = since;
    if (isStaff && allTenants) p.scope = "all";
    if (tab === "system" && level) p.level = level;
    return p;
  }, [tab, q, level, since, allTenants, offset, isStaff]);

  const { data, isLoading, isError, refetch, isFetching } = useQuery({
    queryKey: ["logs", tab, params],
    queryFn: (): Promise<LogPage<any>> =>
      tab === "system"
        ? api.getSystemLogs(params)
        : tab === "activity"
          ? api.getActivityLogs(params)
          : api.getCallLogs(params),
    placeholderData: keepPreviousData,
  });

  const rows: any[] = data?.results ?? [];
  const count = data?.count ?? 0;
  const showTenant = isStaff && allTenants;

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="page-title flex items-center gap-2">
            <ScrollText className="h-6 w-6 text-accent" /> Logs
          </h1>
          <p className="page-subtitle">
            Application errors, activity trail, and call events{" "}
            {showTenant ? "across all tenants" : "for your workspace"}.
          </p>
        </div>
        <button onClick={() => refetch()} disabled={isFetching} className="btn-ghost btn-sm">
          <RefreshCw className={`h-4 w-4 ${isFetching ? "animate-spin" : ""}`} />
          Refresh
        </button>
      </div>

      {/* Tabs */}
      <div className="flex flex-wrap gap-1 border-b border-line">
        {TABS.map((t) => {
          const Icon = t.icon;
          const active = tab === t.key;
          return (
            <button
              key={t.key}
              onClick={() => setTab(t.key)}
              className={`-mb-px flex items-center gap-2 border-b-2 px-4 py-2 text-sm font-medium transition ${
                active
                  ? "border-accent text-ink"
                  : "border-transparent text-muted hover:text-ink"
              }`}
            >
              <Icon className="h-4 w-4" />
              {t.label}
            </button>
          );
        })}
      </div>

      {/* Filters */}
      <div className="flex flex-wrap items-center gap-3">
        <div className="relative flex-1 min-w-[220px]">
          <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-faint" />
          <input
            className="input pl-9"
            placeholder="Search…"
            value={rawQ}
            onChange={(e) => setRawQ(e.target.value)}
          />
        </div>
        {tab === "system" && (
          <select className="input w-auto" value={level} onChange={(e) => setLevel(e.target.value)}>
            <option value="">All levels</option>
            <option value="CRITICAL">Critical</option>
            <option value="ERROR">Error</option>
            <option value="WARNING">Warning</option>
            <option value="INFO">Info</option>
          </select>
        )}
        <select
          className="input w-auto"
          value={since}
          onChange={(e) => setSince(Number(e.target.value))}
        >
          {SINCE_OPTS.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
        {isStaff && (
          <label className="flex items-center gap-2 text-sm text-muted">
            <input
              type="checkbox"
              checked={allTenants}
              onChange={(e) => setAllTenants(e.target.checked)}
            />
            All tenants
          </label>
        )}
      </div>

      {/* Body */}
      {isLoading ? (
        <Spinner />
      ) : isError ? (
        <ErrorState title="Could not load logs" onRetry={refetch} />
      ) : rows.length === 0 ? (
        <div className="card p-10 text-center text-muted">
          <ScrollText className="mx-auto mb-3 h-8 w-8 text-faint" />
          No log entries match these filters.
        </div>
      ) : (
        <div className="card overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="border-b border-line bg-base text-left text-xs uppercase tracking-wide text-faint">
                {tab === "system" && (
                  <tr>
                    <th className="px-4 py-2.5">Level</th>
                    <th className="px-4 py-2.5">When</th>
                    <th className="px-4 py-2.5">Source</th>
                    <th className="px-4 py-2.5">Message</th>
                    {showTenant && <th className="px-4 py-2.5">Tenant</th>}
                  </tr>
                )}
                {tab === "activity" && (
                  <tr>
                    <th className="px-4 py-2.5">When</th>
                    <th className="px-4 py-2.5">Actor</th>
                    <th className="px-4 py-2.5">Action</th>
                    <th className="px-4 py-2.5">Target</th>
                    <th className="px-4 py-2.5">IP</th>
                    {showTenant && <th className="px-4 py-2.5">Tenant</th>}
                  </tr>
                )}
                {tab === "calls" && (
                  <tr>
                    <th className="px-4 py-2.5">When</th>
                    <th className="px-4 py-2.5">Lead</th>
                    <th className="px-4 py-2.5">Provider</th>
                    <th className="px-4 py-2.5">Status</th>
                    <th className="px-4 py-2.5">Disposition</th>
                    <th className="px-4 py-2.5">Duration</th>
                    {showTenant && <th className="px-4 py-2.5">Tenant</th>}
                  </tr>
                )}
              </thead>
              <tbody className="divide-y divide-line">
                {rows.map((r) => {
                  if (tab === "system") {
                    const open = expanded === r.id;
                    const hasTb = !!r.traceback;
                    return (
                      <Fragment key={r.id}>
                        <tr
                          className={hasTb ? "cursor-pointer hover:bg-raised" : ""}
                          onClick={() => hasTb && setExpanded(open ? null : r.id)}
                        >
                          <td className="px-4 py-2.5">
                            <span className={`badge ${LEVEL_CLS[r.level] ?? "bg-muted/15 text-muted"}`}>
                              {r.level}
                            </span>
                          </td>
                          <td className="whitespace-nowrap px-4 py-2.5 text-muted" title={formatDate(r.created_at)}>
                            {timeAgo(r.created_at)}
                          </td>
                          <td className="px-4 py-2.5 text-faint">
                            <span className="font-mono text-xs">{r.logger_name}</span>
                            {r.line ? <span className="text-faint">:{r.line}</span> : null}
                          </td>
                          <td className="px-4 py-2.5 text-ink">
                            <div className="flex items-start gap-1.5">
                              {hasTb &&
                                (open ? (
                                  <ChevronDown className="mt-0.5 h-3.5 w-3.5 shrink-0 text-faint" />
                                ) : (
                                  <ChevronRight className="mt-0.5 h-3.5 w-3.5 shrink-0 text-faint" />
                                ))}
                              <span className="break-words">{r.message}</span>
                            </div>
                          </td>
                          {showTenant && (
                            <td className="px-4 py-2.5 text-muted">{r.tenant?.name ?? "—"}</td>
                          )}
                        </tr>
                        {open && (
                          <tr>
                            <td colSpan={showTenant ? 5 : 4} className="bg-base px-4 py-3">
                              <pre className="max-h-80 overflow-auto whitespace-pre-wrap rounded-lg bg-surface p-3 text-xs text-muted">
                                {r.traceback}
                              </pre>
                            </td>
                          </tr>
                        )}
                      </Fragment>
                    );
                  }
                  if (tab === "activity") {
                    return (
                      <tr key={r.id} className="hover:bg-raised">
                        <td className="whitespace-nowrap px-4 py-2.5 text-muted" title={formatDate(r.created_at)}>
                          {timeAgo(r.created_at)}
                        </td>
                        <td className="px-4 py-2.5 text-ink">{r.actor ?? "system"}</td>
                        <td className="px-4 py-2.5">
                          <span className="font-mono text-xs text-accent">{r.action}</span>
                        </td>
                        <td className="px-4 py-2.5 text-muted">
                          {r.target_type ? `${r.target_type} ${r.target_id}` : "—"}
                        </td>
                        <td className="px-4 py-2.5 text-faint">{r.ip ?? "—"}</td>
                        {showTenant && (
                          <td className="px-4 py-2.5 text-muted">{r.tenant?.name ?? "—"}</td>
                        )}
                      </tr>
                    );
                  }
                  return (
                    <tr key={r.id} className="hover:bg-raised">
                      <td className="whitespace-nowrap px-4 py-2.5 text-muted" title={formatDate(r.created_at)}>
                        {timeAgo(r.created_at)}
                      </td>
                      <td className="px-4 py-2.5 text-ink">
                        {r.lead ? (
                          <>
                            {r.lead.name}
                            <span className="ml-1 text-xs text-faint">{r.lead.phone}</span>
                          </>
                        ) : (
                          "—"
                        )}
                      </td>
                      <td className="px-4 py-2.5 text-muted">{r.provider}</td>
                      <td className="px-4 py-2.5 text-muted">{r.status || "—"}</td>
                      <td className="px-4 py-2.5 text-muted">{r.disposition || "—"}</td>
                      <td className="px-4 py-2.5 text-faint">{fmtDuration(r.duration_seconds)}</td>
                      {showTenant && (
                        <td className="px-4 py-2.5 text-muted">{r.tenant?.name ?? "—"}</td>
                      )}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          {/* Pagination */}
          <div className="flex items-center justify-between border-t border-line px-4 py-3 text-sm text-muted">
            <span>
              {count === 0
                ? "0 entries"
                : `${offset + 1}–${Math.min(offset + LIMIT, count)} of ${count}`}
            </span>
            <div className="flex gap-2">
              <button
                className="btn-ghost btn-sm"
                disabled={offset === 0}
                onClick={() => setOffset(Math.max(0, offset - LIMIT))}
              >
                Prev
              </button>
              <button
                className="btn-ghost btn-sm"
                disabled={offset + LIMIT >= count}
                onClick={() => setOffset(offset + LIMIT)}
              >
                Next
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
