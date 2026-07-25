/**
 * Lead memory panels (roadmap P4-01 … P4-04, P4-15 groundwork).
 *
 * Two panels, deliberately distinct, because they answer different questions:
 *
 *   <LeadMemoryPanel>   what we currently know, with the evidence behind each item
 *   <LeadTimelinePanel> how it changed, append-only, corrections included
 *
 * The design rule that drives the whole thing: **an unconfirmed value must never look like
 * a confirmed one.** The old Qualification panel showed bare strings, so a number the AI
 * half-heard read exactly like one the caller spelled out twice. Every row here carries its
 * confirmation state, its confidence and the quote it came from.
 *
 * Superseded values are shown struck-through rather than hidden — "we used to think X" is
 * often the most useful thing on the page when a rep is untangling a mix-up.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  BadgeCheck,
  Brain,
  ChevronDown,
  ChevronRight,
  CircleAlert,
  History,
  Quote,
  Sparkles,
} from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";

import { api, type LeadFact, type MemoryEvent } from "../api/client";
import Card from "./Card";
import EmptyState from "./EmptyState";
import ErrorState from "./ErrorState";
import Modal from "./Modal";
import { TableSkeleton } from "./Skeleton";
import { useToast } from "./Toast";

/** Knowledge states that mean "there is no value", each for a different reason (P4-01). */
const NON_VALUE_STATE: Record<string, { label: string; cls: string }> = {
  unknown: { label: "asked — they didn't know", cls: "bg-raised text-muted" },
  not_asked: { label: "not asked yet", cls: "bg-raised text-faint" },
  refused: { label: "declined to say", cls: "bg-warning/15 text-warning" },
  not_applicable: { label: "not applicable", cls: "bg-raised text-faint" },
};

const EVENT_LABEL: Record<string, string> = {
  fact_added: "Recorded",
  fact_confirmed: "Confirmed",
  fact_corrected: "Corrected",
  fact_disputed: "Disputed",
  preference_recorded: "Preference",
  objection_recorded: "Objection",
  commitment_recorded: "Commitment",
  followup_requested: "Follow-up",
  appointment_booked: "Booked",
  appointment_rescheduled: "Rescheduled",
  appointment_cancelled: "Cancelled",
  contact_corrected: "Contact fixed",
  consent_changed: "Consent",
  stage_changed: "Stage",
  next_action_set: "Next action",
  call_completed: "Call",
  message_sent: "Message",
  note_added: "Note",
  dnc_marked: "Do not contact",
};

const EVENT_TONE: Record<string, string> = {
  fact_corrected: "bg-warning/15 text-warning",
  fact_disputed: "bg-danger/15 text-danger",
  fact_confirmed: "bg-success/15 text-success",
  dnc_marked: "bg-danger/15 text-danger",
  objection_recorded: "bg-warning/15 text-warning",
};

