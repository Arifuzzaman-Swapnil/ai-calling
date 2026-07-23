import { useQuery } from "@tanstack/react-query";
import { PhoneCall, Radio } from "lucide-react";
import { Link } from "react-router-dom";

import { api } from "../api/client";
import EmptyState from "../components/EmptyState";
import ErrorState from "../components/ErrorState";
import { Skeleton } from "../components/Skeleton";

function dur(seconds: number | null): string {
  if (!seconds) return "0:00";
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return `${m}:${s.toString().padStart(2, "0")}`;
}

export default function LiveCalls() {
  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["live-calls"],
    queryFn: api.getLiveCalls,
    refetchInterval: 5000, // live board — refresh every 5s
  });

  return (
    <div className="space-y-5">
      <div className="flex items-center justify-between gap-3">
        <div>
          <h1 className="flex items-center gap-2 text-2xl font-semibold text-ink">
            <PhoneCall className="h-6 w-6 text-accent" /> Live calls
          </h1>
          <p className="mt-1 text-sm text-muted">Conversations in progress right now — refreshes every 5 seconds.</p>
        </div>
        {/* Reflect ACTUAL active calls, not the 5s poll flicker (T4.2). */}
        <span className="chip">
          <Radio className={`h-3.5 w-3.5 ${data && data.length ? "text-success" : "text-faint"}`} />
          {data && data.length ? `${data.length} live` : "Idle"}
        </span>
      </div>

      {isLoading ? (
        <div className="grid gap-4 sm:grid-cols-2">
          <Skeleton className="h-32" />
          <Skeleton className="h-32" />
        </div>
      ) : isError ? (
        <ErrorState title="Couldn’t load live calls" onRetry={refetch} />
      ) : !data || data.length === 0 ? (
        <EmptyState
          title="No calls in progress"
          hint="When the agent is on a call, it appears here in real time."
          icon={<PhoneCall className="h-5 w-5" />}
        />
      ) : (
        <div className="grid gap-4 sm:grid-cols-2">
          {data.map((c) => (
            <div key={c.id} className="card p-5">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="truncate font-semibold text-ink">{c.lead_name}</div>
                  <div className="text-xs text-faint tabular-nums">{c.lead_phone}</div>
                </div>
                <span className="badge bg-success/15 text-success">
                  <span className="dot bg-success" /> {c.status}
                </span>
              </div>
              <div className="mt-3 flex items-center gap-4 text-xs text-muted">
                <span className="tabular-nums">⏱ {dur(c.duration_seconds)}</span>
                {c.lead_id && (
                  <Link to={`/leads/${c.lead_id}`} className="text-accent hover:text-accent-hover">
                    Open lead →
                  </Link>
                )}
              </div>
              {c.transcript_preview && (
                <p className="mt-3 line-clamp-3 rounded-lg bg-raised/40 p-2 text-xs italic text-muted">
                  …{c.transcript_preview}
                </p>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
