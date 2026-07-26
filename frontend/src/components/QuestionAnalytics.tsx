/**
 * Question performance (roadmap P4-21).
 *
 * Answers one question: is each question earning its place on the call, or is it friction?
 *
 * Two rules shape the presentation:
 *
 * 1. **Rates below the sample threshold are noise, and shown as such.** A question asked
 *    three times with one refusal is not "33% refusal" — it is "not enough data". Those rows
 *    are dimmed and their percentages replaced, rather than hidden, because "we don't know
 *    yet" is itself worth seeing.
 *
 * 2. **Recommendations are suggestions with evidence, never actions.** P4-21 ends with
 *    "never change production questions automatically without approval", so each one names
 *    what it saw and links to the question — the user decides.
 *
 * Bars are inline CSS rather than a chart library: the project has none, and a dependency
 * for eight horizontal bars would be a poor trade.
 */
import { useQuery } from "@tanstack/react-query";
import { BarChart3, Lightbulb, TriangleAlert } from "lucide-react";
import { useState } from "react";

import { api, type QuestionMetricRow } from "../api/client";
import Card from "./Card";
import EmptyState from "./EmptyState";
import ErrorState from "./ErrorState";
import KpiCard from "./KpiCard";
import { TableSkeleton } from "./Skeleton";

const RANGES = [7, 30, 90];

function pct(value: number | null): string {
  return value === null || value === undefined ? "—" : `${Math.round(value * 100)}%`;
}

/** A rate rendered as a bar. `tone` says whether HIGH is good or bad. */
function Rate({
  value,
  tone = "good",
  muted,
}: {
  value: number | null;
  tone?: "good" | "bad";
  muted?: boolean;
}) {
  if (value === null || value === undefined) return <span className="text-faint">—</span>;
  const width = Math.min(100, Math.round(value * 100));
  const colour = muted
    ? "bg-line-strong"
    : tone === "bad"
      ? width >= 30 ? "bg-danger" : width >= 15 ? "bg-warning" : "bg-line-strong"
      : width >= 70 ? "bg-success" : width >= 40 ? "bg-warning" : "bg-danger";

  return (
    <span className="flex items-center gap-1.5">
      <span className="h-1 w-10 shrink-0 overflow-hidden rounded-full bg-line-strong">
        <span className={`block h-full ${colour}`} style={{ width: `${width}%` }} />
      </span>
      <span className={`tabular-nums ${muted ? "text-faint" : "text-ink"}`}>{width}%</span>
    </span>
  );
}

export default function QuestionAnalytics() {
  const [days, setDays] = useState(30);

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["question-metrics", days],
    queryFn: () => api.getQuestionMetrics({ days }),
  });

  const rows = data?.rows ?? [];

  return (
    <div className="space-y-4">
      {data && rows.length > 0 && (
        <div className="grid gap-3 sm:grid-cols-4">
          <KpiCard label="Questions asked" value={String(data.totals.asked)} />
          <KpiCard label="Answer rate" value={pct(data.totals.answer_rate)} />
          <KpiCard label="Booking rate" value={pct(data.totals.booking_rate)} />
          <KpiCard label="Live questions" value={String(data.totals.questions)} />
        </div>
      )}

      <Card
        title="Per-question performance"
        icon={<BarChart3 className="h-4 w-4" />}
        subtitle={
          data
            ? `Rates need at least ${data.min_sample} asks before they mean anything.`
            : undefined
        }
        actions={
          <select
            className="select w-auto text-xs"
            value={days}
            aria-label="Date range"
            onChange={(e) => setDays(Number(e.target.value))}
          >
            {RANGES.map((d) => (
              <option key={d} value={d}>Last {d} days</option>
            ))}
          </select>
        }
      >
        {isLoading && <TableSkeleton rows={4} />}
        {isError && <ErrorState onRetry={() => refetch()} />}

        {!isLoading && !isError && rows.length === 0 && (
          <EmptyState
            icon={<BarChart3 className="h-5 w-5" />}
            title="No data yet"
            hint="Once your questions have run on some calls, this shows which ones help and which ones cost you the conversation."
          />
        )}

        {rows.length > 0 && (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Question</th>
                  <th className="w-20">Asked</th>
                  <th className="w-28">Answered</th>
                  <th className="w-28">Declined</th>
                  <th className="w-28">Confusion</th>
                  <th className="w-28">Confirmed</th>
                  <th className="w-28">Booking</th>
                  <th className="w-24">Avg time</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <MetricRow key={`${row.question_id}-${row.version}`} row={row} />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {(data?.recommendations.length ?? 0) > 0 && (
        <Card
          title="Suggestions"
          icon={<Lightbulb className="h-4 w-4" />}
          count={data?.recommendations.length}
          subtitle="Nothing here changes automatically — these are observations for you to act on."
        >
          <ul className="space-y-2">
            {data?.recommendations.map((rec, i) => (
              <li key={i} className="rounded-lg border border-line bg-raised/40 p-3">
                <p className="text-sm font-medium text-ink">{rec.title}</p>
                <p className="mt-0.5 text-sm text-muted">{rec.evidence}</p>
                <p className="mt-1 text-sm text-ink">{rec.advice}</p>
                <p className="mt-1 text-[11px] text-faint">
                  based on {rec.sample} asks · <span className="font-mono">{rec.key}</span>
                </p>
              </li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  );
}

function MetricRow({ row }: { row: QuestionMetricRow }) {
  const thin = !row.sufficient_sample;
  return (
    <tr className={thin ? "opacity-60" : ""}>
      <td>
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium text-ink">{row.title}</span>
          {row.is_required && <span className="badge bg-accent/15 text-accent">Required</span>}
          {row.version !== row.current_version && (
            <span
              className="badge bg-raised text-faint"
              title="These numbers are for an older version of the question"
            >
              v{row.version}
            </span>
          )}
        </div>
        {thin && (
          <p className="mt-0.5 flex items-center gap-1 text-[11px] text-faint">
            <TriangleAlert className="h-3 w-3" />
            not enough data yet
          </p>
        )}
      </td>
      <td className="tabular-nums text-sm text-ink">{row.asked}</td>
      <td><Rate value={row.answer_rate} muted={thin} /></td>
      <td><Rate value={row.refusal_rate} tone="bad" muted={thin} /></td>
      <td><Rate value={row.confusion_rate} tone="bad" muted={thin} /></td>
      <td><Rate value={row.confirmation_rate} muted={thin} /></td>
      <td><Rate value={row.booking_rate} muted={thin} /></td>
      <td className="tabular-nums text-sm text-muted">
        {row.avg_answer_seconds === null ? "—" : `${row.avg_answer_seconds}s`}
      </td>
    </tr>
  );
}
