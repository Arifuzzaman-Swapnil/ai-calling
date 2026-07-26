import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowLeft,
  Calendar,
  Check,
  ClipboardList,
  Copy,
  MessageSquare,
  Mic,
  PackageX,
  PhoneCall,
  RotateCw,
  ScrollText,
  Trash2,
  type LucideIcon,
} from "lucide-react";
import { Link, useParams } from "react-router-dom";
import { useState } from "react";

import { api, type TimelineEvent } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import Card from "../components/Card";
import ConfirmDialog from "../components/ConfirmDialog";
import ErrorState from "../components/ErrorState";
import CallNote from "../components/CallNote";
import { CallQuestionsBlock } from "../components/LeadAnswers";
import { DetailRow } from "../components/Field";
import { RecordingBlock } from "../components/RecordingPlayer";
import { TableSkeleton } from "../components/Skeleton";
import { RecordingStatePill } from "../components/StatePill";
import { useToast } from "../components/Toast";
import { apiError } from "../lib/errors";

const SOURCE_ICON: Record<string, LucideIcon> = {
  call: PhoneCall,
  recording: Mic,
  message: MessageSquare,
  appointment: Calendar,
  system_log: ScrollText,
  audit: ClipboardList,
  dead_letter: PackageX,
  idempotency: Check,
};

const LEVEL_CLASS: Record<string, string> = {
  error: "bg-danger/15 text-danger",
  warning: "bg-warning/15 text-warning",
  success: "bg-success/15 text-success",
  info: "bg-raised text-muted",
};

function fmt(ts: string | null | undefined) {
  return ts ? new Date(ts).toLocaleString() : "—";
}

