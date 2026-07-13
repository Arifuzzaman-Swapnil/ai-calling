import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Ban,
  Calendar,
  Check,
  ChevronDown,
  Clock,
  FileText,
  Mail,
  MessageSquare,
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
import { useEffect, useState, type ReactNode } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { api } from "../api/client";
import EmptyState from "../components/EmptyState";
import ErrorState from "../components/ErrorState";
import Modal from "../components/Modal";
import ScoreBadge from "../components/ScoreBadge";
import { SkeletonText } from "../components/Skeleton";
import Spinner from "../components/Spinner";
import StatusBadge from "../components/StatusBadge";
import { useToast } from "../components/Toast";
import { budgetRange, formatDate, formatInTz, timeAgo } from "../lib/format";
import type { CallLog, CallScript, CallScriptObjection, LeadDetail as LeadDetailT, Message } from "../types";

export default function LeadDetail() {
  const { id } = useParams();
  const qc = useQueryClient();
  const toast = useToast();

  const { data: lead, isLoading, isError, refetch } = useQuery({
    queryKey: ["lead", id],
    queryFn: () => api.getLead(id!),
    enabled: !!id,
  });

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["lead", id] });
    qc.invalidateQueries({ queryKey: ["leads"] });
    qc.invalidateQueries({ queryKey: ["metrics"] });
  };

  const callMut = useMutation({
    mutationFn: () => api.callLead(Number(id)),
    onSuccess: (data) => {
      if (data.started) toast.success("Call started.");
      else toast.info(`Skipped: ${data.reason}`);
      refresh();
    },
    onError: (err: any) => {
      const d = err?.response?.data;
      const msg = d?.detail || d?.error || d?.reason || "Call failed — check telephony configuration.";
      toast.error(msg);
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

  const navigate = useNavigate();
  const [editOpen, setEditOpen] = useState(false);

  const deleteMut = useMutation({
    mutationFn: () => api.deleteLead(Number(id)),
    onSuccess: () => {
      toast.success("Lead moved to bin.");
      refresh();
      navigate("/leads");
    },
    onError: () => toast.error("Could not delete lead."),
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
            onClick={() => callMut.mutate()}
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
          <button className="btn-outline" onClick={() => setEditOpen(true)}>
            <Pencil className="h-4 w-4" />
            Edit
          </button>
          <button
            className="btn-danger"
            onClick={() => dncMut.mutate()}
            disabled={dncMut.isPending || lead.is_dnc}
          >
            <Ban className="h-4 w-4" />
            Mark DNC
          </button>
          <button
            className="btn-ghost text-danger hover:text-danger"
            onClick={() => {
              if (window.confirm("Move this lead to the bin? Its call history is kept, and an admin can restore it."))
                deleteMut.mutate();
            }}
            disabled={deleteMut.isPending}
          >
            <Trash2 className="h-4 w-4" />
            Delete
          </button>
        </div>
      </div>

      {editOpen && <LeadEditModal lead={lead} onClose={() => setEditOpen(false)} />}

      <div className="grid gap-6 lg:grid-cols-3">
        {/* Left: qualification + source */}
        <div className="space-y-6">
          <Panel title="Qualification">
            <Field label="Target locations" value={lead.target_locations} />
            <Field label="Property type" value={lead.property_type} />
            <Field label="Budget" value={budgetRange(lead.budget_min, lead.budget_max)} />
            <Field label="Timeline" value={lead.timeline} />
            <Field label="Financing" value={lead.financing_status} />
            <Field label="Next action" value={lead.next_action} />
          </Panel>
          <Panel title="Source">
            <Field label="Lead source" value={lead.lead_source} />
            <Field label="Source page" value={lead.source_page} />
            {lead.message && <Field label="Message" value={lead.message} />}
          </Panel>
        </div>

        {/* Middle+right: script, calls, appointments, messages */}
        <div className="space-y-6 lg:col-span-2">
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

function fmtDuration(s: number | null): string {
  if (s == null) return "";
  return `${Math.floor(s / 60)}m ${s % 60}s`;
}

/** Loads the recording through the authed proxy on demand (a raw <audio src> can't send the
 *  Bearer token, and Twilio recording URLs are private), then plays it. */
function RecordingPlayer({ callId }: { callId: number }) {
  const [src, setSrc] = useState<string | null>(null);
  const [state, setState] = useState<"idle" | "loading" | "error">("idle");

  // Free the object URL when it changes or the row unmounts.
  useEffect(() => () => { if (src) URL.revokeObjectURL(src); }, [src]);

  if (src) {
    return <audio controls autoPlay src={src} className="h-8 w-56" title="Call recording" />;
  }
  if (state === "loading") return <span className="text-faint">Loading recording…</span>;
  if (state === "error") return <span className="text-faint">Recording unavailable</span>;
  return (
    <button
      onClick={() => {
        setState("loading");
        api
          .getCallRecording(callId)
          .then((url) => { setSrc(url); setState("idle"); })
          .catch(() => setState("error"));
      }}
      className="inline-flex items-center gap-1 text-muted transition hover:text-ink"
    >
      <Play className="h-3.5 w-3.5" /> Play recording
    </button>
  );
}

function CallItem({ call }: { call: CallLog }) {
  const [open, setOpen] = useState(false);
  return (
    <li className="rounded-lg border border-line p-4">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Phone className="h-4 w-4 text-faint" />
          <span className="text-sm font-medium text-ink">{call.call_type}</span>
          {call.disposition_display && <span className="chip">{call.disposition_display}</span>}
        </div>
        <div className="flex items-center gap-2 text-xs text-faint">
          {call.duration_seconds != null && <span>{fmtDuration(call.duration_seconds)}</span>}
          <span>{formatDate(call.created_at)}</span>
        </div>
      </div>
      {call.summary && <p className="mt-2 text-sm text-muted">{call.summary}</p>}
      <div className="mt-2 flex flex-wrap items-center gap-3 text-xs">
        {call.recording_url && <RecordingPlayer callId={call.id} />}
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
      {call.analysis && <CallQuality analysis={call.analysis} />}
      {open && call.transcript && (
        <pre className="mt-3 max-h-60 overflow-y-auto whitespace-pre-wrap rounded-lg border border-line bg-base p-3 text-xs text-muted">
          {call.transcript}
        </pre>
      )}
    </li>
  );
}

function CallQuality({ analysis }: { analysis: NonNullable<CallLog["analysis"]> }) {
  const { ai_score, hallucination_detected, objection_handling_score, improvement_suggestions } = analysis;
  // green >=80, amber >=60, red below — a quick at-a-glance QA read
  const tone = (s: number | null) =>
    s == null ? "text-faint" : s >= 80 ? "text-emerald-600" : s >= 60 ? "text-amber-600" : "text-red-600";
  return (
    <div className="mt-3 rounded-lg border border-line bg-base p-3 text-xs">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
        <span className="font-medium text-muted">AI QA</span>
        {ai_score != null && (
          <span className={tone(ai_score)}>Score {ai_score}/100</span>
        )}
        {objection_handling_score != null && (
          <span className={tone(objection_handling_score)}>Objections {objection_handling_score}/100</span>
        )}
        {hallucination_detected && (
          <span className="inline-flex items-center gap-1 font-medium text-red-600">
            <AlertTriangle className="h-3.5 w-3.5" /> Possible hallucination
          </span>
        )}
      </div>
      {improvement_suggestions && (
        <p className="mt-1.5 text-muted">{improvement_suggestions}</p>
      )}
    </div>
  );
}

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

const STATUS_OPTS = ["new", "calling", "contacted", "booked", "transferred", "callback", "no_answer", "nurture", "closed", "dnc"];
const URGENCY_OPTS = ["hot", "warm", "nurture", "unqualified", "unknown"];
const SERVICE_OPTS = ["buying", "selling", "rental", "investor", "mortgage", "insurance", "foreclosure", "career", "general"];

function LeadEditModal({ lead, onClose }: { lead: LeadDetailT; onClose: () => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const [form, setForm] = useState({
    first_name: lead.first_name ?? "",
    last_name: lead.last_name ?? "",
    phone: lead.phone ?? "",
    email: lead.email ?? "",
    service_interest: lead.service_interest ?? "general",
    status: lead.status ?? "new",
    urgency_score: lead.urgency_score ?? "unknown",
    target_locations: lead.target_locations ?? "",
    property_type: lead.property_type ?? "",
    budget_min: lead.budget_min ?? "",
    budget_max: lead.budget_max ?? "",
    timeline: lead.timeline ?? "",
    financing_status: lead.financing_status ?? "",
    next_action: lead.next_action ?? "",
    message: lead.message ?? "",
  });
  const upd = (patch: Partial<typeof form>) => setForm((f) => ({ ...f, ...patch }));

  const saveMut = useMutation({
    mutationFn: () => {
      const payload: Record<string, unknown> = { ...form };
      // send numbers (or null) for budget, not "" strings
      payload.budget_min = form.budget_min === "" ? null : Number(form.budget_min);
      payload.budget_max = form.budget_max === "" ? null : Number(form.budget_max);
      return api.updateLead(lead.id, payload as Partial<LeadDetailT>);
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["lead", String(lead.id)] });
      qc.invalidateQueries({ queryKey: ["leads"] });
      qc.invalidateQueries({ queryKey: ["metrics"] });
      toast.success("Lead updated.");
      onClose();
    },
    onError: () => toast.error("Couldn’t update lead."),
  });

  return (
    <Modal
      open
      onClose={onClose}
      title="Edit lead"
      wide
      footer={
        <>
          <button className="btn-ghost" onClick={onClose} disabled={saveMut.isPending}>Cancel</button>
          <button className="btn-primary" onClick={() => saveMut.mutate()} disabled={saveMut.isPending}>
            {saveMut.isPending ? (<><RefreshCw className="h-4 w-4 animate-spin" /> Saving…</>) : (<><Check className="h-4 w-4" /> Save</>)}
          </button>
        </>
      }
    >
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <EditField label="First name"><input className="input" value={form.first_name} onChange={(e) => upd({ first_name: e.target.value })} /></EditField>
        <EditField label="Last name"><input className="input" value={form.last_name} onChange={(e) => upd({ last_name: e.target.value })} /></EditField>
        <EditField label="Phone"><input className="input" value={form.phone} onChange={(e) => upd({ phone: e.target.value })} /></EditField>
        <EditField label="Email"><input className="input" value={form.email} onChange={(e) => upd({ email: e.target.value })} /></EditField>
        <EditField label="Status">
          <select className="input" value={form.status} onChange={(e) => upd({ status: e.target.value })}>
            {STATUS_OPTS.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
        </EditField>
        <EditField label="Urgency">
          <select className="input" value={form.urgency_score} onChange={(e) => upd({ urgency_score: e.target.value as typeof form.urgency_score })}>
            {URGENCY_OPTS.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
        </EditField>
        <EditField label="Service interest">
          <select className="input" value={form.service_interest} onChange={(e) => upd({ service_interest: e.target.value })}>
            {SERVICE_OPTS.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
        </EditField>
        <EditField label="Target locations"><input className="input" value={form.target_locations} onChange={(e) => upd({ target_locations: e.target.value })} /></EditField>
        <EditField label="Property type"><input className="input" value={form.property_type} onChange={(e) => upd({ property_type: e.target.value })} /></EditField>
        <EditField label="Timeline"><input className="input" value={form.timeline} onChange={(e) => upd({ timeline: e.target.value })} /></EditField>
        <EditField label="Budget min"><input className="input" type="number" value={form.budget_min} onChange={(e) => upd({ budget_min: e.target.value })} /></EditField>
        <EditField label="Budget max"><input className="input" type="number" value={form.budget_max} onChange={(e) => upd({ budget_max: e.target.value })} /></EditField>
        <EditField label="Financing"><input className="input" value={form.financing_status} onChange={(e) => upd({ financing_status: e.target.value })} /></EditField>
        <EditField label="Next action"><input className="input" value={form.next_action} onChange={(e) => upd({ next_action: e.target.value })} /></EditField>
        <div className="sm:col-span-2">
          <EditField label="Message / notes"><textarea className="textarea min-h-[80px]" value={form.message} onChange={(e) => upd({ message: e.target.value })} /></EditField>
        </div>
      </div>
    </Modal>
  );
}

function EditField({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="block">
      <span className="mb-1 block text-xs font-medium text-faint">{label}</span>
      {children}
    </label>
  );
}
