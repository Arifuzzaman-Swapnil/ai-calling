import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  AlertTriangle,
  Boxes,
  Calendar,
  Cpu,
  Database,
  GitCompareArrows,
  HeartPulse,
  HelpCircle,
  Phone,
  RefreshCw,
  Server,
  Sparkles,
  Timer,
  Zap,
  type LucideIcon,
} from "lucide-react";
import { Fragment, useState } from "react";

import { api, type HealthComponent, type HealthState } from "../../api/client";
import Card from "../../components/Card";
import ErrorState from "../../components/ErrorState";
import { DetailRow } from "../../components/Field";
import { TableSkeleton } from "../../components/Skeleton";
import { StatePill } from "../../components/StatePill";
import { useToast } from "../../components/Toast";
import { apiError } from "../../lib/errors";

/** Identity for every component the backend can report, plus grouping. */
const COMPONENTS: Record<string, { label: string; icon: LucideIcon; group: string }> = {
  django_api: { label: "Django API", icon: Server, group: "Core" },
  postgres: { label: "PostgreSQL", icon: Database, group: "Core" },
  redis: { label: "Redis", icon: Zap, group: "Core" },
  celery_worker: { label: "Celery worker", icon: Cpu, group: "Background work" },
  celery_beat: { label: "Celery Beat", icon: Timer, group: "Background work" },
  relay: { label: "FastAPI relay", icon: Activity, group: "Core" },
  object_storage: { label: "Object storage", icon: Boxes, group: "Core" },
  telephony_twilio: { label: "Twilio", icon: Phone, group: "Providers" },
  telephony_telnyx: { label: "Telnyx", icon: Phone, group: "Providers" },
  // Retell is a supported voice provider (settings.RETELL, VOICE_PROVIDER=retell) and had
  // no row here at all, so a platform running on it showed no carrier status whatsoever (S10).
  telephony_retell: { label: "Retell", icon: Phone, group: "Providers" },
  openai: { label: "OpenAI", icon: Sparkles, group: "Providers" },
  google_calendar: { label: "Google Calendar", icon: Calendar, group: "Providers" },
};

const GROUPS = ["Core", "Background work", "Providers", "Other"];

/** Title-cases a component name the table has no entry for, e.g. "new_probe" → "New probe". */
function fallbackLabel(name: string) {
  const s = name.replace(/_/g, " ");
  return s.charAt(0).toUpperCase() + s.slice(1);
}

// The pill already states the word ("Degraded"); the title must add information, not repeat it.
const OVERALL_COPY: Record<HealthState, { title: string; hint: string; tone: string }> = {
  healthy: {
    title: "All systems normal",
    hint: "Every required dependency responded normally.",
    tone: "border-success/30 bg-success/5 text-success",
  },
  degraded: {
    title: "Running with problems",
    hint: "Something is impaired or unconfigured. Calls may still work — check the rows below.",
    tone: "border-warning/30 bg-warning/5 text-warning",
  },
  unavailable: {
    title: "A required dependency is down",
    hint: "Expect failed calls and queued background work until it recovers.",
    tone: "border-danger/30 bg-danger/5 text-danger",
  },
  unknown: {
    title: "Platform state could not be determined",
    hint: "The probes did not return a usable verdict.",
    tone: "border-line bg-raised/40 text-muted",
  },
};

/** `unknown` means "not probed", which is alarming as a bare word — say why instead. */
const REASON_COPY: Record<string, string> = {
  not_configured: "Not configured",
  not_implemented: "Not implemented",
  timeout: "Timed out",
  disabled: "Disabled",
};

function labelFor(c: HealthComponent): string {
  if (c.state !== "unknown") return "";
  const reason = String(c.meta?.reason ?? "");
  return REASON_COPY[reason] ?? "";
}

function latencyTone(ms: number | null): string {
  if (ms === null) return "text-faint";
  if (ms < 200) return "text-muted";
  if (ms < 1000) return "text-warning";
  return "text-danger";
}

function fmt(ts?: string) {
  return ts ? new Date(ts).toLocaleString() : "—";
}

