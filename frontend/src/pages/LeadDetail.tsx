import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Ban,
  Calendar,
  Check,
  ChevronDown,
  Clock,
  Copy,
  Download,
  FileText,
  Loader2,
  Mail,
  MessageSquare,
  MicOff,
  Pencil,
  Phone,
  PhoneCall,
  Play,
  RefreshCw,
  Send,
  Sparkles,
  Trash2,
  User,
  Video,
  X,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { api } from "../api/client";
import EmptyState from "../components/EmptyState";
import ErrorState from "../components/ErrorState";
import { LeadAnswersPanel } from "../components/LeadAnswers";
import { LeadMemoryPanel, LeadTimelinePanel } from "../components/LeadMemory";
import Modal from "../components/Modal";
import { fmtDur, RecordingBlock } from "../components/RecordingPlayer";
import ScoreBadge from "../components/ScoreBadge";
import { SkeletonText } from "../components/Skeleton";
import Spinner from "../components/Spinner";
import StatusBadge from "../components/StatusBadge";
import { useToast } from "../components/Toast";
import { budgetRange, formatDate, formatInTz, timeAgo } from "../lib/format";
import type { CallLog, CallScript, CallScriptObjection, Message } from "../types";

export default function LeadDetail() {
  const { id } = useParams();
  const qc = useQueryClient();
  const toast = useToast();
  const navigate = useNavigate();

  const { data: lead, isLoading, isError, refetch } = useQuery({
    queryKey: ["lead", id],
    queryFn: () => api.getLead(id!),
    enabled: !!id,
    // While a call is live or a recording is still processing, poll so the transcript,
    // outcome, and the recording player appear on their own — no manual refresh.
    refetchInterval: (query) => {
      const calls = query.state.data?.calls ?? [];
      const active = calls.some(
        (c) => c.recording_status === "pending" || ["ongoing", "registered", "calling"].includes(c.status),
      );
      return active ? 8000 : false;
    },
  });

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["lead", id] });
    qc.invalidateQueries({ queryKey: ["leads"] });
    qc.invalidateQueries({ queryKey: ["metrics"] });
  };

  // Make-Call modal (Phase 1.5): pick which reasoning brain runs this call. "" = system default.
  const [callModalOpen, setCallModalOpen] = useState(false);
  const [callBrain, setCallBrain] = useState("");
  const callMut = useMutation({
    mutationFn: (brain: string) => api.callLead(Number(id), brain),
    onSuccess: (data) => {
      if (data.started) toast.success("Call started.");
      else toast.info(`Skipped: ${data.reason}`);
      setCallModalOpen(false);
      refresh();
    },
    onError: (err) => {
      const data = (err as { response?: { data?: { reason?: string; detail?: string } } })?.response?.data;
      toast.error(`Call failed — ${data?.reason || data?.detail || "check Telephony settings."}`);
    },
  });

  const dncMut = useMutation({
    mutationFn: () => api.markDnc(Number(id)),
    onSuccess: () => {
      toast.success("Marked do-not-contact.");
      refresh();
    },
    onError: () => toast.error("Could not mark do-not-contact."),
  });

  const deleteMut = useMutation({
    mutationFn: () => api.deleteLead(Number(id)),
    onSuccess: () => {
      toast.success("Lead archived.");
      qc.removeQueries({ queryKey: ["lead", id] });
      qc.invalidateQueries({ queryKey: ["leads"] });
      qc.invalidateQueries({ queryKey: ["metrics"] });
      navigate("/leads");
    },
    onError: () => toast.error("Could not archive lead."),
  });

  const restoreMut = useMutation({
    mutationFn: () => api.restoreLead(Number(id)),
    onSuccess: () => {
      toast.success("Lead restored.");
      refresh();
    },
    onError: () => toast.error("Could not restore lead."),
  });

  if (isLoading) return <Spinner />;
  if (isError || !lead)
    return (
      <ErrorState
        title="Lead not found"
        hint="We couldn't load this lead. It may have been removed."
        onRetry={() => refetch()}
      />
    );

  return (
    <div className="space-y-6">
      <Link to="/leads" className="link inline-flex items-center gap-1.5 text-sm">
        <ChevronDown className="h-4 w-4 rotate-90" />
        Back to leads
      </Link>

      {/* Header */}
      <div className="card flex flex-wrap items-start justify-between gap-4 p-6">
        <div>
          <div className="flex flex-wrap items-center gap-3">
            <div className="grid h-10 w-10 place-items-center rounded-xl border border-line bg-raised text-muted">
              <User className="h-5 w-5" />
            </div>
            <h2 className="text-xl font-bold text-ink">{lead.full_name || "(no name)"}</h2>
            <ScoreBadge score={lead.urgency_score} />
            <StatusBadge status={lead.status} label={lead.status_display} />
            {lead.is_dnc && (
              <span className="badge bg-danger/15 text-danger">
                <Ban className="h-3 w-3" />
                Do not contact
              </span>
            )}
            {lead.next_retry_at && (
              <span className="chip">
                <Clock className="h-3 w-3" />
                Auto-retry {new Date(lead.next_retry_at).toLocaleString()}
              </span>
            )}
          </div>
          <p className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-muted">
            <span>{lead.service_interest_display}</span>
            <span className="text-faint">·</span>
            <span className="inline-flex items-center gap-1.5">
              <Phone className="h-3.5 w-3.5 text-faint" />
              {lead.phone}
            </span>
            {lead.email && (
              <>
                <span className="text-faint">·</span>
                <span className="inline-flex items-center gap-1.5">
                  <Mail className="h-3.5 w-3.5 text-faint" />
                  {lead.email}
                </span>
              </>
            )}
          </p>
          <div className="mt-3 flex flex-wrap gap-2">
            <Consent ok={lead.voice_consent} label="Voice" />
            <Consent ok={lead.sms_consent} label="SMS" />
            <Consent ok={lead.email_consent} label="Email" />
          </div>
        </div>
        <div className="flex gap-2">
          <button
            className="btn-primary"
            onClick={() => setCallModalOpen(true)}
            disabled={callMut.isPending || lead.is_dnc}
          >
            {callMut.isPending ? (
              <>
                <RefreshCw className="h-4 w-4 animate-spin" />
                Calling…
              </>
            ) : (
              <>
                <PhoneCall className="h-4 w-4" />
                Call now
              </>
            )}
          </button>
          <button
            className="btn-danger"
            onClick={() => dncMut.mutate()}
            disabled={dncMut.isPending || lead.is_dnc}
          >
            <Ban className="h-4 w-4" />
            Mark DNC
          </button>
          {lead.is_archived ? (
            <button
              className="btn-outline"
              onClick={() => restoreMut.mutate()}
              disabled={restoreMut.isPending}
            >
              {restoreMut.isPending ? (
                <>
                  <RefreshCw className="h-4 w-4 animate-spin" />
                  Restoring…
                </>
              ) : (
                <>
                  <RefreshCw className="h-4 w-4" />
                  Restore
                </>
              )}
            </button>
          ) : (
            <button
              className="btn-danger"
              onClick={() => {
                if (
                  window.confirm(
                    `Archive ${lead.full_name || lead.phone}? They'll leave the active list and all automated workflows, but their history is kept and they can be restored.`,
                  )
                ) {
                  deleteMut.mutate();
                }
              }}
              disabled={deleteMut.isPending}
            >
              {deleteMut.isPending ? (
                <>
                  <RefreshCw className="h-4 w-4 animate-spin" />
                  Archiving…
                </>
              ) : (
                <>
                  <Trash2 className="h-4 w-4" />
                  Archive
                </>
              )}
            </button>
          )}
        </div>
      </div>

      <CallModal
        open={callModalOpen}
        onClose={() => setCallModalOpen(false)}
        brain={callBrain}
        setBrain={setCallBrain}
        onStart={() => callMut.mutate(callBrain)}
        pending={callMut.isPending}
        leadName={lead.full_name || lead.phone}
      />

      <div className="grid gap-6 lg:grid-cols-3">
        {/* Left: memory, qualification, source */}
        <div className="space-y-6">
          {/* Phase 4 (P4-01…P4-04). Deliberately ABOVE Qualification: these rows carry the
              evidence, confidence and confirmation state, so they are the authoritative
              view. The Qualification panel below is the same data flattened into Lead
              columns — kept because it is compact and familiar, but it cannot show
              provenance, so it must not be what a rep reads first. */}
          <LeadMemoryPanel leadId={lead.id} />

          <Panel title="Qualification">
            <Field label="Target locations" value={lead.target_locations} />
            <Field label="Property type" value={lead.property_type} />
            <Field label="Budget" value={budgetRange(lead.budget_min, lead.budget_max)} />
            <Field label="Timeline" value={lead.timeline} />
            <Field label="Financing" value={lead.financing_status} />
            <Field label="Notes" value={lead.qualification_notes} />
            <Field label="Next action" value={lead.next_action} />
          </Panel>
          <Panel title="Source">
            <Field label="Lead source" value={lead.lead_source} />
            <Field label="Source page" value={lead.source_page} />
            {lead.message && <Field label="Message" value={lead.message} />}
          </Panel>

          <LeadTimelinePanel leadId={lead.id} />
        </div>

        {/* Middle+right: answers, script, calls, appointments, messages */}
        <div className="space-y-6 lg:col-span-2">
          {/* Phase 4 (P4-15). Above the script because these are ANSWERS — what the caller
              actually told us — while the script below is only a plan for what to ask. */}
          <LeadAnswersPanel leadId={lead.id} />

          <ScriptPanel
            leadId={lead.id}
            script={lead.call_script}
            updatedAt={lead.call_script_updated_at}
            refresh={refresh}
          />

          <Panel
            title="Call history"
            icon={<Phone className="h-4 w-4 text-faint" />}
            count={lead.calls.length}
          >
            {lead.calls.length === 0 ? (
              <EmptyState
                icon={<Phone className="h-5 w-5" />}
                title="No calls yet"
                hint="Calls placed to this lead will appear here with transcripts and recordings."
              />
            ) : (
              <ol className="space-y-3">
                {lead.calls.map((c) => (
                  <CallItem key={c.id} call={c} />
                ))}
              </ol>
            )}
          </Panel>

          <Panel
            title="Appointments"
            icon={<Calendar className="h-4 w-4 text-faint" />}
            count={lead.appointments.length}
          >
            {lead.appointments.length === 0 ? (
              <EmptyState
                icon={<Calendar className="h-5 w-5" />}
                title="No appointments"
                hint="Booked meetings for this lead will show up here."
              />
            ) : (
              <ul className="space-y-2">
                {lead.appointments.map((a) => (
                  <li
                    key={a.id}
                    className="flex items-center justify-between rounded-lg border border-line px-4 py-2.5 transition hover:bg-raised"
                  >
                    <span className="inline-flex items-center gap-2 font-medium text-ink">
                      <Calendar className="h-4 w-4 text-faint" />
                      {a.event_type_display}
                    </span>
                    <span className="flex items-center gap-3">
                      {a.meet_link && (
                        <a
                          href={a.meet_link}
                          target="_blank"
                          rel="noreferrer"
                          className="link inline-flex items-center gap-1 text-xs"
                        >
                          <Video className="h-3.5 w-3.5" />
                          Google Meet
                        </a>
                      )}
                      <span className="text-sm text-muted">{formatInTz(a.start_time, a.timezone)}</span>
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </Panel>

          <MessagesPanel lead={lead} refresh={refresh} />
        </div>
      </div>
    </div>
  );
}

// ── Pre-call AI Q&A script ──────────────────────────────────────────────────

function scriptHasContent(s?: CallScript | null): boolean {
  if (!s) return false;
  return Boolean(
    s.opening?.trim() ||
      s.goals?.length ||
      s.questions?.length ||
      s.objections?.length ||
      s.talking_points?.length,
  );
}

function ScriptPanel({
  leadId,
  script,
  updatedAt,
  refresh,
}: {
  leadId: number;
  script: CallScript;
  updatedAt: string | null;
  refresh: () => void;
}) {
  const toast = useToast();
  const [editing, setEditing] = useState(false);
  const hasContent = scriptHasContent(script);

  const generateMut = useMutation({
    mutationFn: () => api.generateLeadScript(leadId),
    onSuccess: () => {
      toast.success("Call script generated.");
      refresh();
    },
    onError: () => toast.error("Could not generate call script."),
  });

  return (
    <>
      <div className="card">
        <div className="flex items-center justify-between gap-3 border-b border-line px-5 py-3">
          <div className="flex items-center gap-2">
            <FileText className="h-4 w-4 text-faint" />
            <h3 className="section-title">Call script</h3>
            {updatedAt && (
              <span className="text-xs text-faint">updated {timeAgo(updatedAt)}</span>
            )}
          </div>
          {hasContent && (
            <div className="flex gap-2">
              <button
                className="btn-outline btn-sm"
                onClick={() => setEditing(true)}
                disabled={generateMut.isPending}
              >
                <Pencil className="h-3.5 w-3.5" />
                Edit
              </button>
              <button
                className="btn-outline btn-sm"
                onClick={() => generateMut.mutate()}
                disabled={generateMut.isPending}
              >
                {generateMut.isPending ? (
                  <RefreshCw className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <RefreshCw className="h-3.5 w-3.5" />
                )}
                Regenerate
              </button>
            </div>
          )}
        </div>
        <div className="p-5">
          {generateMut.isPending && !hasContent ? (
            <SkeletonText lines={5} />
          ) : !hasContent ? (
            <EmptyState
              icon={<FileText className="h-5 w-5" />}
              title="No call script yet"
              hint="Generate a tailored Q&A script that's injected into the live agent right before the call."
              action={
                <button
                  className="btn-primary btn-sm"
                  onClick={() => generateMut.mutate()}
                  disabled={generateMut.isPending}
                >
                  {generateMut.isPending ? (
                    <RefreshCw className="h-4 w-4 animate-spin" />
                  ) : (
                    <Sparkles className="h-4 w-4" />
                  )}
                  Generate call script
                </button>
              }
            />
          ) : (
            <ScriptView script={script} />
          )}
        </div>
      </div>

      <ScriptEditModal
        open={editing}
        onClose={() => setEditing(false)}
        leadId={leadId}
        script={script}
        refresh={refresh}
      />
    </>
  );
}

function ScriptView({ script }: { script: CallScript }) {
  return (
    <div className="space-y-5 text-sm">
      {script.opening?.trim() && (
        <div>
          <p className="label">Opening</p>
          <blockquote className="rounded-lg border-l-2 border-accent bg-raised px-4 py-3 italic text-ink">
            {script.opening}
          </blockquote>
        </div>
      )}

      {!!script.goals?.length && (
        <div>
          <p className="label">Goals</p>
          <ul className="space-y-1.5">
            {script.goals.map((g, i) => (
              <li key={i} className="flex items-start gap-2 text-ink">
                <Check className="mt-0.5 h-4 w-4 shrink-0 text-success" />
                <span>{g}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {!!script.questions?.length && (
        <div>
          <p className="label">Questions</p>
          <ol className="space-y-1.5">
            {script.questions.map((q, i) => (
              <li key={i} className="flex items-start gap-2 text-ink">
                <span className="mt-px grid h-5 w-5 shrink-0 place-items-center rounded-full bg-accent/15 text-xs font-semibold text-accent">
                  {i + 1}
                </span>
                <span>{q}</span>
              </li>
            ))}
          </ol>
        </div>
      )}

      {!!script.objections?.length && (
        <div>
          <p className="label">Objections</p>
          <div className="space-y-2">
            {script.objections.map((o, i) => (
              <div key={i} className="rounded-lg border border-line bg-raised px-4 py-3">
                <p className="inline-flex items-center gap-1.5 text-xs font-medium text-warning">
                  <AlertTriangle className="h-3.5 w-3.5" />
                  {o.trigger}
                </p>
                <p className="mt-1 text-ink">{o.response}</p>
              </div>
            ))}
          </div>
        </div>
      )}

      {!!script.talking_points?.length && (
        <div>
          <p className="label">Talking points</p>
          <div className="flex flex-wrap gap-2">
            {script.talking_points.map((t, i) => (
              <span key={i} className="chip">
                {t}
              </span>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

const splitLines = (s: string): string[] =>
  s
    .split("\n")
    .map((x) => x.trim())
    .filter(Boolean);

function parseObjections(raw: string): CallScriptObjection[] {
  return splitLines(raw)
    .map((line) => {
      const idx = line.indexOf("=>");
      if (idx === -1) return { trigger: line, response: "" };
      return {
        trigger: line.slice(0, idx).trim(),
        response: line.slice(idx + 2).trim(),
      };
    })
    .filter((o) => o.trigger);
}

function ScriptEditModal({
  open,
  onClose,
  leadId,
  script,
  refresh,
}: {
  open: boolean;
  onClose: () => void;
  leadId: number;
  script: CallScript;
  refresh: () => void;
}) {
  const toast = useToast();
  const [opening, setOpening] = useState(script.opening ?? "");
  const [goals, setGoals] = useState((script.goals ?? []).join("\n"));
  const [questions, setQuestions] = useState((script.questions ?? []).join("\n"));
  const [talkingPoints, setTalkingPoints] = useState((script.talking_points ?? []).join("\n"));
  const [objections, setObjections] = useState(
    (script.objections ?? []).map((o) => `${o.trigger} => ${o.response}`).join("\n"),
  );

  // Re-seed local state whenever the modal is (re)opened with fresh script data.
  const [seededFor, setSeededFor] = useState(false);
  if (open && !seededFor) {
    setOpening(script.opening ?? "");
    setGoals((script.goals ?? []).join("\n"));
    setQuestions((script.questions ?? []).join("\n"));
    setTalkingPoints((script.talking_points ?? []).join("\n"));
    setObjections((script.objections ?? []).map((o) => `${o.trigger} => ${o.response}`).join("\n"));
    setSeededFor(true);
  }
  if (!open && seededFor) setSeededFor(false);

  const saveMut = useMutation({
    mutationFn: () => {
      const next: CallScript = {
        opening: opening.trim(),
        goals: splitLines(goals),
        questions: splitLines(questions),
        objections: parseObjections(objections),
        talking_points: splitLines(talkingPoints),
      };
      return api.saveLeadScript(leadId, next);
    },
    onSuccess: () => {
      toast.success("Call script saved.");
      refresh();
      onClose();
    },
    onError: () => toast.error("Could not save call script."),
  });

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Edit call script"
      wide
      footer={
        <>
          <button className="btn-ghost" onClick={onClose} disabled={saveMut.isPending}>
            Cancel
          </button>
          <button
            className="btn-primary"
            onClick={() => saveMut.mutate()}
            disabled={saveMut.isPending}
          >
            {saveMut.isPending ? (
              <>
                <RefreshCw className="h-4 w-4 animate-spin" />
                Saving…
              </>
            ) : (
              <>
                <Check className="h-4 w-4" />
                Save
              </>
            )}
          </button>
        </>
      }
    >
      <div className="space-y-4">
        <div>
          <label className="label">Opening</label>
          <textarea
            className="textarea"
            rows={2}
            value={opening}
            onChange={(e) => setOpening(e.target.value)}
            placeholder="Hi {name}, this is…"
          />
        </div>
        <div>
          <label className="label">Goals</label>
          <textarea
            className="textarea"
            rows={3}
            value={goals}
            onChange={(e) => setGoals(e.target.value)}
            placeholder="One goal per line"
          />
          <p className="field-hint">One per line.</p>
        </div>
        <div>
          <label className="label">Questions</label>
          <textarea
            className="textarea"
            rows={4}
            value={questions}
            onChange={(e) => setQuestions(e.target.value)}
            placeholder="One question per line"
          />
          <p className="field-hint">One per line.</p>
        </div>
        <div>
          <label className="label">Objections</label>
          <textarea
            className="textarea"
            rows={3}
            value={objections}
            onChange={(e) => setObjections(e.target.value)}
            placeholder="trigger => response"
          />
          <p className="field-hint">One per line, formatted as "trigger =&gt; response".</p>
        </div>
        <div>
          <label className="label">Talking points</label>
          <textarea
            className="textarea"
            rows={3}
            value={talkingPoints}
            onChange={(e) => setTalkingPoints(e.target.value)}
            placeholder="One talking point per line"
          />
          <p className="field-hint">One per line.</p>
        </div>
      </div>
    </Modal>
  );
}

// ── Messages / communications ───────────────────────────────────────────────

function MessagesPanel({
  lead,
  refresh,
}: {
  lead: { id: number; messages: Message[]; sms_consent: boolean; email_consent: boolean };
  refresh: () => void;
}) {
  const toast = useToast();
  const [channel, setChannel] = useState<"sms" | "email">("sms");
  const [body, setBody] = useState("");
  const [subject, setSubject] = useState("");

  const consentOk = channel === "sms" ? lead.sms_consent : lead.email_consent;

  const sendMut = useMutation({
    mutationFn: () =>
      api.sendLeadMessage(lead.id, {
        channel,
        body: body.trim(),
        ...(channel === "email" && subject.trim() ? { subject: subject.trim() } : {}),
      }),
    onSuccess: () => {
      toast.success("Message sent.");
      setBody("");
      setSubject("");
      refresh();
    },
    onError: (error: unknown) => {
      const serverErr =
        (error as { response?: { data?: { error?: string } } })?.response?.data?.error;
      toast.error(serverErr || "Could not send message.");
    },
  });

  const canSend = consentOk && !!body.trim() && !sendMut.isPending;

  return (
    <Panel
      title="Messages"
      icon={<MessageSquare className="h-4 w-4 text-faint" />}
      count={lead.messages.length}
    >
      <div className="space-y-5">
        {lead.messages.length === 0 ? (
          <EmptyState
            icon={<MessageSquare className="h-5 w-5" />}
            title="No messages sent"
            hint="SMS and email you send to this lead will appear here."
          />
        ) : (
          <ul className="space-y-3">
            {lead.messages.map((m) => (
              <MessageItem key={m.id} message={m} />
            ))}
          </ul>
        )}

        {/* Compose */}
        <div className="rounded-lg border border-line bg-raised p-4">
          <div className="mb-3 inline-flex rounded-lg border border-line-strong bg-base p-0.5">
            <ChannelTab
              active={channel === "sms"}
              onClick={() => setChannel("sms")}
              icon={<MessageSquare className="h-3.5 w-3.5" />}
              label="SMS"
            />
            <ChannelTab
              active={channel === "email"}
              onClick={() => setChannel("email")}
              icon={<Mail className="h-3.5 w-3.5" />}
              label="Email"
            />
          </div>

          {channel === "email" && (
            <div className="mb-3">
              <label className="label">Subject</label>
              <input
                className="input"
                value={subject}
                onChange={(e) => setSubject(e.target.value)}
                placeholder="Subject (optional)"
                disabled={!consentOk}
              />
            </div>
          )}

          <label className="label">Message</label>
          <textarea
            className="textarea"
            rows={3}
            value={body}
            onChange={(e) => setBody(e.target.value)}
            placeholder={channel === "sms" ? "Type an SMS…" : "Type an email…"}
            disabled={!consentOk}
          />

          {!consentOk && (
            <p className="field-hint">
              {channel === "sms" ? "SMS" : "Email"} consent is required before you can message this lead.
            </p>
          )}

          <div className="mt-3 flex justify-end">
            <button className="btn-primary btn-sm" onClick={() => sendMut.mutate()} disabled={!canSend}>
              {sendMut.isPending ? (
                <>
                  <RefreshCw className="h-3.5 w-3.5 animate-spin" />
                  Sending…
                </>
              ) : (
                <>
                  <Send className="h-3.5 w-3.5" />
                  Send {channel === "sms" ? "SMS" : "email"}
                </>
              )}
            </button>
          </div>
        </div>
      </div>
    </Panel>
  );
}

function ChannelTab({
  active,
  onClick,
  icon,
  label,
}: {
  active: boolean;
  onClick: () => void;
  icon: React.ReactNode;
  label: string;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition ${
        active ? "bg-accent text-accent-fg" : "text-muted hover:text-ink"
      }`}
    >
      {icon}
      {label}
    </button>
  );
}

function MessageItem({ message }: { message: Message }) {
  const failed = message.status === "failed";
  const ChannelIcon = message.channel === "email" ? Mail : MessageSquare;
  return (
    <li className="rounded-lg border border-line px-4 py-3 text-sm">
      <div className="flex items-center justify-between gap-2">
        <span className="inline-flex items-center gap-2 font-medium text-ink">
          <ChannelIcon className="h-4 w-4 text-faint" />
          {message.kind_display}
        </span>
        <div className="flex items-center gap-2">
          <span className={`badge ${failed ? "bg-danger/15 text-danger" : "bg-success/15 text-success"}`}>
            <span className={`dot ${failed ? "bg-danger" : "bg-success"}`} />
            {message.status}
          </span>
          <span className="text-xs text-faint">{timeAgo(message.created_at)}</span>
        </div>
      </div>
      {message.body && <p className="mt-2 text-muted">{message.body}</p>}
    </li>
  );
}

// ── Call history ────────────────────────────────────────────────────────────

const OUTCOME_TONE: Record<string, string> = {
  completed: "bg-success/15 text-success",
  ended: "bg-success/15 text-success",
  ongoing: "bg-accent/15 text-accent",
  registered: "bg-accent/15 text-accent",
  calling: "bg-accent/15 text-accent",
  failed: "bg-danger/15 text-danger",
  no_answer: "bg-warning/15 text-warning",
  busy: "bg-warning/15 text-warning",
  dnc: "bg-danger/15 text-danger",
};

// Phase 1.5 — small "AI Brain" tag on a call, so it's clear which reasoning engine ran it.
function BrainBadge({ provider }: { provider: string }) {
  const label = provider === "gemini" ? "Gemini" : provider === "openai" ? "OpenAI" : provider;
  return (
    <span className="badge bg-accent/10 text-accent" title={`Reasoning brain: ${label}`}>
      <Sparkles className="h-3 w-3" />
      {label}
    </span>
  );
}

// Phase 1.5 — Make-Call picker. Choose which reasoning brain runs this call: the system default
// (today's behavior), OpenAI, or Gemini. An unconfigured provider is refused server-side with a
// clear error surfaced as a toast — never silently switched.
const CALL_BRAINS: { id: string; label: string; hint: string }[] = [
  { id: "", label: "System default", hint: "Use the brain configured for your workspace." },
  { id: "openai", label: "OpenAI", hint: "GPT reasoning over the carrier voice." },
  { id: "gemini", label: "Gemini", hint: "Google Gemini reasoning over the carrier voice." },
];

function CallModal({
  open, onClose, brain, setBrain, onStart, pending, leadName,
}: {
  open: boolean; onClose: () => void; brain: string; setBrain: (b: string) => void;
  onStart: () => void; pending: boolean; leadName: string;
}) {
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Make AI call"
      footer={
        <>
          <button className="btn-ghost" onClick={onClose} disabled={pending}>Cancel</button>
          <button className="btn-primary" onClick={onStart} disabled={pending}>
            {pending ? (
              <><RefreshCw className="h-4 w-4 animate-spin" /> Starting…</>
            ) : (
              <><PhoneCall className="h-4 w-4" /> Start call</>
            )}
          </button>
        </>
      }
    >
      <div className="space-y-4">
        <p className="text-sm text-muted">
          Calling <span className="font-medium text-ink">{leadName}</span>. Choose the AI brain that will
          hold the conversation.
        </p>
        <div>
          <label className="label">AI Brain</label>
          <div className="mt-1 space-y-2">
            {CALL_BRAINS.map((opt) => {
              const selected = brain === opt.id;
              return (
                <button
                  key={opt.id || "default"}
                  type="button"
                  onClick={() => setBrain(opt.id)}
                  className={`flex w-full items-start gap-3 rounded-lg border p-3 text-left transition ${
                    selected ? "border-accent bg-accent/5 ring-1 ring-inset ring-accent/30" : "border-line hover:bg-raised"
                  }`}
                >
                  <span className={`mt-0.5 grid h-4 w-4 shrink-0 place-items-center rounded-full border ${
                    selected ? "border-accent bg-accent text-white" : "border-line"
                  }`}>
                    {selected && <Check className="h-3 w-3" />}
                  </span>
                  <span className="min-w-0">
                    <span className="block text-sm font-medium text-ink">{opt.label}</span>
                    <span className="block text-xs text-muted">{opt.hint}</span>
                  </span>
                </button>
              );
            })}
          </div>
        </div>
      </div>
    </Modal>
  );
}

function OutcomeBadge({ status, disposition }: { status: string; disposition?: string }) {
  const label = disposition || (status || "").replace(/_/g, " ") || "call";
  return <span className={`badge capitalize ${OUTCOME_TONE[status] ?? "bg-raised text-muted"}`}>{label}</span>;
}

function QaBadge({ quality }: { quality: NonNullable<CallLog["quality"]> }) {
  const s = quality.ai_score ?? quality.score; // prefer the LLM QA judgment, else deterministic
  const tone = s >= 80 ? "bg-success/15 text-success" : s >= 50 ? "bg-warning/15 text-warning" : "bg-danger/15 text-danger";
  const n = quality.flags.length;
  const title = quality.improvement_suggestions || (n ? `Flags: ${quality.flags.join(", ")}` : "No issues flagged");
  return (
    <>
      <span className={`badge ${tone}`} title={title}>
        QA {s}
        {quality.ai_score != null && <span className="ml-1 opacity-70">AI</span>}
      </span>
      {quality.hallucination_detected && (
        <span className="badge bg-danger/15 text-danger" title="The AI may have stated facts not supported by the call">
          ⚠ hallucination
        </span>
      )}
    </>
  );
}

// Mask anything that looks like a phone number in a displayed transcript (keep the last 2 digits).
function redactPhones(text: string): string {
  return text.replace(/\+?\d[\d\s().-]{7,}\d/g, (m) => {
    const digits = m.replace(/\D/g, "");
    return digits.length >= 9 ? `•••-•••-${digits.slice(-2)}` : m;
  });
}

type Turn = { role: "agent" | "caller"; text: string };
function parseTranscript(text: string): Turn[] {
  return (text || "")
    .split("\n")
    .map((l) => l.trim())
    .filter(Boolean)
    .map((line) => {
      const m = line.match(/^(user|caller|assistant|agent|bot)\s*:\s*(.*)$/i);
      if (!m) return { role: "agent" as const, text: line };
      const r = m[1].toLowerCase();
      return { role: r === "user" || r === "caller" ? "caller" : "agent", text: m[2] };
    });
}

/** Speaker-labeled chat rendering of a transcript (Agent vs Caller), PII masked. When timed turns
 * are available, each line shows a timestamp that seeks the recording (click-to-seek). */
function TranscriptChat({
  text,
  turns,
  onSeek,
}: {
  text: string;
  turns?: CallLog["transcript_turns"];
  onSeek?: (t: number) => void;
}) {
  const rows: { role: "agent" | "caller"; text: string; t: number | null }[] =
    turns && turns.length
      ? turns.map((x) => ({ role: x.role === "caller" ? "caller" : "agent", text: x.text, t: x.t }))
      : parseTranscript(text).map((x) => ({ ...x, t: null }));
  return (
    <div className="max-h-80 space-y-2 overflow-y-auto rounded-lg border border-line bg-base p-3">
      {rows.map((t, i) => {
        const agent = t.role === "agent";
        return (
          <div key={i} className={`flex ${agent ? "justify-start" : "justify-end"}`}>
            <div className={`max-w-[85%] rounded-lg px-3 py-1.5 text-xs ${
              agent ? "bg-raised text-ink" : "bg-accent/10 text-ink ring-1 ring-inset ring-accent/20"}`}>
              <div className="mb-0.5 flex items-center gap-2">
                <span className={`text-[10px] font-semibold uppercase tracking-wide ${agent ? "text-accent" : "text-muted"}`}>
                  {agent ? "Agent" : "Caller"}
                </span>
                {t.t != null && onSeek && (
                  <button
                    onClick={() => onSeek(t.t as number)}
                    className="text-[10px] tabular-nums text-faint transition hover:text-accent"
                    title="Play the recording from here"
                  >
                    ▶ {fmtDur(t.t)}
                  </button>
                )}
              </div>
              {redactPhones(t.text)}
            </div>
          </div>
        );
      })}
    </div>
  );
}

function CallItem({ call }: { call: CallLog }) {
  const [open, setOpen] = useState(false);
  const seekRef = useRef<((t: number) => void) | null>(null);
  const toast = useToast();
  return (
    <li className="rounded-xl border border-line bg-surface p-4">
      <div className="flex items-center gap-3">
        <div className="grid h-9 w-9 shrink-0 place-items-center rounded-full bg-raised">
          <Phone className="h-4 w-4 text-muted" />
        </div>
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm font-medium capitalize text-ink">
              {(call.call_type || "call").replace(/[-_]/g, " ")}
            </span>
            <OutcomeBadge status={call.status} disposition={call.disposition_display} />
            {call.quality && <QaBadge quality={call.quality} />}
            {call.brain_provider && <BrainBadge provider={call.brain_provider} />}
          </div>
          <div className="mt-0.5 text-xs text-faint">
            {call.direction && <span className="capitalize">{call.direction}</span>}
            {call.duration_seconds != null && <> · <span className="tabular-nums">{fmtDur(call.duration_seconds)}</span></>}
            {" · "}
            <span title={new Date(call.created_at).toLocaleString()}>{formatDate(call.created_at)}</span>
            {call.provider && <> · <span className="capitalize">{call.provider}</span></>}
          </div>
        </div>
      </div>

      <div className="mt-3">
        <RecordingBlock call={call} seekRef={seekRef} />
      </div>

      {call.summary && <p className="mt-3 text-sm text-muted">{call.summary}</p>}

      <div className="mt-2 flex flex-wrap items-center gap-3 text-xs">
        {call.transcript && (
          <button
            onClick={() => setOpen((o) => !o)}
            className="inline-flex items-center gap-1 text-muted transition hover:text-ink"
          >
            <ChevronDown className={`h-3.5 w-3.5 transition-transform ${open ? "rotate-180" : ""}`} />
            {open ? "Hide transcript" : "Show transcript"}
          </button>
        )}
        {call.sentiment && <span className="text-faint">Sentiment: {call.sentiment}</span>}
      </div>
      {open && call.transcript && (
        <div className="relative mt-3">
          <button
            onClick={() => { navigator.clipboard?.writeText(call.transcript); toast.success("Transcript copied"); }}
            className="absolute right-2 top-2 z-10 inline-flex items-center gap-1 rounded-md border border-line bg-surface px-2 py-1 text-[11px] text-muted transition hover:text-ink"
          >
            <Copy className="h-3 w-3" /> Copy
          </button>
          <TranscriptChat
            text={call.transcript}
            turns={call.transcript_turns}
            onSeek={(t) => seekRef.current?.(t)}
          />
        </div>
      )}
    </li>
  );
}

// Recording audio is served through an authenticated API route (JWT Bearer), so a bare
// <audio src> can't fetch it directly — pull it as a blob once, then play from an object URL.
// ── Shared local UI ─────────────────────────────────────────────────────────

function Panel({
  title,
  icon,
  count,
  children,
}: {
  title: string;
  icon?: React.ReactNode;
  count?: number;
  children: React.ReactNode;
}) {
  return (
    <div className="card">
      <h3 className="flex items-center gap-2 border-b border-line px-5 py-3 section-title">
        {icon}
        {title}
        {count !== undefined && (
          <span className="ml-1 rounded-full bg-raised px-2 py-0.5 text-xs font-medium text-muted">
            {count}
          </span>
        )}
      </h3>
      <div className="p-5">{children}</div>
    </div>
  );
}

function Field({ label, value }: { label: string; value?: string | null }) {
  return (
    <div className="flex justify-between gap-4 border-b border-line/60 py-1.5 last:border-0">
      <span className="text-xs text-faint">{label}</span>
      <span className="text-right text-sm text-ink">{value || "—"}</span>
    </div>
  );
}

function Consent({ ok, label }: { ok: boolean; label: string }) {
  return (
    <span className={`chip ${ok ? "text-success" : "text-faint"}`}>
      {ok ? <Check className="h-3 w-3 text-success" /> : <X className="h-3 w-3 text-faint" />}
      {label}
    </span>
  );
}
