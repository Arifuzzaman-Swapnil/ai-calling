import { useQuery } from "@tanstack/react-query";
import {
  ArrowRight,
  CalendarCheck,
  CalendarClock,
  Download,
  Flame,
  Phone,
  Sparkles,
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
import { useToast } from "../components/Toast";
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

      <ConversionFunnel />

      <BrainComparison />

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


// Phase 2 T1.2 — OpenAI-vs-Gemini comparison on real calls (hidden until calls are brain-attributed).
function BrainComparison() {
  const { data, isLoading } = useQuery({
    queryKey: ["metrics-by-brain"],
    queryFn: api.metricsByBrain,
    refetchInterval: 30000,
  });
  if (isLoading || !data || data.length === 0) return null;
  const label = (p: string) => (p === "gemini" ? "Gemini" : p === "openai" ? "OpenAI" : p);

  return (
    <div className="card p-5">
      <div className="mb-1 flex items-center gap-2">
        <Sparkles className="h-4 w-4 text-accent" />
        <h2 className="section-title">AI brain performance</h2>
      </div>
      <p className="mb-4 text-xs text-muted">
        OpenAI vs Gemini on your real calls — booking rate, quality, and speed.
      </p>
      <div className="grid gap-4 sm:grid-cols-2">
        {data.map((r) => (
          <div key={r.brain_provider} className="rounded-xl border border-line bg-surface p-4">
            <div className="mb-3 flex items-center justify-between">
              <span className="badge bg-accent/10 text-accent">{label(r.brain_provider)}</span>
              <span className="text-xs text-faint tabular-nums">{r.calls} call{r.calls === 1 ? "" : "s"}</span>
            </div>
            <div className="space-y-2">
              <MeterRow label="Booking rate" value={`${Math.round(r.booking_rate * 100)}%`} bar={r.booking_rate} />
              <MeterRow
                label="Avg QA score"
                value={r.avg_ai_score != null ? String(r.avg_ai_score) : "—"}
                bar={r.avg_ai_score != null ? r.avg_ai_score / 100 : 0}
              />
              <StatRow label="Avg reply latency" value={r.avg_llm_latency_ms != null ? `${r.avg_llm_latency_ms} ms` : "—"} />
              <StatRow label="Avg call length" value={r.avg_duration_seconds != null ? `${Math.round(r.avg_duration_seconds)}s` : "—"} />
              <StatRow label="Hallucination rate" value={`${Math.round(r.hallucination_rate * 100)}%`} />
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

function MeterRow({ label, value, bar }: { label: string; value: string; bar: number }) {
  return (
    <div>
      <div className="mb-1 flex justify-between text-xs text-muted">
        <span>{label}</span>
        <span className="font-medium text-ink tabular-nums">{value}</span>
      </div>
      <div className="h-2 rounded-full bg-raised">
        <div className="h-2 rounded-full bg-accent" style={{ width: `${Math.min(100, Math.max(0, bar * 100))}%` }} />
      </div>
    </div>
  );
}

function StatRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex justify-between text-xs">
      <span className="text-muted">{label}</span>
      <span className="font-medium text-ink tabular-nums">{value}</span>
    </div>
  );
}


function ConversionFunnel() {
  const toast = useToast();
  // Keep the funnel in sync with the KPI cards + recent leads (both 30s) — it drifted before (T4.2).
  const { data, isLoading } = useQuery({ queryKey: ["funnel"], queryFn: api.getFunnel, refetchInterval: 30000 });

  async function downloadCsv() {
    try {
      const blob = await api.exportCsv("leads");
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "leads_export.csv";
      a.click();
      URL.revokeObjectURL(url);
    } catch {
      toast.error("Couldn’t export the CSV — please try again.");
    }
  }

  const stages = [
    { key: "total_leads", label: "Leads", rate: null },
    { key: "contacted", label: "Contacted", rate: "contact_rate" },
    { key: "answered", label: "Answered", rate: "answer_rate" },
    { key: "qualified", label: "Qualified", rate: "qualify_rate" },
    { key: "booked", label: "Booked", rate: "book_rate" },
  ] as const;

  return (
    <div className="card p-5">
      <div className="mb-4 flex items-center justify-between">
        <h2 className="section-title">Conversion funnel</h2>
        <button className="btn-outline btn-sm" onClick={downloadCsv}>
          <Download className="h-3.5 w-3.5" /> Export leads CSV
        </button>
      </div>
      {isLoading || !data ? (
        <div className="skeleton h-24 w-full" />
      ) : (
        <div className="space-y-2.5">
          {stages.map((s) => {
            const n = data.funnel[s.key];
            const top = data.funnel.total_leads || 1;
            const pct = Math.round((n / top) * 100);
            const conv = s.rate ? data.conversion_rates[s.rate] : null;
            return (
              <div key={s.key}>
                <div className="mb-1 flex items-center justify-between text-xs">
                  <span className="text-muted">{s.label}</span>
                  <span className="tabular-nums text-ink">
                    {n}
                    {conv != null && <span className="ml-2 text-faint">{conv}% of prev</span>}
                  </span>
                </div>
                <div className="h-2.5 rounded-full bg-raised">
                  <div className="h-2.5 rounded-full bg-accent-grad" style={{ width: `${Math.max(pct, 2)}%` }} />
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
