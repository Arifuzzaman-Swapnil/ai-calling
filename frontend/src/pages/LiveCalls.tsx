import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  Phone,
  PhoneCall,
  PhoneIncoming,
  PhoneOff,
  RefreshCw,
  Signal,
  User,
  Zap,
} from "lucide-react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import ErrorState from "../components/ErrorState";
import Spinner from "../components/Spinner";
import { timeAgo } from "../lib/format";

export default function LiveCalls() {
  const { data, isLoading, isError, refetch, isRefetching } = useQuery({
    queryKey: ["live_calls"],
    queryFn: () => api.getLiveCalls(),
    refetchInterval: 5000,
  });

  if (isLoading) return <Spinner />;
  if (isError)
    return (
      <ErrorState
        title="Could not load live calls"
        hint="Are you connected to the internet?"
        onRetry={refetch}
      />
    );

  // Backend returns { live_calls: [...] } — extract the array
  const calls: any[] = Array.isArray(data) ? data : data?.live_calls ?? [];

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="page-title">Live Calls</h1>
          <p className="page-subtitle">
            Monitor ongoing AI conversations in real-time
          </p>
        </div>
        <button
          onClick={() => refetch()}
          disabled={isRefetching}
          className="btn-ghost btn-sm"
        >
          <RefreshCw
            className={`h-4 w-4 ${isRefetching ? "animate-spin" : ""}`}
          />
          Refresh
        </button>
      </div>

      {/* Status Banner */}
      <div className="card p-4 flex items-center gap-4 border-l-4 border-accent">
        <div
          className={`h-10 w-10 rounded-full flex items-center justify-center ${
            calls.length > 0
              ? "bg-success/15 text-success"
              : "bg-muted/15 text-muted"
          }`}
        >
          <Signal className="h-5 w-5" />
        </div>
        <div className="flex-1">
          <p className="font-semibold text-ink">
            {calls.length > 0
              ? `${calls.length} Active Call${calls.length > 1 ? "s" : ""}`
              : "System Idle"}
          </p>
          <p className="text-xs text-muted">
            {calls.length > 0
              ? "Your AI agent is handling live conversations right now."
              : "No active calls. Your AI agent is standing by and ready."}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <span
            className={`h-2.5 w-2.5 rounded-full ${
              calls.length > 0 ? "bg-success animate-pulse" : "bg-muted/40"
            }`}
          />
          <span className="text-xs font-medium text-muted">
            {calls.length > 0 ? "LIVE" : "STANDBY"}
          </span>
        </div>
      </div>

      {calls.length === 0 ? (
        /* ── Rich Empty State ── */
        <div className="card p-10">
          <div className="flex flex-col items-center text-center max-w-md mx-auto">
            {/* Animated icon cluster */}
            <div className="relative mb-6">
              <div className="h-20 w-20 rounded-2xl bg-gradient-to-br from-accent/10 to-accent/5 flex items-center justify-center">
                <PhoneOff className="h-9 w-9 text-accent/40" />
              </div>
              <div className="absolute -top-2 -right-2 h-7 w-7 rounded-full bg-base border-2 border-surface flex items-center justify-center">
                <Zap className="h-3.5 w-3.5 text-muted" />
              </div>
            </div>

            <h2 className="text-lg font-bold text-ink mb-1">
              No Active Calls Right Now
            </h2>
            <p className="text-sm text-muted mb-6">
              When your AI agent is on a live call, you'll see real-time call
              cards here with caller details, duration, and transcript previews.
            </p>

            {/* How it works cards */}
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 w-full text-left">
              <div className="rounded-xl bg-base p-4">
                <PhoneIncoming className="h-5 w-5 text-accent mb-2" />
                <p className="text-xs font-semibold text-ink">Inbound Call</p>
                <p className="text-xs text-muted mt-0.5">
                  Lead calls your number → AI answers instantly
                </p>
              </div>
              <div className="rounded-xl bg-base p-4">
                <Activity className="h-5 w-5 text-accent mb-2" />
                <p className="text-xs font-semibold text-ink">Live Monitor</p>
                <p className="text-xs text-muted mt-0.5">
                  Watch the conversation in real-time on this dashboard
                </p>
              </div>
              <div className="rounded-xl bg-base p-4">
                <Phone className="h-5 w-5 text-accent mb-2" />
                <p className="text-xs font-semibold text-ink">Auto Updates</p>
                <p className="text-xs text-muted mt-0.5">
                  Page refreshes every 5s — no manual reload needed
                </p>
              </div>
            </div>
          </div>
        </div>
      ) : (
        /* ── Active Call Cards ── */
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {calls.map((call: any) => (
            <div
              key={call.id}
              className="card p-5 relative overflow-hidden flex flex-col"
            >
              <div className="absolute top-0 left-0 w-full h-1 bg-accent animate-pulse" />
              <div className="flex justify-between items-start mb-4">
                <div className="flex items-center gap-2">
                  <div className="h-8 w-8 rounded-full bg-accent/15 flex items-center justify-center">
                    <PhoneCall className="h-4 w-4 text-accent animate-pulse" />
                  </div>
                  <div>
                    <h3 className="font-semibold text-ink">
                      {call.lead_name || call.lead?.full_name || "Unknown Caller"}
                    </h3>
                    <p className="text-xs text-muted">
                      {call.lead_phone || call.lead?.phone || call.phone}
                    </p>
                  </div>
                </div>
                <span className="badge bg-success/10 text-success border border-success/20">
                  <span className="dot bg-success animate-pulse" />
                  Live
                </span>
              </div>

              {call.transcript_preview && (
                <div className="rounded-lg bg-base p-3 mb-3 text-xs text-muted italic">
                  "…{call.transcript_preview}"
                </div>
              )}

              <div className="text-sm text-faint mb-4 flex-1">
                Started {timeAgo(call.started_at || call.created_at)}
                {call.duration_seconds != null && (
                  <span className="ml-2 text-xs text-muted">
                    · {Math.floor(call.duration_seconds / 60)}m{" "}
                    {call.duration_seconds % 60}s
                  </span>
                )}
              </div>

              {(call.lead_id || call.lead) && (
                <Link
                  to={`/leads/${call.lead_id || call.lead?.id}`}
                  className="btn-ghost btn-sm w-full justify-center mt-auto"
                >
                  <User className="h-4 w-4" />
                  View Lead
                </Link>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