function fmtDate(ts?: string | null) {
  if (!ts) return "—";
  return new Date(ts).toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function Evidence({ text }: { text: string }) {
  if (!text) return null;
  return (
    <span className="flex items-start gap-1.5 text-xs text-muted">
      <Quote className="mt-0.5 h-3 w-3 shrink-0 text-faint" />
      <span className="italic">“{text}”</span>
    </span>
  );
}

/**
 * The confirmation marker. Three states, never two — "the AI inferred this" is materially
 * different from "we have it but nobody checked", and collapsing them is how an inference
 * ends up being read aloud to a customer as fact.
 */
function ConfirmationBadge({ fact }: { fact: LeadFact }) {
  if (fact.explicitly_confirmed) {
    return (
      <span className="badge bg-success/15 text-success" title="The caller confirmed this aloud">
        <BadgeCheck className="h-3 w-3" />
        Confirmed
      </span>
    );
  }
  if (fact.source_type === "ai_inference") {
    return (
      <span
        className="badge bg-info/15 text-info"
        title="Extracted by the AI after the call — never treated as confirmed"
      >
        <Sparkles className="h-3 w-3" />
        AI inferred
      </span>
    );
  }
  return (
    <span className="badge bg-raised text-muted" title="Captured but never confirmed aloud">
      Unconfirmed
    </span>
  );
}

function Confidence({ value }: { value: number }) {
  const pct = Math.round(value * 100);
  const tone = pct >= 85 ? "bg-success" : pct >= 60 ? "bg-warning" : "bg-danger";
  return (
    <span className="flex items-center gap-1.5" title={`confidence ${pct}%`}>
      <span className="h-1 w-10 overflow-hidden rounded-full bg-line-strong">
        <span className={`block h-full ${tone}`} style={{ width: `${pct}%` }} />
      </span>
      <span className="text-[11px] tabular-nums text-faint">{pct}%</span>
    </span>
  );
}

// ─────────────────────────── memory panel ───────────────────────────

export function LeadMemoryPanel({ leadId }: { leadId: number }) {
  const qc = useQueryClient();
  const toast = useToast();
  const [showHistory, setShowHistory] = useState(false);
  const [correcting, setCorrecting] = useState<LeadFact | null>(null);

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["lead-facts", leadId, showHistory],
    queryFn: () => api.getLeadFacts(leadId, showHistory ? { history: 1 } : {}),
  });

  const mutate = useMutation({
    mutationFn: ({ factId, payload }: { factId: number; payload: Parameters<typeof api.patchLeadFact>[2] }) =>
      api.patchLeadFact(leadId, factId, payload),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["lead-facts", leadId] });
      qc.invalidateQueries({ queryKey: ["lead-memory", leadId] });
      setCorrecting(null);
    },
    onError: () => toast.error("That didn't save. Try again."),
  });

  const facts = data?.facts ?? [];
  const active = facts.filter((f) => f.is_active);
  const superseded = facts.filter((f) => !f.is_active);

  return (
    <>
      <Card
        title="What we know"
        icon={<Brain className="h-4 w-4" />}
        count={active.length}
        actions={
          <label className="flex cursor-pointer items-center gap-1.5 text-xs text-muted">
            <input
              type="checkbox"
              checked={showHistory}
              onChange={(e) => setShowHistory(e.target.checked)}
              className="accent-accent"
            />
            Show previous values
          </label>
        }
      >
        {isLoading && <TableSkeleton rows={3} />}
        {isError && <ErrorState onRetry={() => refetch()} />}

        {!isLoading && !isError && (
          <>
            {data?.open_reviews ? (
              <Link
                to="/review-queue"
                className="mb-3 flex items-center gap-2 rounded-lg border border-warning/30 bg-warning/10 px-3 py-2 text-sm text-warning transition hover:bg-warning/15"
              >
                <CircleAlert className="h-4 w-4 shrink-0" />
                {data.open_reviews} item{data.open_reviews === 1 ? "" : "s"} need review before
                they reach this record
              </Link>
            ) : null}

            {active.length === 0 && superseded.length === 0 ? (
              <EmptyState
                icon={<Brain className="h-5 w-5" />}
                title="Nothing recorded yet"
                hint="Facts appear here as the AI learns them on calls — each with the caller's own words as evidence."
              />
            ) : (
              <ul className="divide-y divide-line/60">
                {active.map((fact) => (
                  <FactRow
                    key={fact.id}
                    fact={fact}
                    pending={mutate.isPending}
                    onConfirm={() =>
                      mutate.mutate({ factId: fact.id, payload: { action: "confirm" } })
                    }
                    onCorrect={() => setCorrecting(fact)}
                  />
                ))}
                {superseded.map((fact) => (
                  <FactRow key={fact.id} fact={fact} superseded />
                ))}
              </ul>
            )}

            {data?.latest_interaction && <LatestSummary latest={data.latest_interaction} />}
            {data?.first_interaction && <FirstSummary first={data.first_interaction} />}
          </>
        )}
      </Card>

      <CorrectModal
        fact={correcting}
        pending={mutate.isPending}
        onClose={() => setCorrecting(null)}
        onSave={(value, evidence) =>
          correcting &&
          mutate.mutate({
            factId: correcting.id,
            payload: { action: "correct", value, evidence },
          })
        }
      />
    </>
  );
}

