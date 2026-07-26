/**
 * Custom AI question builder and set management (roadmap P4-09, P4-10, P4-11).
 *
 * Two tabs, because they answer different questions: **Questions** is the library of things
 * the AI can ask; **Sets** decides which of them actually run on a given call.
 *
 * The design problem this page has to solve is that a question is not a form field — it is a
 * sentence a stranger will hear on the phone. So the editor leads with the spoken preview and
 * a live sample-answer check (running the REAL validator, not an approximation), and the list
 * shows the condition in plain English rather than as JSON.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Archive,
  ChevronDown,
  ChevronUp,
  Copy,
  History,
  Layers,
  ListChecks,
  Pencil,
  Play,
  Plus,
  RotateCcw,
  Trash2,
} from "lucide-react";
import { useState } from "react";

import {
  api,
  type AIQuestion,
  type AIQuestionInput,
  type AnswerTypeValue,
  type QuestionSet,
} from "../api/client";
import Card from "../components/Card";
import ConfirmDialog from "../components/ConfirmDialog";
import EmptyState from "../components/EmptyState";
import ErrorState from "../components/ErrorState";
import Modal from "../components/Modal";
import QuestionAnalytics from "../components/QuestionAnalytics";
import QuestionEditor from "../components/QuestionEditor";
import { TableSkeleton } from "../components/Skeleton";
import { useToast } from "../components/Toast";
import { apiError } from "../lib/errors";

const ANSWER_TYPE_LABEL: Record<AnswerTypeValue, string> = {
  short_text: "Short text",
  long_text: "Long text",
  yes_no: "Yes / no",
  single_choice: "Single choice",
  multi_choice: "Multiple choice",
  number: "Number",
  currency: "Currency",
  date: "Date",
  time: "Time",
  datetime: "Date & time",
  phone: "Phone",
  email: "Email",
  address: "Address",
  rating: "Rating",
  structured: "Structured",
};

const SET_KINDS = [
  "buyer", "seller", "rental", "investor", "mortgage", "support",
  "appointment_confirmation", "follow_up", "re_engagement", "custom",
];

type Tab = "questions" | "sets" | "analytics";

export default function Questions() {
  const [tab, setTab] = useState<Tab>("questions");

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-xl font-semibold text-ink">AI questions</h1>
        <p className="mt-0.5 text-sm text-muted">
          What your AI representative asks on calls, and which calls it asks them on.
        </p>
      </div>

      <div className="flex gap-1 border-b border-line">
        {([["questions", "Questions"], ["sets", "Sets"], ["analytics", "Analytics"]] as
          [Tab, string][]).map(
          ([value, label]) => (
            <button
              key={value}
              onClick={() => setTab(value)}
              className={`-mb-px border-b-2 px-4 py-2 text-sm font-medium transition ${
                tab === value
                  ? "border-accent text-ink"
                  : "border-transparent text-muted hover:text-ink"
              }`}
            >
              {label}
            </button>
          ),
        )}
      </div>

      {tab === "questions" && <QuestionsTab />}
      {tab === "sets" && <SetsTab />}
      {tab === "analytics" && <QuestionAnalytics />}
    </div>
  );
}

// ─────────────────────────── questions ───────────────────────────

function QuestionsTab() {
  const qc = useQueryClient();
  const toast = useToast();
  const [showArchived, setShowArchived] = useState(false);
  const [editing, setEditing] = useState<AIQuestion | "new" | null>(null);
  const [archiving, setArchiving] = useState<AIQuestion | null>(null);
  const [historyFor, setHistoryFor] = useState<AIQuestion | null>(null);

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["questions", showArchived],
    queryFn: () => api.getQuestions(showArchived ? { archived: 1 } : {}),
  });

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ["questions"] });
    qc.invalidateQueries({ queryKey: ["question-sets"] });
  };

  const save = useMutation({
    mutationFn: ({ id, payload }: { id?: number; payload: AIQuestionInput }) =>
      id ? api.updateQuestion(id, payload) : api.createQuestion(payload),
    onSuccess: () => {
      toast.success("Saved.");
      setEditing(null);
      invalidate();
    },
    onError: (e: unknown) => toast.error(apiError(e, "That didn't save.")),
  });

  const archive = useMutation({
    mutationFn: (id: number) => api.archiveQuestion(id),
    onSuccess: () => {
      toast.success("Archived. Past answers keep pointing at it.");
      setArchiving(null);
      invalidate();
    },
    onError: () => toast.error("That didn't work."),
  });

  const restore = useMutation({
    mutationFn: (id: number) => api.restoreQuestion(id),
    onSuccess: () => { toast.success("Restored."); invalidate(); },
  });

  const reorder = useMutation({
    mutationFn: (order: number[]) => api.reorderQuestions(order),
    onSuccess: invalidate,
    onError: () => toast.error("Couldn't reorder."),
  });

  const rows = data ?? [];

  function move(index: number, delta: number) {
    const next = [...rows];
    const target = index + delta;
    if (target < 0 || target >= next.length) return;
    [next[index], next[target]] = [next[target], next[index]];
    reorder.mutate(next.map((q) => q.id));
  }

  return (
    <>
      <Card
        title="Question library"
        icon={<ListChecks className="h-4 w-4" />}
        count={rows.length}
        actions={
          <div className="flex items-center gap-3">
            <label className="flex cursor-pointer items-center gap-1.5 text-xs text-muted">
              <input
                type="checkbox"
                checked={showArchived}
                onChange={(e) => setShowArchived(e.target.checked)}
                className="accent-accent"
              />
              Show archived
            </label>
            <button className="btn-primary btn-sm" onClick={() => setEditing("new")}>
              <Plus className="h-3.5 w-3.5" />
              New question
            </button>
          </div>
        }
      >
        {isLoading && <TableSkeleton rows={4} />}
        {isError && <ErrorState onRetry={() => refetch()} />}

        {!isLoading && !isError && rows.length === 0 && (
          <EmptyState
            icon={<ListChecks className="h-5 w-5" />}
            title="No questions yet"
            hint="Add the things you want the AI to find out on every call. It weaves them into the conversation rather than reading them as a list."
            action={
              <button className="btn-primary btn-sm" onClick={() => setEditing("new")}>
                <Plus className="h-3.5 w-3.5" />
                New question
              </button>
            }
          />
        )}

        {rows.length > 0 && (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th className="w-16">Order</th>
                  <th>Question</th>
                  <th>Type</th>
                  <th>Asked when</th>
                  <th className="w-24">Answers</th>
                  <th className="w-40" />
                </tr>
              </thead>
              <tbody>
                {rows.map((q, i) => (
                  <tr key={q.id} className={q.is_archived ? "opacity-60" : ""}>
                    <td>
                      <div className="flex flex-col">
                        <button
                          className="text-faint transition hover:text-ink disabled:opacity-30"
                          aria-label={`Move ${q.title} up`}
                          disabled={i === 0 || reorder.isPending}
                          onClick={() => move(i, -1)}
                        >
                          <ChevronUp className="h-3.5 w-3.5" />
                        </button>
                        <button
                          className="text-faint transition hover:text-ink disabled:opacity-30"
                          aria-label={`Move ${q.title} down`}
                          disabled={i === rows.length - 1 || reorder.isPending}
                          onClick={() => move(i, 1)}
                        >
                          <ChevronDown className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </td>
                    <td>
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium text-ink">{q.title}</span>
                        {q.is_required && (
                          <span className="badge bg-accent/15 text-accent">Required</span>
                        )}
                        {!q.is_active && !q.is_archived && (
                          <span className="badge bg-raised text-muted">Off</span>
                        )}
                        {q.is_archived && (
                          <span className="badge bg-raised text-faint">Archived</span>
                        )}
                        <span className="chip font-mono">{q.internal_key}</span>
                      </div>
                      <p className="mt-0.5 text-xs text-muted">“{q.question_text}”</p>
                    </td>
                    <td className="text-sm text-muted">
                      {ANSWER_TYPE_LABEL[q.answer_type] ?? q.answer_type}
                      {q.requires_readback && (
                        <span className="ml-1.5 text-[11px] text-faint"
                              title="Read back to the caller before it counts as confirmed">
                          · read back
                        </span>
                      )}
                    </td>
                    <td className="max-w-[16rem] text-xs text-muted">
                      {q.condition_summary === "always" ? (
                        <span className="text-faint">Always</span>
                      ) : (
                        <span className="break-words">{q.condition_summary}</span>
                      )}
                      <div className="mt-0.5 text-[11px] text-faint">
                        {[q.ask_on_inbound && "inbound", q.ask_on_outbound && "outbound"]
                          .filter(Boolean)
                          .join(" · ")}
                      </div>
                    </td>
                    <td className="tabular-nums text-sm text-muted">{q.answer_count ?? 0}</td>
                    <td>
                      <div className="flex justify-end gap-1">
                        <button
                          className="btn-ghost btn-sm"
                          onClick={() => setHistoryFor(q)}
                          aria-label={`Version history for ${q.title}`}
                          title={`v${q.version}`}
                        >
                          <History className="h-3.5 w-3.5" />
                        </button>
                        <button
                          className="btn-ghost btn-sm"
                          onClick={() => setEditing(q)}
                          aria-label={`Edit ${q.title}`}
                        >
                          <Pencil className="h-3.5 w-3.5" />
                        </button>
                        {q.is_archived ? (
                          <button
                            className="btn-ghost btn-sm"
                            onClick={() => restore.mutate(q.id)}
                            aria-label={`Restore ${q.title}`}
                          >
                            <RotateCcw className="h-3.5 w-3.5" />
                          </button>
                        ) : (
                          <button
                            className="btn-ghost btn-sm"
                            onClick={() => setArchiving(q)}
                            aria-label={`Archive ${q.title}`}
                          >
                            <Archive className="h-3.5 w-3.5" />
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {editing && (
        <QuestionEditor
          question={editing === "new" ? null : editing}
          pending={save.isPending}
          onClose={() => setEditing(null)}
          onSave={(payload) =>
            save.mutate({ id: editing === "new" ? undefined : editing.id, payload })
          }
        />
      )}

      <ConfirmDialog
        open={archiving !== null}
        onClose={() => setArchiving(null)}
        onConfirm={() => archiving && archive.mutate(archiving.id)}
        title="Archive this question?"
        message={
          <>
            The AI stops asking “{archiving?.title}” and it is removed from every set.
            <br />
            <strong className="text-ink">Answers already collected are kept</strong> — they
            stay on the leads and calls that gave them.
          </>
        }
        confirmLabel="Archive"
        tone="danger"
        pending={archive.isPending}
      />

      {historyFor && (
        <RevisionHistory question={historyFor} onClose={() => setHistoryFor(null)} />
      )}
    </>
  );
}

function RevisionHistory({ question, onClose }: { question: AIQuestion; onClose: () => void }) {
  const { data, isLoading } = useQuery({
    queryKey: ["question-revisions", question.id],
    queryFn: () => api.questionRevisions(question.id),
  });

  return (
    <Modal open onClose={onClose} title={`History — ${question.title}`} wide>
      {isLoading && <TableSkeleton rows={3} />}
      {data && (
        <div className="space-y-3">
          <div className="rounded-lg border border-accent/25 bg-accent/5 p-3">
            <p className="text-xs font-semibold uppercase tracking-wide text-faint">
              Current — v{data.current_version}
            </p>
            <p className="mt-1 text-sm text-ink">“{question.question_text}”</p>
          </div>
          {data.revisions.length === 0 && (
            <p className="text-sm text-muted">No earlier versions — this is the original.</p>
          )}
          {data.revisions.map((rev) => (
            <div key={rev.id} className="rounded-lg border border-line bg-raised/40 p-3">
              <p className="text-xs font-semibold uppercase tracking-wide text-faint">
                v{rev.version} · {new Date(rev.created_at).toLocaleDateString()}
                {rev.created_by ? ` · ${rev.created_by}` : ""}
              </p>
              <p className="mt-1 text-sm text-ink">“{rev.question_text}”</p>
              {rev.reason && <p className="mt-1 text-xs text-muted">{rev.reason}</p>}
            </div>
          ))}
          <p className="text-xs text-faint">
            Answers recorded against an older version still show the wording that was actually
            spoken at the time.
          </p>
        </div>
      )}
    </Modal>
  );
}

// ─────────────────────────── sets ───────────────────────────

function SetsTab() {
  const qc = useQueryClient();
  const toast = useToast();
  const [editing, setEditing] = useState<QuestionSet | null>(null);
  const [creating, setCreating] = useState(false);
  const [deleting, setDeleting] = useState<QuestionSet | null>(null);

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["question-sets"],
    queryFn: () => api.getQuestionSets(),
  });
  const questions = useQuery({ queryKey: ["questions", false], queryFn: () => api.getQuestions() });

  const invalidate = () => qc.invalidateQueries({ queryKey: ["question-sets"] });

  const create = useMutation({
    mutationFn: (name: string) => api.createQuestionSet({ name, kind: "custom" }),
    onSuccess: (set) => { toast.success("Set created."); setCreating(false); invalidate(); setEditing(set); },
    onError: (e: unknown) => toast.error(apiError(e, "Couldn't create that set.")),
  });
  const activate = useMutation({
    mutationFn: ({ id, active }: { id: number; active: boolean }) =>
      api.activateQuestionSet(id, active),
    onSuccess: (set) => {
      toast.success(set.is_active ? "Set is live on matching calls." : "Set paused.");
      invalidate();
    },
    onError: (e: unknown) => toast.error(apiError(e, "Couldn't change that.")),
  });
  const duplicate = useMutation({
    mutationFn: (id: number) => api.duplicateQuestionSet(id),
    onSuccess: () => { toast.success("Copied."); invalidate(); },
    onError: (e: unknown) => toast.error(apiError(e, "Couldn't copy that.")),
  });
  const remove = useMutation({
    mutationFn: (id: number) => api.deleteQuestionSet(id),
    onSuccess: () => { toast.success("Deleted."); setDeleting(null); invalidate(); },
  });

  const sets = data ?? [];

  return (
    <>
      <Card
        title="Question sets"
        icon={<Layers className="h-4 w-4" />}
        count={sets.length}
        subtitle="A set decides which questions run on which calls. Several can be live at once — the most specific match wins."
        actions={
          <button className="btn-primary btn-sm" onClick={() => setCreating(true)}>
            <Plus className="h-3.5 w-3.5" />
            New set
          </button>
        }
      >
        {isLoading && <TableSkeleton rows={3} />}
        {isError && <ErrorState onRetry={() => refetch()} />}

        {!isLoading && !isError && sets.length === 0 && (
          <EmptyState
            icon={<Layers className="h-5 w-5" />}
            title="No sets yet"
            hint="Group your questions into a set, then activate it to start collecting answers on calls."
          />
        )}

        <div className="grid gap-3 sm:grid-cols-2">
          {sets.map((set) => (
            <div key={set.id} className="card card-hover p-4">
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <p className="truncate font-medium text-ink">{set.name}</p>
                  <p className="mt-0.5 text-xs text-muted">
                    {set.kind.replace(/_/g, " ")} · v{set.version} · {set.question_count}{" "}
                    question{set.question_count === 1 ? "" : "s"}
                  </p>
                </div>
                <span
                  className={`badge ${
                    set.is_active ? "bg-success/15 text-success" : "bg-raised text-muted"
                  }`}
                >
                  {set.is_active ? "Live" : "Paused"}
                </span>
              </div>

              <p className="mt-2 text-xs text-faint">
                {[
                  set.direction === "both" ? "inbound & outbound" : set.direction,
                  set.service_interest || null,
                  `used on ${set.usage_count} call${set.usage_count === 1 ? "" : "s"}`,
                ]
                  .filter(Boolean)
                  .join(" · ")}
              </p>

              <div className="mt-3 flex flex-wrap gap-1.5">
                <button
                  className="btn-outline btn-sm"
                  onClick={() => setEditing(set)}
                  aria-label={`Edit questions in ${set.name}`}
                >
                  <Pencil className="h-3.5 w-3.5" />
                  Questions
                </button>
                <button
                  className="btn-outline btn-sm"
                  onClick={() => activate.mutate({ id: set.id, active: !set.is_active })}
                  disabled={activate.isPending}
                  aria-label={`${set.is_active ? "Pause" : "Activate"} ${set.name}`}
                >
                  <Play className="h-3.5 w-3.5" />
                  {set.is_active ? "Pause" : "Activate"}
                </button>
                <button
                  className="btn-ghost btn-sm"
                  onClick={() => duplicate.mutate(set.id)}
                  aria-label={`Duplicate ${set.name}`}
                >
                  <Copy className="h-3.5 w-3.5" />
                </button>
                <button
                  className="btn-ghost btn-sm"
                  onClick={() => setDeleting(set)}
                  aria-label={`Delete ${set.name}`}
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>
          ))}
        </div>
      </Card>

      {creating && (
        <NameSetModal
          pending={create.isPending}
          onClose={() => setCreating(false)}
          onSave={(name) => create.mutate(name)}
        />
      )}

      {editing && (
        <SetMembershipModal
          set={editing}
          allQuestions={questions.data ?? []}
          onClose={() => setEditing(null)}
          onSaved={() => { setEditing(null); invalidate(); }}
        />
      )}

      <ConfirmDialog
        open={deleting !== null}
        onClose={() => setDeleting(null)}
        onConfirm={() => deleting && remove.mutate(deleting.id)}
        title="Delete this set?"
        message={
          <>
            “{deleting?.name}” stops running on calls. The questions themselves and every
            answer already collected are kept.
          </>
        }
        confirmLabel="Delete"
        tone="danger"
        pending={remove.isPending}
      />
    </>
  );
}

function NameSetModal({
  pending, onClose, onSave,
}: { pending: boolean; onClose: () => void; onSave: (name: string) => void }) {
  const [name, setName] = useState("");
  return (
    <Modal
      open
      onClose={onClose}
      title="New question set"
      footer={
        <>
          <button className="btn-ghost" onClick={onClose} disabled={pending}>Cancel</button>
          <button
            className="btn-primary"
            disabled={pending || !name.trim()}
            onClick={() => onSave(name.trim())}
          >
            Create
          </button>
        </>
      }
    >
      <label className="label" htmlFor="set-name">Name</label>
      <input
        id="set-name"
        className="input"
        value={name}
        onChange={(e) => setName(e.target.value)}
        placeholder="e.g. Buyer discovery"
      />
      <p className="field-hint">You'll pick the questions next.</p>
    </Modal>
  );
}

function SetMembershipModal({
  set, allQuestions, onClose, onSaved,
}: {
  set: QuestionSet;
  allQuestions: AIQuestion[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const toast = useToast();
  const [chosen, setChosen] = useState<{ question: number; required_override: boolean | null }[]>(
    set.items.map((i) => ({ question: i.question.id, required_override: i.required_override })),
  );
  const [meta, setMeta] = useState({
    kind: set.kind,
    direction: set.direction,
    service_interest: set.service_interest,
  });

  const save = useMutation({
    mutationFn: async () => {
      await api.updateQuestionSet(set.id, meta);
      return api.setQuestionSetItems(set.id, chosen);
    },
    onSuccess: () => { toast.success("Set updated."); onSaved(); },
    onError: (e: unknown) => toast.error(apiError(e, "That didn't save.")),
  });

  const byId = new Map(allQuestions.map((q) => [q.id, q]));
  const available = allQuestions.filter((q) => !chosen.some((c) => c.question === q.id));

  function move(index: number, delta: number) {
    const next = [...chosen];
    const target = index + delta;
    if (target < 0 || target >= next.length) return;
    [next[index], next[target]] = [next[target], next[index]];
    setChosen(next);
  }

  return (
    <Modal
      open
      onClose={onClose}
      wide
      title={`${set.name} — questions`}
      footer={
        <>
          <button className="btn-ghost" onClick={onClose} disabled={save.isPending}>
            Cancel
          </button>
          <button className="btn-primary" disabled={save.isPending} onClick={() => save.mutate()}>
            Save set
          </button>
        </>
      }
    >
      <div className="space-y-4">
        <div className="grid gap-3 sm:grid-cols-3">
          <div>
            <label className="label" htmlFor="set-kind">Workflow</label>
            <select
              id="set-kind"
              className="select"
              value={meta.kind}
              onChange={(e) => setMeta({ ...meta, kind: e.target.value })}
            >
              {SET_KINDS.map((k) => (
                <option key={k} value={k}>{k.replace(/_/g, " ")}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="label" htmlFor="set-direction">Runs on</label>
            <select
              id="set-direction"
              className="select"
              value={meta.direction}
              onChange={(e) =>
                setMeta({ ...meta, direction: e.target.value as QuestionSet["direction"] })
              }
            >
              <option value="both">Inbound &amp; outbound</option>
              <option value="inbound">Inbound only</option>
              <option value="outbound">Outbound only</option>
            </select>
          </div>
          <div>
            <label className="label" htmlFor="set-service">Service interest</label>
            <input
              id="set-service"
              className="input"
              value={meta.service_interest}
              onChange={(e) => setMeta({ ...meta, service_interest: e.target.value })}
              placeholder="any"
            />
            <p className="field-hint">Blank = any lead.</p>
          </div>
        </div>

        <div>
          <p className="label">In this set — asked in this order</p>
          {chosen.length === 0 && (
            <p className="rounded-lg border border-dashed border-line p-4 text-sm text-muted">
              No questions yet. Add some from the list below.
            </p>
          )}
          <ul className="space-y-1.5">
            {chosen.map((row, i) => {
              const q = byId.get(row.question);
              if (!q) return null;
              return (
                <li
                  key={row.question}
                  className="flex items-center gap-2 rounded-lg border border-line bg-raised/40 px-3 py-2"
                >
                  <div className="flex flex-col">
                    <button
                      className="text-faint transition hover:text-ink disabled:opacity-30"
                      aria-label={`Move ${q.title} up`}
                      disabled={i === 0}
                      onClick={() => move(i, -1)}
                    >
                      <ChevronUp className="h-3 w-3" />
                    </button>
                    <button
                      className="text-faint transition hover:text-ink disabled:opacity-30"
                      aria-label={`Move ${q.title} down`}
                      disabled={i === chosen.length - 1}
                      onClick={() => move(i, 1)}
                    >
                      <ChevronDown className="h-3 w-3" />
                    </button>
                  </div>
                  <span className="min-w-0 flex-1 truncate text-sm text-ink">{q.title}</span>
                  <label className="flex items-center gap-1.5 text-xs text-muted">
                    <input
                      type="checkbox"
                      className="accent-accent"
                      checked={row.required_override ?? q.is_required}
                      onChange={(e) => {
                        const next = [...chosen];
                        next[i] = { ...row, required_override: e.target.checked };
                        setChosen(next);
                      }}
                    />
                    Required
                  </label>
                  <button
                    className="btn-ghost btn-sm"
                    aria-label={`Remove ${q.title} from the set`}
                    onClick={() => setChosen(chosen.filter((c) => c.question !== row.question))}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </li>
              );
            })}
          </ul>
        </div>

        {available.length > 0 && (
          <div>
            <p className="label">Add a question</p>
            <div className="flex flex-wrap gap-1.5">
              {available.map((q) => (
                <button
                  key={q.id}
                  className="chip transition hover:border-accent/40 hover:text-ink"
                  onClick={() =>
                    setChosen([...chosen, { question: q.id, required_override: null }])
                  }
                >
                  <Plus className="h-3 w-3" />
                  {q.title}
                </button>
              ))}
            </div>
          </div>
        )}
      </div>
    </Modal>
  );
}

