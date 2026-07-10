import { useQuery } from "@tanstack/react-query";
import {
  ArrowRight,
  CalendarCheck,
  CalendarClock,
  Flame,
  Phone,
  TrendingUp,
  Users,
} from "lucide-react";
import { Link } from "react-router-dom";

import { api } from "../api/client";
import EmptyState from "../components/EmptyState";
import ErrorState from "../components/ErrorState";
import KpiCard from "../components/KpiCard";
import ScoreBadge from "../components/ScoreBadge";
import { KpiCardSkeleton } from "../components/Skeleton";
import StatusBadge from "../components/StatusBadge";
import { timeAgo } from "../lib/format";

const STATUS_LABELS: Record<string, string> = {
  new: "New",
  calling: "Calling",
  contacted: "Contacted",
  booked: "Booked",
  transferred: "Transferred",
  callback: "Callback",
  no_answer: "Didn't pick up",
  nurture: "Nurture",
  closed: "Closed",
  dnc: "DNC",
};

export default function Overview() {
  const metrics = useQuery({
    queryKey: ["metrics"],
    queryFn: api.getMetrics,
    refetchInterval: 30000,
  });
  const recent = useQuery({
    queryKey: ["leads", { page: 1 }],
    queryFn: () => api.getLeads({ page: 1 }),
    refetchInterval: 30000,
  });
  const funnel = useQuery({
    queryKey: ["funnel"],
    queryFn: api.getFunnelMetrics,
    refetchInterval: 60000,
  });

  if (metrics.isLoading)
    return (
      <div className="space-y-6">
        <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
          {Array.from({ length: 4 }).map((_, i) => (
            <KpiCardSkeleton key={i} />
          ))}
        </div>
        <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
          {Array.from({ length: 4 }).map((_, i) => (
            <KpiCardSkeleton key={i} />
          ))}
        </div>
      </div>
    );
  if (metrics.isError)
    return (
      <ErrorState
        title="Couldn’t load metrics"
        hint="Is the backend running on :8000?"
        onRetry={metrics.refetch}
      />
    );

  const m = metrics.data!;
  const statusEntries = Object.entries(m.by_status).filter(([, v]) => v > 0);
  const maxStatus = Math.max(1, ...statusEntries.map(([, v]) => v));

  return (
    <div className="space-y-6">
      {/* KPI cards */}
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <KpiCard label="Total leads" value={m.total_leads} icon={<Users className="h-4 w-4" />} />
        <KpiCard
          label="Hot leads"
          value={m.hot}
          accent="text-danger"
          icon={<Flame className="h-4 w-4" />}
          iconTone="text-danger"
        />
        <KpiCard
          label="Booked"
          value={m.booked}
          accent="text-success"
          icon={<CalendarCheck className="h-4 w-4" />}
          iconTone="text-success"
        />
        <KpiCard
          label="Conversion"
          value={`${m.conversion_pct}%`}
          accent="text-accent"
          icon={<TrendingUp className="h-4 w-4" />}
          iconTone="text-accent"
          hint="booked ÷ total"
        />
      </div>
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <KpiCard
          label="Warm"
          value={m.warm}
          accent="text-warning"
          icon={<Flame className="h-4 w-4" />}
          iconTone="text-warning"
        />
        <KpiCard label="Calls today" value={m.calls_today} icon={<Phone className="h-4 w-4" />} />
        <KpiCard
          label="Upcoming appts"
          value={m.appointments_upcoming}
          icon={<CalendarClock className="h-4 w-4" />}
        />
        <KpiCard label="Contacted" value={m.contacted} icon={<Users className="h-4 w-4" />} />
      </div>

      {/* Funnel Metrics */}
      <div className="card p-5">
        <h2 className="section-title mb-4">Conversion Funnel</h2>
        {funnel.isLoading ? (
           <div className="skeleton h-16 w-full rounded-md" />
        ) : funnel.isError ? (
           <p className="text-sm text-danger">Failed to load funnel metrics.</p>
        ) : (
           <div className="flex flex-col sm:flex-row justify-between text-center divide-y sm:divide-y-0 sm:divide-x divide-line">
              <div className="flex-1 px-4 py-2 sm:py-0">
                <p className="text-sm text-faint uppercase tracking-wider font-semibold mb-1">Total Leads</p>
                <p className="text-2xl font-bold text-ink">{funnel.data?.funnel?.total_leads || 0}</p>
              </div>
              <div className="flex-1 px-4 py-2 sm:py-0">
                <p className="text-sm text-faint uppercase tracking-wider font-semibold mb-1">Contacted</p>
                <p className="text-2xl font-bold text-ink">{funnel.data?.funnel?.contacted || 0}</p>
                <p className="text-xs text-accent mt-1 font-medium">{funnel.data?.conversion_rates?.contact_rate}% Rate</p>
              </div>
              <div className="flex-1 px-4 py-2 sm:py-0">
                <p className="text-sm text-faint uppercase tracking-wider font-semibold mb-1">Answered</p>
                <p className="text-2xl font-bold text-ink">{funnel.data?.funnel?.answered || 0}</p>
                <p className="text-xs text-accent mt-1 font-medium">{funnel.data?.conversion_rates?.answer_rate}% Rate</p>
              </div>
              <div className="flex-1 px-4 py-2 sm:py-0">
                <p className="text-sm text-faint uppercase tracking-wider font-semibold mb-1">Qualified</p>
                <p className="text-2xl font-bold text-ink">{funnel.data?.funnel?.qualified || 0}</p>
                <p className="text-xs text-accent mt-1 font-medium">{funnel.data?.conversion_rates?.qualify_rate}% Rate</p>
              </div>
              <div className="flex-1 px-4 py-2 sm:py-0">
                <p className="text-sm text-faint uppercase tracking-wider font-semibold mb-1">Booked</p>
                <p className="text-2xl font-bold text-ink">{funnel.data?.funnel?.booked || 0}</p>
                <p className="text-xs text-accent mt-1 font-medium">{funnel.data?.conversion_rates?.book_rate}% Rate</p>
              </div>
           </div>
        )}
      </div>

      <div className="grid gap-6 lg:grid-cols-3">
        {/* Recent leads */}
        <div className="card lg:col-span-2">
          <div className="flex items-center justify-between border-b border-line px-5 py-4">
            <h2 className="section-title">Recent leads</h2>
            <Link to="/leads" className="link inline-flex items-center gap-1 text-sm">
              View all <ArrowRight className="h-3.5 w-3.5" />
            </Link>
          </div>
          {recent.isLoading ? (
            <div className="space-y-3 p-5">
              {Array.from({ length: 6 }).map((_, i) => (
                <div key={i} className="flex items-center justify-between gap-4">
                  <div className="flex-1 space-y-2">
                    <div className="skeleton h-3 w-40" />
                    <div className="skeleton h-2.5 w-56" />
                  </div>
                  <div className="skeleton h-5 w-16 rounded-full" />
                </div>
              ))}
            </div>
          ) : !recent.data?.results.length ? (
            <div className="px-5 py-8">
              <EmptyState title="No leads yet" icon={<Users className="h-5 w-5" />} />
            </div>
          ) : (
            <ul className="divide-y divide-line">
              {recent.data.results.slice(0, 6).map((l) => (
                <li key={l.id}>
                  <Link
                    to={`/leads/${l.id}`}
                    className="flex items-center justify-between px-5 py-3 transition hover:bg-raised"
                  >
                    <div className="min-w-0">
                      <p className="truncate font-medium text-ink">{l.full_name}</p>
                      <p className="text-xs text-faint">
                        {l.service_interest_display} · {l.phone} · {timeAgo(l.created_at)}
                      </p>
                    </div>
                    <div className="flex items-center gap-2">
                      <ScoreBadge score={l.urgency_score} />
                      <StatusBadge status={l.status} label={l.status_display} />
                    </div>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </div>

        {/* Status breakdown */}
        <div className="card p-5">
          <h2 className="section-title mb-4">Pipeline by status</h2>
          {statusEntries.length === 0 ? (
            <p className="text-sm text-faint">No data yet.</p>
          ) : (
            <div className="space-y-3">
              {statusEntries.map(([k, v]) => (
                <div key={k}>
                  <div className="mb-1 flex justify-between text-xs text-muted">
                    <span>{STATUS_LABELS[k] ?? k}</span>
                    <span className="font-medium text-ink">{v}</span>
                  </div>
                  <div className="h-2 rounded-full bg-raised">
                    <div
                      className="h-2 rounded-full bg-accent"
                      style={{ width: `${(v / maxStatus) * 100}%` }}
                    />
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
