/**
 * The representative's preparation brief (roadmap P4-19).
 *
 * Objective: *"a complete briefing without requiring them to replay the call."* So this is
 * ordered the way a rep actually prepares — who am I meeting, why did they come to us, what
 * did we agree, what will they push back on, and what did the AI fail to get — not the order
 * the data happens to be stored in.
 *
 * Missing required answers lead, because they are the one thing the rep must handle
 * personally and the one thing an otherwise-complete-looking brief would hide.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  BadgeCheck,
  CircleAlert,
  ClipboardCopy,
  MessageSquareQuote,
  RefreshCw,
  Sparkles,
} from "lucide-react";

import { api, type BriefContent } from "../api/client";
import Modal from "./Modal";
import { TableSkeleton } from "./Skeleton";
import { useToast } from "./Toast";

function Block({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div>
      <p className="text-xs font-semibold uppercase tracking-wide text-faint">{title}</p>
      <div className="mt-1">{children}</div>
    </div>
  );
}

function Quote({ text }: { text: string }) {
  if (!text) return null;
  return (
    <span className="flex items-start gap-1.5 text-xs text-muted">
      <MessageSquareQuote className="mt-0.5 h-3 w-3 shrink-0 text-faint" />
      <span className="italic">“{text}”</span>
    </span>
  );
}

function fmtWhen(iso: string | null, tz: string) {
  if (!iso) return "time to be confirmed";
  const when = new Date(iso).toLocaleString(undefined, {
    weekday: "long", day: "numeric", month: "long", hour: "2-digit", minute: "2-digit",
  });
  return tz ? `${when} (${tz})` : when;
}

export default function AppointmentBriefModal({
  appointmentId,
  canRegenerate,
  onClose,
}: {
  appointmentId: number;
  canRegenerate: boolean;
  onClose: () => void;
}) {
  const qc = useQueryClient();
  const toast = useToast();

  const { data, isLoading } = useQuery({
    queryKey: ["appointment-brief", appointmentId],
    queryFn: () => api.getAppointmentBrief(appointmentId),
  });

  const regenerate = useMutation({
    mutationFn: () => api.regenerateAppointmentBrief(appointmentId),
    onSuccess: () => {
      toast.success("Brief rebuilt from the latest information.");
      qc.invalidateQueries({ queryKey: ["appointment-brief", appointmentId] });
    },
    onError: () => toast.error("Couldn't rebuild the brief."),
  });

  const brief = data?.brief;
  const c = brief?.content as BriefContent | undefined;

  return (
    <Modal
      open
      onClose={onClose}
      wide
      title="Preparation brief"
      footer={
        <>
          {canRegenerate && (
            <button
              className="btn-outline"
              onClick={() => regenerate.mutate()}
              disabled={regenerate.isPending}
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Rebuild
            </button>
          )}
          <button
            className="btn-ghost"
            onClick={() =>
              c &&
              navigator.clipboard
                .writeText(toPlainText(c))
                .then(() => toast.success("Brief copied."))
                .catch(() => toast.error("Couldn't copy to the clipboard."))
            }
          >
            <ClipboardCopy className="h-3.5 w-3.5" />
            Copy
          </button>
          <button className="btn-primary" onClick={onClose}>Done</button>
        </>
      }
    >
      {isLoading && <TableSkeleton rows={4} />}
      {!isLoading && !c && (
        <p className="text-sm text-muted">
          No brief yet — it's built from the call this booking came out of.
        </p>
      )}

      {c && (
        <div className="space-y-4">
          <div className="rounded-lg border border-line bg-raised/40 p-3">
            <p className="text-lg font-semibold text-ink">{c.identity.name}</p>
            <p className="text-sm text-muted">
              {[c.identity.phone, c.identity.email].filter(Boolean).join(" · ")}
            </p>
            <p className="mt-1 text-sm text-ink">
              {c.appointment.event_type} — {fmtWhen(c.appointment.start_time, c.appointment.timezone)}
            </p>
          </div>

          {c.missing_required?.length > 0 && (
            <div className="rounded-lg border border-warning/30 bg-warning/10 p-3">
              <p className="flex items-center gap-1.5 text-sm font-medium text-warning">
                <CircleAlert className="h-4 w-4" />
                Collect these yourself — the AI didn't get them
              </p>
              <ul className="mt-1 list-disc pl-5 text-sm text-ink">
                {c.missing_required.map((m) => <li key={m.key}>{m.title}</li>)}
              </ul>
            </div>
          )}

          {c.recommended_next_step && (
            <Block title="Recommended next step">
              <p className="text-sm text-ink">{c.recommended_next_step}</p>
            </Block>
          )}

          {c.original_enquiry && (
            <Block title="Why they first got in touch">
              <p className="text-sm text-ink">{c.original_enquiry}</p>
            </Block>
          )}

          {c.confirmed_requirements?.length > 0 && (
            <Block title="Confirmed requirements">
              <ul className="space-y-1.5">
                {c.confirmed_requirements.map((r, i) => (
                  <li key={i}>
                    <p className="text-sm text-ink">
                      <BadgeCheck className="mr-1 inline h-3 w-3 text-success" />
                      <span className="text-muted">{r.label}:</span> {r.value}
                    </p>
                    <Quote text={r.evidence} />
                  </li>
                ))}
              </ul>
            </Block>
          )}

          {c.questions?.length > 0 && (
            <Block title="What we asked">
              <ul className="space-y-1.5">
                {c.questions.map((q, i) => (
                  <li key={i} className="text-sm">
                    <p className="text-muted">{q.question}</p>
                    <p className="text-ink">
                      {q.answer || "—"}
                      {q.confirmed && (
                        <BadgeCheck className="ml-1 inline h-3 w-3 text-success" />
                      )}
                    </p>
                  </li>
                ))}
              </ul>
            </Block>
          )}

          {c.objections?.length > 0 && (
            <Block title="Expect pushback on">
              <ul className="space-y-1.5">
                {c.objections.map((o, i) => (
                  <li key={i}>
                    <p className="text-sm text-ink">{o.detail}</p>
                    <Quote text={o.evidence} />
                  </li>
                ))}
              </ul>
            </Block>
          )}

          {c.motivation?.length > 0 && (
            <Block title="What seems to be driving it">
              <p className="mb-1 text-[11px] text-info">
                <Sparkles className="mr-1 inline h-3 w-3" />
                The AI's read, not something they said.
              </p>
              <ul className="space-y-1 text-sm text-ink">
                {c.motivation.map((m, i) => <li key={i}>{m.claim}</li>)}
              </ul>
            </Block>
          )}

          {(c.commitments?.business?.length || c.commitments?.lead?.length) && (
            <div className="grid gap-3 sm:grid-cols-2">
              {c.commitments.business?.length ? (
                <div className="rounded-lg border border-accent/25 bg-accent/5 p-3">
                  <p className="text-xs font-semibold uppercase tracking-wide text-accent">
                    We promised
                  </p>
                  <ul className="mt-1 space-y-1 text-sm text-ink">
                    {c.commitments.business.map((x, i) => <li key={i}>{x.detail}</li>)}
                  </ul>
                </div>
              ) : null}
              {c.commitments.lead?.length ? (
                <div className="rounded-lg border border-line bg-raised/40 p-3">
                  <p className="text-xs font-semibold uppercase tracking-wide text-faint">
                    They said they would
                  </p>
                  <ul className="mt-1 space-y-1 text-sm text-ink">
                    {c.commitments.lead.map((x, i) => <li key={i}>{x.detail}</li>)}
                  </ul>
                </div>
              ) : null}
            </div>
          )}

          {c.open_questions?.length > 0 && (
            <Block title="They asked, we never answered">
              <ul className="list-disc pl-5 text-sm text-ink">
                {c.open_questions.map((q, i) => <li key={i}>{q.question}</li>)}
              </ul>
            </Block>
          )}

          <div className="flex flex-wrap items-center gap-3 border-t border-line pt-3 text-xs text-faint">
            {c.links.call_id && <span className="chip">call #{c.links.call_id}</span>}
            {c.links.transcript_available && <span>transcript available</span>}
            {c.links.recording_available && <span>recording available</span>}
            <span className="ml-auto">
              v{brief?.version} · built {new Date(brief!.generated_at).toLocaleString()}
            </span>
          </div>
        </div>
      )}
    </Modal>
  );
}

/** Plain-text rendering for the clipboard — what a rep pastes into their own notes. */
function toPlainText(c: BriefContent): string {
  const lines: string[] = [
    `${c.identity.name} — ${c.appointment.event_type}`,
    fmtWhen(c.appointment.start_time, c.appointment.timezone),
    [c.identity.phone, c.identity.email].filter(Boolean).join(" · "),
    "",
  ];
  if (c.missing_required?.length) {
    lines.push("COLLECT YOURSELF:");
    lines.push(...c.missing_required.map((m) => `  - ${m.title}`), "");
  }
  if (c.recommended_next_step) lines.push(`Next step: ${c.recommended_next_step}`, "");
  if (c.original_enquiry) lines.push(`Original enquiry: ${c.original_enquiry}`, "");
  if (c.confirmed_requirements?.length) {
    lines.push("Confirmed requirements:");
    lines.push(...c.confirmed_requirements.map((r) => `  - ${r.label}: ${r.value}`), "");
  }
  if (c.objections?.length) {
    lines.push("Expect pushback on:");
    lines.push(...c.objections.map((o) => `  - ${o.detail}`), "");
  }
  if (c.commitments?.business?.length) {
    lines.push("We promised:");
    lines.push(...c.commitments.business.map((x) => `  - ${x.detail}`), "");
  }
  return lines.join("\n");
}