export default function CallDetail() {
  const { id } = useParams();
  const callId = Number(id);
  const { user } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();

  const [confirming, setConfirming] = useState<null | "retry" | "delete">(null);

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["call-timeline", callId],
    queryFn: () => api.getCallTimeline(callId, user?.is_staff ? { scope: "all" } : {}),
    enabled: Number.isFinite(callId),
  });

  const invalidate = () => qc.invalidateQueries({ queryKey: ["call-timeline", callId] });

  const retry = useMutation({
    mutationFn: (force: boolean) => api.retryRecording(callId, force),
    onSuccess: (res) => {
      // 202 "already running" comes back as queued:false — say so rather than implying
      // a dispatch that did not happen.
      if (res.queued) toast.success("Re-ingestion queued.");
      else toast.info(res.detail || "Nothing to do.");
      setConfirming(null);
      invalidate();
    },
    onError: (e) => toast.error(apiError(e, "Couldn’t retry this recording")),
  });

  const remove = useMutation({
    mutationFn: (reason: string) => api.deleteRecording(callId, `DELETE ${callId}`, reason),
    onSuccess: () => {
      toast.success("Recording deleted. The transcript is retained.");
      setConfirming(null);
      invalidate();
    },
    onError: (e) => toast.error(apiError(e, "Couldn’t delete this recording")),
  });

  const call = data?.call;

  return (
    <div className="space-y-5">
      <div>
        <Link to="/logs" className="inline-flex items-center gap-1 text-xs text-muted hover:text-ink">
          <ArrowLeft className="h-3.5 w-3.5" /> Back to logs
        </Link>
        <h1 className="mt-1 flex items-center gap-2 text-2xl font-semibold text-ink">
          <PhoneCall className="h-6 w-6 text-accent" /> Call #{callId}
        </h1>
        {call?.lead && (
          <p className="mt-1 text-sm text-muted">
            <Link to={`/leads/${call.lead.id}`} className="link">
              {call.lead.name || call.lead.phone}
            </Link>{" "}
            · {call.direction || "call"} · {call.provider || "—"}
          </p>
        )}
      </div>

      {isLoading ? (
        <TableSkeleton rows={10} />
      ) : isError ? (
        <ErrorState title="Couldn’t load this call" onRetry={refetch} />
      ) : !data || !call ? (
        <ErrorState title="Call not found" hint="It may belong to another workspace." />
      ) : (
        <>
          <div className="grid gap-4 lg:grid-cols-3">
            <Card title="Outcome">
              <div className="divide-y divide-line">
                <DetailRow label="Status" value={call.status} />
                <DetailRow label="Disposition" value={call.disposition || undefined} />
                <DetailRow
                  label="Duration"
                  value={call.duration_seconds ? `${call.duration_seconds}s` : undefined}
                />
                <DetailRow label="Started" value={fmt(call.created_at)} />
              </div>
            </Card>

            <Card title="Trace">
              <div className="divide-y divide-line">
                <DetailRow label="Correlation ID" value={data.correlation_id || undefined} mono />
                <DetailRow label="Carrier call id" value={call.retell_call_id || undefined} mono />
                <DetailRow label="Tenant" value={call.tenant?.name ?? undefined} />
              </div>
              {data.correlation_id && (
                <div className="mt-3 flex flex-wrap gap-2">
                  <button
                    className="btn-outline btn-sm"
                    onClick={() =>
                      navigator.clipboard
                        .writeText(data.correlation_id)
                        .then(() => toast.success("Correlation ID copied."))
                        .catch(() => toast.error("Couldn’t copy to the clipboard"))
                    }
                  >
                    <Copy className="h-3.5 w-3.5" /> Copy
                  </button>
                  <Link
                    className="btn-outline btn-sm"
                    to={`/logs?correlation_id=${encodeURIComponent(data.correlation_id)}`}
                  >
                    <ScrollText className="h-3.5 w-3.5" /> All log lines
                  </Link>
                </div>
              )}
            </Card>

            <Card
              title="Recording"
              actions={<RecordingStatePill status={call.recording_status} />}
            >
              {/* RecordingBlock renders the failure reason itself — a second banner here
                  would say the same sentence twice. */}
              <RecordingBlock call={call} />

              <div className="mt-3 divide-y divide-line">
                <DetailRow
                  label="Integrity"
                  value={
                    call.recording_verified
                      ? "Verified against its checksum"
                      : call.recording_has_checksum
                        ? "Checksum recorded, not re-verified"
                        : undefined
                  }
                />
                <DetailRow label="Retention expires" value={fmt(call.recording_expires_at)} />
                {call.recording_deleted_at && (
                  <DetailRow label="Deleted" value={fmt(call.recording_deleted_at)} />
                )}
                <DetailRow label="Source" value={call.provider || undefined} />
              </div>

              <div className="mt-3 flex flex-wrap gap-2">
                {call.recording_retryable && (
                  <button
                    className="btn-outline btn-sm"
                    onClick={() => setConfirming("retry")}
                    disabled={retry.isPending}
                  >
                    <RotateCw className={`h-3.5 w-3.5 ${retry.isPending ? "animate-spin" : ""}`} />
                    {retry.isPending ? "Retrying…" : "Retry ingestion"}
                  </button>
                )}
                {user?.is_staff && call.has_recording && (
                  <button className="btn-danger btn-sm" onClick={() => setConfirming("delete")}>
                    <Trash2 className="h-3.5 w-3.5" /> Delete audio
                  </button>
                )}
              </div>
            </Card>
          </div>

          {/* Phase 4 (P4-17): the structured note — confirmed facts, unverified
              information, AI interpretation and open items kept visibly apart. */}
          <CallNote callId={call.id} />

          {/* Phase 4 (P4-16): the question plan vs what actually happened — including the
              questions that were deliberately NOT asked, and why. Renders nothing when the
              tenant has no question set, so calls placed before Phase 4 look unchanged. */}
          <CallQuestionsBlock callId={call.id} />

          <div className="space-y-1">
            <div className="flex items-center justify-between px-1">
              <h2 className="section-title">Lifecycle</h2>
              {data.truncated && (
                <span className="badge bg-warning/15 text-warning">
                  <AlertTriangle className="h-3 w-3" /> truncated
                </span>
              )}
            </div>
            {data.events.length === 0 ? (
              <p className="px-1 text-sm text-muted">
                No correlated events. Calls placed before correlation IDs were added carry none.
              </p>
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th className="w-44">When</th>
                      <th className="w-32">Source</th>
                      <th>Event</th>
                      <th className="w-24">Level</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.events.map((e: TimelineEvent, i: number) => {
                      const Icon = SOURCE_ICON[e.source] ?? ScrollText;
                      return (
                        <tr key={`${e.at}-${e.type}-${i}`}>
                          <td className="whitespace-nowrap text-xs text-faint tabular-nums">
                            {fmt(e.at)}
                          </td>
                          <td>
                            <span className="flex items-center gap-1.5 text-xs text-muted">
                              <Icon className="h-3.5 w-3.5 text-faint" />
                              {e.source.replace(/_/g, " ")}
                            </span>
                          </td>
                          <td>
                            <span className="text-sm text-ink">{e.title}</span>
                            {e.detail && (
                              <div className="max-w-[40rem] truncate text-xs text-muted">
                                {e.detail}
                              </div>
                            )}
                          </td>
                          <td>
                            <span className={`badge ${LEVEL_CLASS[e.level] ?? LEVEL_CLASS.info}`}>
                              {e.level}
                            </span>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
            {data.truncated && data.correlation_id && (
              <p className="px-1 text-xs text-muted">
                Only the first events are shown.{" "}
                <Link
                  className="link"
                  to={`/logs?correlation_id=${encodeURIComponent(data.correlation_id)}`}
                >
                  See every log line for this correlation ID →
                </Link>
              </p>
            )}
          </div>
        </>
      )}

      <ConfirmDialog
        open={confirming === "retry"}
        onClose={() => setConfirming(null)}
        onConfirm={() => retry.mutate(false)}
        title="Retry recording ingestion?"
        confirmLabel="Retry"
        pending={retry.isPending}
        message={
          <>
            Re-fetches the audio from {call?.provider || "the provider"} and stores it again.
            Safe to repeat — if a store is already running, this reports that instead of
            starting a second one.
          </>
        }
      />

      <ConfirmDialog
        open={confirming === "delete"}
        onClose={() => setConfirming(null)}
        onConfirm={(reason) => remove.mutate(reason)}
        title="Delete this recording?"
        tone="danger"
        confirmLabel="Delete audio"
        confirmText={`DELETE ${callId}`}
        requireReason
        reasonLabel="Reason (required — recorded in the audit log)"
        pending={remove.isPending}
        message={
          <>
            Permanently deletes the <strong className="text-ink">audio file only</strong>. The
            call record, its transcript, summary and this timeline are all kept. This cannot be
            undone.
          </>
        }
      />
    </div>
  );
}