function FactRow({
  fact,
  superseded = false,
  pending = false,
  onConfirm,
  onCorrect,
}: {
  fact: LeadFact;
  superseded?: boolean;
  pending?: boolean;
  onConfirm?: () => void;
  onCorrect?: () => void;
}) {
  const [open, setOpen] = useState(false);
  const nonValue = NON_VALUE_STATE[fact.knowledge_state];

  return (
    <li className={`py-3 ${superseded ? "opacity-60" : ""}`}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="text-xs uppercase tracking-wide text-faint">{fact.label}</p>
          {nonValue ? (
            <span className={`badge mt-1 ${nonValue.cls}`}>{nonValue.label}</span>
          ) : (
            <p
              className={`break-words text-sm text-ink ${superseded ? "line-through" : ""}`}
              title={superseded ? "Superseded — kept for history" : undefined}
            >
              {fact.fact_value || fact.normalised_value || "—"}
            </p>
          )}
        </div>
        <div className="flex shrink-0 flex-col items-end gap-1">
          {superseded ? (
            <span className="badge bg-raised text-faint">Superseded</span>
          ) : (
            <ConfirmationBadge fact={fact} />
          )}
          <Confidence value={fact.confidence} />
        </div>
      </div>

      <div className="mt-1.5 flex flex-wrap items-center gap-3 text-xs">
        <button
          className="flex items-center gap-1 text-faint transition hover:text-ink"
          onClick={() => setOpen((v) => !v)}
          aria-expanded={open}
          aria-label={`${open ? "Hide" : "Show"} evidence for ${fact.label}`}
        >
          {open ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
          Evidence
        </button>
        {fact.source_call_id && (
          <span className="chip">call #{fact.source_call_id}</span>
        )}
        <span className="text-faint">
          {fact.explicitly_confirmed && fact.last_confirmed_at
            ? `confirmed ${fmtDate(fact.last_confirmed_at)}`
            : `seen ${fmtDate(fact.first_seen_at)}`}
        </span>
        {!superseded && onConfirm && !fact.explicitly_confirmed &&
          fact.source_type !== "ai_inference" && (
            <button className="link" onClick={onConfirm} disabled={pending}>
              Mark confirmed
            </button>
          )}
        {!superseded && onCorrect && (
          <button className="link" onClick={onCorrect} disabled={pending}>
            Correct
          </button>
        )}
      </div>

      {open && (
        <div className="mt-2 rounded-lg border border-line bg-raised/60 p-2.5">
          <Evidence text={fact.evidence_text} />
          {!fact.evidence_text && (
            <p className="text-xs text-faint">No quote was recorded for this one.</p>
          )}
        </div>
      )}
    </li>
  );
}

function LatestSummary({ latest }: { latest: NonNullable<Awaited<ReturnType<typeof api.getLeadFacts>>["latest_interaction"]> }) {
  const rows: [string, string][] = [
    ["Last outcome", latest.latest_outcome],
    ["Current objection", latest.current_objection],
    ["Promised follow-up", latest.promised_followup],
    ["Contact preference", latest.contact_preference],
    ["Next best action", latest.next_best_action],
  ].filter(([, v]) => Boolean(v)) as [string, string][];

  if (rows.length === 0 && latest.unresolved_questions.length === 0) return null;

  return (
    <div className="mt-4 rounded-lg border border-line bg-raised/40 p-3">
      <p className="text-xs font-semibold uppercase tracking-wide text-faint">
        Where things stand
      </p>
      <dl className="mt-2 space-y-1 text-sm">
        {rows.map(([label, value]) => (
          <div key={label} className="flex gap-2">
            <dt className="shrink-0 text-muted">{label}:</dt>
            <dd className="break-words text-ink">{value}</dd>
          </div>
        ))}
      </dl>
      {latest.unresolved_questions.length > 0 && (
        <div className="mt-2">
          <p className="text-xs text-muted">They asked, we never answered:</p>
          <ul className="mt-1 list-disc pl-5 text-sm text-ink">
            {latest.unresolved_questions.map((q, i) => (
              <li key={i}>{q.question}</li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

function FirstSummary({ first }: { first: NonNullable<Awaited<ReturnType<typeof api.getLeadFacts>>["first_interaction"]> }) {
  if (!first.original_message && !first.original_service_interest) return null;
  return (
    <div className="mt-3 rounded-lg border border-line bg-surface p-3">
      <p className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-faint">
        <History className="h-3 w-3" />
        Why they first got in touch
      </p>
      {first.original_message && (
        <p className="mt-1.5 break-words text-sm text-ink">{first.original_message}</p>
      )}
      <p className="mt-1.5 text-xs text-faint">
        {[first.original_source, first.original_service_interest, first.utm_campaign]
          .filter(Boolean)
          .join(" · ")}
        {first.sealed ? " · locked" : ""}
      </p>
    </div>
  );
}

function CorrectModal({
  fact,
  pending,
  onClose,
  onSave,
}: {
  fact: LeadFact | null;
  pending: boolean;
  onClose: () => void;
  onSave: (value: string, evidence: string) => void;
}) {
  const [value, setValue] = useState("");
  const [evidence, setEvidence] = useState("");
  const [seeded, setSeeded] = useState(0);

  if (fact && seeded !== fact.id) {
    setSeeded(fact.id);
    setValue(fact.fact_value || fact.normalised_value || "");
    setEvidence("");
  }
  if (!fact) return null;

  return (
    <Modal
      open
      onClose={onClose}
      title={`Correct ${fact.label}`}
      footer={
        <>
          <button className="btn-ghost" onClick={onClose} disabled={pending}>
            Cancel
          </button>
          <button
            className="btn-primary"
            disabled={pending || !value.trim()}
            onClick={() => onSave(value.trim(), evidence.trim())}
          >
            Save correction
          </button>
        </>
      }
    >
      <div className="space-y-4">
        <p className="text-sm text-muted">
          The current value is kept in this lead&apos;s history — nothing is deleted. Your
          correction is recorded as confirmed, because you are vouching for it.
        </p>
        <div>
          <label className="label" htmlFor="fact-value">
            New value
          </label>
          <input
            id="fact-value"
            className="input"
            value={value}
            onChange={(e) => setValue(e.target.value)}
          />
        </div>
        <div>
          <label className="label" htmlFor="fact-evidence">
            Where this came from
          </label>
          <input
            id="fact-evidence"
            className="input"
            value={evidence}
            onChange={(e) => setEvidence(e.target.value)}
            placeholder="e.g. they emailed to correct it"
          />
          <p className="field-hint">Stored as the evidence behind the new value.</p>
        </div>
      </div>
    </Modal>
  );
}

// ─────────────────────────── timeline panel ───────────────────────────

export function LeadTimelinePanel({ leadId }: { leadId: number }) {
  const [eventType, setEventType] = useState("");

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["lead-memory", leadId, eventType],
    queryFn: () =>
      api.getLeadMemory(leadId, { limit: 50, ...(eventType ? { event_type: eventType } : {}) }),
  });

  const events = data?.results ?? [];

  return (
    <Card
      title="Timeline"
      icon={<History className="h-4 w-4" />}
      count={data?.count}
      actions={
        <select
          className="select w-auto text-xs"
          value={eventType}
          onChange={(e) => setEventType(e.target.value)}
          aria-label="Filter timeline by event type"
        >
          <option value="">All events</option>
          <option value="fact_added">Recorded</option>
          <option value="fact_confirmed">Confirmed</option>
          <option value="fact_corrected">Corrected</option>
          <option value="fact_disputed">Disputed</option>
          <option value="objection_recorded">Objections</option>
          <option value="commitment_recorded">Commitments</option>
        </select>
      }
    >
      {isLoading && <TableSkeleton rows={3} />}
      {isError && <ErrorState onRetry={() => refetch()} />}

      {!isLoading && !isError && events.length === 0 && (
        <EmptyState
          icon={<History className="h-5 w-5" />}
          title="Nothing yet"
          hint="Every change to this lead's record appears here, including corrections. Nothing is ever removed."
        />
      )}

      {events.length > 0 && (
        <ol className="relative space-y-3 border-l border-line pl-4">
          {events.map((event) => (
            <TimelineRow key={event.id} event={event} />
          ))}
        </ol>
      )}
    </Card>
  );
}

function TimelineRow({ event }: { event: MemoryEvent }) {
  const label = EVENT_LABEL[event.event_type] ?? event.event_type;
  const tone = EVENT_TONE[event.event_type] ?? "bg-raised text-muted";
  const oldValue = event.payload?.old;
  const newValue = event.payload?.new;
  const evidence = typeof event.payload?.evidence === "string" ? event.payload.evidence : "";
  const showDiff = event.event_type === "fact_corrected" && oldValue != null;

  return (
    <li className="relative">
      <span className="absolute -left-[21px] top-1.5 h-2 w-2 rounded-full bg-line-strong" />
      <div className="flex flex-wrap items-center gap-2">
        <span className={`badge ${tone}`}>{label}</span>
        <span className="text-xs text-faint">{fmtDate(event.occurred_at)}</span>
        {event.call_id && <span className="chip">call #{event.call_id}</span>}
        {event.actor && <span className="text-xs text-faint">by {event.actor}</span>}
      </div>
      {event.summary && <p className="mt-1 break-words text-sm text-ink">{event.summary}</p>}
      {showDiff && (
        <p className="mt-0.5 text-xs">
          <span className="text-faint line-through">{String(oldValue)}</span>
          <span className="mx-1.5 text-faint">→</span>
          <span className="text-ink">{String(newValue ?? "—")}</span>
        </p>
      )}
      {evidence && (
        <div className="mt-1">
          <Evidence text={evidence} />
        </div>
      )}
    </li>
  );
}
