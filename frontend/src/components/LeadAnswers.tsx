/**
 * Collected question answers on the lead profile and the call record (P4-15, P4-16).
 *
 * Two things this has to get right, both about trust:
 *
 * 1. **Show what was actually asked.** An answer recorded against v1 of a question that has
 *    since been reworded must display the v1 wording, flagged, or a rep reading it will
 *    conclude the caller answered a question they were never asked.
 *
 * 2. **Show what ISN'T there.** Unanswered required questions and unconfirmed values are the
 *    most actionable things on the page, so they lead rather than hiding at the bottom.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  BadgeCheck,
  CircleAlert,
  ClipboardList,
  MessageSquareQuote,
  Pencil,
  SkipForward,
} from "lucide-react";
import { useState } from "react";

import {
  api,
  type AnswerStatusValue,
  type CallAnswer,
} from "../api/client";
import Card from "./Card";
import EmptyState from "./EmptyState";
import ErrorState from "./ErrorState";
import Modal from "./Modal";
import { TableSkeleton } from "./Skeleton";
import { useToast } from "./Toast";

const STATUS_META: Record<AnswerStatusValue, { label: string; cls: string; hint: string }> = {
  answered: { label: "Answered", cls: "bg-success/15 text-success", hint: "" },
  partial: { label: "Partial", cls: "bg-warning/15 text-warning",
             hint: "They started to answer but it wasn't usable." },
  not_asked: { label: "Not asked", cls: "bg-raised text-faint", hint: "" },
  skipped: { label: "Skipped", cls: "bg-raised text-muted",
             hint: "Not asked because we already knew the answer." },
  refused: { label: "Declined", cls: "bg-warning/15 text-warning",
             hint: "They'd rather not say — the AI will never ask again." },
  unknown: { label: "Didn't know", cls: "bg-raised text-muted", hint: "" },
  needs_confirmation: { label: "Needs read-back", cls: "bg-info/15 text-info",
                        hint: "Captured but never confirmed aloud with the caller." },
  conflicts: { label: "Conflicts", cls: "bg-danger/15 text-danger",
               hint: "Disagrees with something already on file." },
};

const SKIP_REASON: Record<string, string> = {
  already_known: "already knew the answer",
  previously_refused: "they declined this before",
  condition_not_met: "conditions weren't met",
  not_for_inbound: "outbound-only question",
  not_for_outbound: "inbound-only question",
  plan_limit: "too many questions for one call",
};

function fmt(ts?: string | null) {
  if (!ts) return "—";
  return new Date(ts).toLocaleString(undefined, {
    month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
  });
}

function StatusBadge({ status }: { status: AnswerStatusValue }) {
  const meta = STATUS_META[status] ?? { label: status, cls: "bg-raised text-muted", hint: "" };
  return (
    <span className={`badge ${meta.cls}`} title={meta.hint || undefined}>
      {meta.label}
    </span>
  );
}

function Evidence({ text }: { text: string }) {
  if (!text) return null;
  return (
    <span className="flex items-start gap-1.5 text-xs text-muted">
      <MessageSquareQuote className="mt-0.5 h-3 w-3 shrink-0 text-faint" />
      <span className="italic">“{text}”</span>
    </span>
  );
}

// ─────────────────────────── lead profile panel ───────────────────────────

export function LeadAnswersPanel({ leadId }: { leadId: number }) {
  const qc = useQueryClient();
  const toast = useToast();
  const [editing, setEditing] = useState<CallAnswer | null>(null);
  const [callFilter, setCallFilter] = useState<number | "">("");

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["lead-answers", leadId, callFilter],
    queryFn: () => api.getLeadAnswers(leadId, callFilter ? { call: callFilter } : {}),
  });

  const mutate = useMutation({
    mutationFn: ({ id, payload }: { id: number; payload: Parameters<typeof api.patchLeadAnswer>[2] }) =>
      api.patchLeadAnswer(leadId, id, payload),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["lead-answers", leadId] });
      qc.invalidateQueries({ queryKey: ["lead-facts", leadId] });
      setEditing(null);
    },
    onError: () => toast.error("That didn't save."),
  });

  const rows = data?.results ?? [];
  const latest = new Set(data?.latest_ids ?? []);
  const calls = [...new Set(rows.map((r) => r.call_log))];

  return (
    <>
      <Card
        title="Question answers"
        icon={<ClipboardList className="h-4 w-4" />}
        count={rows.length}
        actions={
          calls.length > 1 ? (
            <select
              className="select w-auto text-xs"
              value={callFilter}
              aria-label="Filter answers by call"
              onChange={(e) => setCallFilter(e.target.value ? Number(e.target.value) : "")}
            >
              <option value="">All calls</option>
              {calls.map((c) => (
                <option key={c} value={c}>Call #{c}</option>
              ))}
            </select>
          ) : undefined
        }
      >
        {isLoading && <TableSkeleton rows={3} />}
        {isError && <ErrorState onRetry={() => refetch()} />}

        {!isLoading && !isError && (
          <>
            {(data?.unanswered_required.length ?? 0) > 0 && (
              <div className="mb-3 rounded-lg border border-warning/30 bg-warning/10 p-3">
                <p className="flex items-center gap-1.5 text-sm font-medium text-warning">
                  <CircleAlert className="h-4 w-4" />
                  Still needed
                </p>
                <ul className="mt-1 list-disc pl-5 text-sm text-ink">
                  {data?.unanswered_required.map((q) => <li key={q.id}>{q.title}</li>)}
                </ul>
              </div>
            )}

            {(data?.needs_confirmation ?? 0) > 0 && (
              <p className="mb-3 rounded-lg border border-info/30 bg-info/10 p-2.5 text-sm text-info">
                {data?.needs_confirmation} answer
                {data?.needs_confirmation === 1 ? "" : "s"} captured but never read back to the
                caller.
              </p>
            )}

            {rows.length === 0 ? (
              <EmptyState
                icon={<ClipboardList className="h-5 w-5" />}
                title="No answers yet"
                hint="Answers appear here once the AI has asked your questions on a call."
              />
            ) : (
              <ul className="divide-y divide-line/60">
                {rows.map((answer) => (
                  <AnswerRow
                    key={answer.id}
                    answer={answer}
                    isLatest={latest.has(answer.id)}
                    pending={mutate.isPending}
                    onConfirm={() =>
                      mutate.mutate({ id: answer.id, payload: { action: "confirm" } })
                    }
                    onEdit={() => setEditing(answer)}
                    onToggleMemory={() =>
                      mutate.mutate({
                        id: answer.id,
                        payload: { action: "memory", include_in_memory: !answer.include_in_memory },
                      })
                    }
                  />
                ))}
              </ul>
            )}
          </>
        )}
      </Card>

      {editing && (
        <CorrectAnswerModal
          answer={editing}
          pending={mutate.isPending}
          onClose={() => setEditing(null)}
          onSave={(value, note) => {
            if (note !== editing.internal_note) {
              mutate.mutate({ id: editing.id, payload: { action: "note", internal_note: note } });
            }
            mutate.mutate({ id: editing.id, payload: { action: "correct", value } });
          }}
        />
      )}
    </>
  );
}

function AnswerRow({
  answer, isLatest, pending, onConfirm, onEdit, onToggleMemory,
}: {
  answer: CallAnswer;
  isLatest: boolean;
  pending: boolean;
  onConfirm: () => void;
  onEdit: () => void;
  onToggleMemory: () => void;
}) {
  const [open, setOpen] = useState(false);
  const value = answer.raw_answer || answer.normalised_answer;

  return (
    <li className={`py-3 ${isLatest ? "" : "opacity-70"}`}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="text-xs uppercase tracking-wide text-faint">
            {answer.question_title}
            {answer.is_required && <span className="ml-1.5 text-accent">*</span>}
          </p>
          <p className="break-words text-sm text-ink">{value || "—"}</p>
        </div>
        <div className="flex shrink-0 flex-col items-end gap-1">
          <StatusBadge status={answer.answer_status} />
          {answer.explicitly_confirmed && (
            <span className="flex items-center gap-1 text-[11px] text-success">
              <BadgeCheck className="h-3 w-3" />
              confirmed
            </span>
          )}
        </div>
      </div>

      <div className="mt-1.5 flex flex-wrap items-center gap-3 text-xs">
        <button
          className="text-faint transition hover:text-ink"
          onClick={() => setOpen((v) => !v)}
          aria-expanded={open}
          aria-label={`${open ? "Hide" : "Show"} detail for ${answer.question_title}`}
        >
          Detail
        </button>
        <span className="chip">call #{answer.call_log}</span>
        <span className="text-faint">{fmt(answer.answered_at)}</span>
        {!isLatest && <span className="text-faint">earlier answer</span>}
        {!answer.explicitly_confirmed && (
          <button className="link" onClick={onConfirm} disabled={pending}>
            Mark confirmed
          </button>
        )}
        <button className="link" onClick={onEdit} disabled={pending}>
          <Pencil className="mr-1 inline h-3 w-3" />
          Correct
        </button>
        <button
          className="link"
          onClick={onToggleMemory}
          disabled={pending}
          title="Whether the AI may use this on future calls"
        >
          {answer.include_in_memory ? "Exclude from memory" : "Include in memory"}
        </button>
      </div>

      {open && (
        <div className="mt-2 space-y-1.5 rounded-lg border border-line bg-raised/60 p-2.5">
          <p className="text-xs text-muted">
            Asked: “{answer.spoken_question || answer.question_text_snapshot}”
          </p>
          {answer.is_stale_wording && (
            <p className="text-xs text-warning">
              The question has been reworded since (now v{answer.question_version + 1}+):
              “{answer.question_current_text}”
            </p>
          )}
          <Evidence text={answer.evidence_text} />
          {answer.normalised_answer && answer.normalised_answer !== answer.raw_answer && (
            <p className="text-xs text-faint">Stored as: {answer.normalised_answer}</p>
          )}
          {answer.internal_note && (
            <p className="text-xs text-muted">Note: {answer.internal_note}</p>
          )}
          {answer.related_appointment && (
            <p className="text-xs text-muted">
              Led to: {answer.related_appointment.event_type}
              {answer.related_appointment.start_time
                ? ` — ${fmt(answer.related_appointment.start_time)}`
                : ""}
            </p>
          )}
          {answer.edited_by && (
            <p className="text-[11px] text-faint">
              edited by {answer.edited_by} {fmt(answer.edited_at)}
            </p>
          )}
          {!answer.include_in_memory && (
            <p className="text-[11px] text-faint">Excluded from future call memory.</p>
          )}
        </div>
      )}
    </li>
  );
}

function CorrectAnswerModal({
  answer, pending, onClose, onSave,
}: {
  answer: CallAnswer;
  pending: boolean;
  onClose: () => void;
  onSave: (value: string, note: string) => void;
}) {
  const [value, setValue] = useState(answer.raw_answer || answer.normalised_answer);
  const [note, setNote] = useState(answer.internal_note);

  return (
    <Modal
      open
      onClose={onClose}
      title={`Correct — ${answer.question_title}`}
      footer={
        <>
          <button className="btn-ghost" onClick={onClose} disabled={pending}>Cancel</button>
          <button
            className="btn-primary"
            disabled={pending || !value.trim()}
            onClick={() => onSave(value.trim(), note)}
          >
            Save correction
          </button>
        </>
      }
    >
      <div className="space-y-4">
        <p className="text-sm text-muted">
          Saved as confirmed, because you're vouching for it. The value is validated the same
          way it would be on a call.
        </p>
        <div>
          <label className="label" htmlFor="answer-value">Answer</label>
          <input
            id="answer-value"
            className="input"
            value={value}
            onChange={(e) => setValue(e.target.value)}
          />
          <p className="field-hint">Asked: “{answer.question_text_snapshot}”</p>
        </div>
        <div>
          <label className="label" htmlFor="answer-note">Internal note</label>
          <input
            id="answer-note"
            className="input"
            value={note}
            onChange={(e) => setNote(e.target.value)}
            placeholder="Only your team sees this"
          />
        </div>
      </div>
    </Modal>
  );
}

// ─────────────────────────── call record (P4-16) ───────────────────────────

export function CallQuestionsBlock({ callId }: { callId: number }) {
  const { data, isLoading } = useQuery({
    queryKey: ["call-questions", callId],
    queryFn: () => api.getCallQuestions(callId),
  });

  if (isLoading) return <TableSkeleton rows={2} />;
  if (!data) return null;

  const planned = data.plan?.to_ask ?? [];
  const skipped = data.plan?.skipped ?? [];
  if (planned.length === 0 && skipped.length === 0 && data.answers.length === 0) return null;

  const byKey = new Map(data.answers.map((a) => [a.question_key, a]));

  return (
    <div className="mt-3 rounded-lg border border-line bg-raised/30 p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs font-semibold uppercase tracking-wide text-faint">
          Questions {data.plan?.question_set_name ? `· ${data.plan.question_set_name}` : ""}
        </p>
        <span className="text-xs tabular-nums text-muted">
          {data.completion.answered}/{data.completion.total || planned.length} collected
          {data.completion.needs_confirmation > 0 &&
            ` · ${data.completion.needs_confirmation} unconfirmed`}
          {data.completion.conflicts > 0 && ` · ${data.completion.conflicts} conflicting`}
        </span>
      </div>

      <ul className="mt-2 space-y-1.5">
        {planned.map((q) => {
          const answer = byKey.get(q.key);
          const attempts = data.failed_attempts[String(q.question_id)] ?? 0;
          return (
            <li key={q.key} className="text-sm">
              <div className="flex flex-wrap items-baseline gap-2">
                <span className="text-muted">
                  {q.text}
                  {q.required && <span className="ml-1 text-accent">*</span>}
                </span>
                {answer ? (
                  <StatusBadge status={answer.answer_status} />
                ) : (
                  <span className="badge bg-raised text-faint">Not reached</span>
                )}
              </div>
              {answer && (
                <div className="mt-0.5 pl-3">
                  <p className="text-ink">{answer.raw_answer || "—"}</p>
                  <Evidence text={answer.evidence_text} />
                  {answer.spoken_question &&
                    answer.spoken_question !== answer.question_text_snapshot && (
                      <p className="text-[11px] text-faint">
                        actually asked: “{answer.spoken_question}”
                      </p>
                    )}
                </div>
              )}
              {attempts > 0 && (
                <p className="pl-3 text-[11px] text-warning">
                  {attempts} answer{attempts === 1 ? "" : "s"} rejected before this one
                </p>
              )}
            </li>
          );
        })}
      </ul>

      {skipped.length > 0 && (
        <div className="mt-2 border-t border-line pt-2">
          <p className="flex items-center gap-1.5 text-xs text-faint">
            <SkipForward className="h-3 w-3" />
            Not asked
          </p>
          <ul className="mt-1 space-y-0.5">
            {skipped.map((s) => (
              <li key={s.key} className="text-xs text-muted">
                {s.key} — {SKIP_REASON[s.reason] ?? s.reason}
                {s.known_value && `: ${s.known_value}`}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