export default function Health() {
  const toast = useToast();
  const qc = useQueryClient();
  const [open, setOpen] = useState<string | null>(null);

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["health-overview"],
    queryFn: () => api.healthOverview(),
    // An incident console that shows a stale board is worse than useless.
    refetchInterval: 30_000,
  });

  const recheck = useMutation({
    mutationFn: () => api.healthOverview(true),
    onSuccess: (fresh) => {
      qc.setQueryData(["health-overview"], fresh);
      toast.success("Checks re-run.");
    },
    onError: (e) => toast.error(apiError(e, "Couldn’t re-run the checks")),
  });

  const byName = new Map((data?.components ?? []).map((c) => [c.component, c]));
  const release = data?.release ?? {};
  const skew =
    !!release.git_sha && !!release.relay_git_sha && release.git_sha !== release.relay_git_sha;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="flex items-center gap-2 text-2xl font-semibold text-ink">
            <HeartPulse className="h-6 w-6 text-accent" /> System health
          </h1>
          <p className="mt-1 text-sm text-muted">
            Live dependency status for the platform. Refreshes every 30 seconds.
          </p>
        </div>
        <div className="flex items-center gap-2">
          {data && (
            <span className="chip tabular-nums">
              {data.cached ? "cached" : "live"} · {fmt(data.generated_at)}
            </span>
          )}
          <button
            className="btn-outline btn-sm"
            onClick={() => recheck.mutate()}
            disabled={recheck.isPending}
          >
            <RefreshCw className={`h-3.5 w-3.5 ${recheck.isPending ? "animate-spin" : ""}`} />
            {recheck.isPending ? "Checking…" : "Re-run checks"}
          </button>
        </div>
      </div>

      {isLoading ? (
        <TableSkeleton rows={8} />
      ) : isError ? (
        <ErrorState title="Couldn’t load system health" onRetry={refetch} />
      ) : !data ? (
        <ErrorState title="No health data returned" onRetry={refetch} />
      ) : (
        <>
          {/* The single most important signal, made the most prominent thing on the page. */}
          <div
            className={`flex items-start gap-3 rounded-xl border p-5 ${OVERALL_COPY[data.overall].tone}`}
          >
            <StatePill state={data.overall} />
            <div className="min-w-0">
              <p className="font-semibold text-ink">{OVERALL_COPY[data.overall].title}</p>
              <p className="mt-0.5 text-sm text-muted">{OVERALL_COPY[data.overall].hint}</p>
            </div>
          </div>

          <Card title="Release" icon={<GitCompareArrows className="h-4 w-4" />}>
            {skew && (
              <div className="mb-4 flex items-start gap-2 rounded-lg border border-warning/30 bg-warning/5 px-3 py-2 text-sm text-warning">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                <div>
                  <p className="font-medium">Version skew between Django and the relay.</p>
                  <p className="mt-0.5 text-xs text-muted">
                    They share the TwiML and tool contract — a mismatch causes calls to fail in
                    confusing ways. Redeploy both at the same SHA.
                  </p>
                </div>
              </div>
            )}
            <div className="grid gap-x-8 sm:grid-cols-2">
              <div className="divide-y divide-line">
                <DetailRow label="Environment" value={release.environment} />
                <DetailRow label="Service" value={release.service} />
                <DetailRow label="Release version" value={release.release_version} mono />
              </div>
              <div className="divide-y divide-line">
                <DetailRow label="API build" value={release.git_sha} mono />
                <DetailRow label="Relay build" value={release.relay_git_sha} mono />
                <DetailRow label="Built at" value={fmt(release.build_time)} />
                {/* Distinct from "Built at": an image can be built days before it runs, and
                    during an incident the question is when THIS process started (S11). */}
                <DetailRow label="Serving since" value={fmt(release.started_at)} />
              </div>
            </div>
          </Card>

          {GROUPS.map((group) => {
            const names = Object.keys(COMPONENTS).filter((n) => COMPONENTS[n].group === group);
            // "Other" collects anything the backend reported that this table has no entry
            // for. Without it an unrecognised component is dropped from the page entirely
            // (S10) — which is how a crashed probe managed to be invisible while the rollup
            // still read Healthy. A row we cannot label is far better than a missing one.
            const extras =
              group === "Other"
                ? (data.components ?? [])
                    .map((c) => c.component)
                    .filter((n) => !(n in COMPONENTS))
                : [];
            const rows = [...names, ...extras]
              .map((n) => byName.get(n))
              .filter(Boolean) as HealthComponent[];
            if (!rows.length) return null;
            return (
              <div key={group} className="space-y-1">
                <h2 className="section-title px-1">{group}</h2>
                <div className="table-wrap">
                  <table className="table">
                    <thead>
                      <tr>
                        <th>Component</th>
                        <th className="w-36">State</th>
                        <th>Detail</th>
                        <th className="w-28">Latency</th>
                        <th className="w-44">Checked</th>
                      </tr>
                    </thead>
                    <tbody>
                      {rows.map((c) => {
                        const meta = COMPONENTS[c.component] ?? {
                          label: fallbackLabel(c.component),
                          icon: HelpCircle,
                          group: "Other",
                        };
                        const Icon = meta.icon;
                        const hasMeta = Object.keys(c.meta ?? {}).length > 0;
                        return (
                          <Fragment key={c.component}>
                            <tr
                              className={hasMeta ? "cursor-pointer" : ""}
                              onClick={() =>
                                hasMeta && setOpen(open === c.component ? null : c.component)
                              }
                            >
                              <td>
                                <span className="flex items-center gap-2 text-ink">
                                  <Icon className="h-4 w-4 text-faint" />
                                  {meta.label}
                                </span>
                              </td>
                              <td>
                                <StatePill state={c.state} label={labelFor(c) || undefined} />
                              </td>
                              <td className="text-xs text-muted">{c.detail || "—"}</td>
                              <td
                                className={`text-xs tabular-nums ${latencyTone(c.latency_ms)}`}
                              >
                                {c.latency_ms === null ? "—" : `${c.latency_ms} ms`}
                              </td>
                              <td className="whitespace-nowrap text-xs text-faint tabular-nums">
                                {fmt(c.checked_at)}
                              </td>
                            </tr>
                            {open === c.component && hasMeta && (
                              <tr>
                                <td colSpan={5} className="bg-raised/30">
                                  <div className="divide-y divide-line p-3">
                                    {Object.entries(c.meta).map(([k, v]) => (
                                      <DetailRow key={k} label={k} value={String(v)} />
                                    ))}
                                  </div>
                                </td>
                              </tr>
                            )}
                          </Fragment>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </div>
            );
          })}
        </>
      )}
    </div>
  );
}
