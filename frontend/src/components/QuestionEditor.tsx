/**
 * The question editor (roadmap P4-09, P4-10).
 *
 * A question is a sentence a stranger hears on the phone, not a form field — so this leads
 * with what will actually be SAID and lets the author try a sample answer against the real
 * server-side validator before saving. Guessing at what the AI will accept is how you ship a
 * currency question that rejects "about 500k".
 *
 * The condition builder is deliberately a flat list of rules joined by all/any rather than an
 * arbitrarily nestable tree: the backend supports nesting, but two levels of boolean logic in
 * a modal is where usability collapses, and every condition anyone has actually needed so far
 * is one level deep. Deeper trees authored elsewhere still round-trip untouched.
 */
import { useMutation } from "@tanstack/react-query";
import { Plus, Sparkles, Trash2, Volume2 } from "lucide-react";
import { useMemo, useState } from "react";

import {
  api,
  type AIQuestion,
  type AIQuestionInput,
  type AnswerOption,
  type AnswerTypeValue,
  type ConditionOperator,
  type ConditionRule,
  type ConditionSource,
} from "../api/client";
import Modal from "./Modal";

const ANSWER_TYPES: { value: AnswerTypeValue; label: string; hint?: string }[] = [
  { value: "short_text", label: "Short text" },
  { value: "long_text", label: "Long text" },
  { value: "yes_no", label: "Yes / no" },
  { value: "single_choice", label: "Single choice" },
  { value: "multi_choice", label: "Multiple choice" },
  { value: "number", label: "Number" },
  { value: "currency", label: "Currency", hint: "Read back before confirming" },
  { value: "date", label: "Date", hint: "Read back before confirming" },
  { value: "time", label: "Time", hint: "Read back before confirming" },
  { value: "datetime", label: "Date & time", hint: "Read back before confirming" },
  { value: "phone", label: "Phone", hint: "Read back before confirming" },
  { value: "email", label: "Email", hint: "Read back before confirming" },
  { value: "address", label: "Address", hint: "Read back before confirming" },
  { value: "rating", label: "Rating" },
  { value: "structured", label: "Structured" },
];

const CHOICE_TYPES: AnswerTypeValue[] = ["single_choice", "multi_choice"];
const RANGE_TYPES: AnswerTypeValue[] = ["number", "currency", "rating"];

const OPERATORS: { value: ConditionOperator; label: string }[] = [
  { value: "equals", label: "is" },
  { value: "not_equals", label: "is not" },
  { value: "contains", label: "contains" },
  { value: "not_contains", label: "does not contain" },
  { value: "empty", label: "is empty" },
  { value: "not_empty", label: "is not empty" },
  { value: "greater_than", label: "is more than" },
  { value: "less_than", label: "is less than" },
  { value: "before", label: "is before" },
  { value: "after", label: "is after" },
];

const SOURCES: { value: ConditionSource; label: string }[] = [
  { value: "answer", label: "Another answer" },
  { value: "lead", label: "Lead field" },
  { value: "service", label: "Service interest" },
  { value: "campaign", label: "Campaign" },
  { value: "appointment_type", label: "Appointment type" },
];

const VALUELESS: ConditionOperator[] = ["empty", "not_empty"];

function blankQuestion(): AIQuestionInput {
  return {
    title: "",
    internal_key: "",
    question_text: "",
    spoken_variations: [],
    answer_type: "short_text",
    answer_options: [],
    validation_rules: {},
    is_required: false,
    is_active: true,
    ask_on_inbound: true,
    ask_on_outbound: true,
    condition_rules: {},
    service_interest: "",
    stale_after_days: 0,
  };
}

/** Flatten the stored rule tree into the flat list the UI edits. */
function toFlat(rules: unknown): { match: "all" | "any"; rules: ConditionRule[] } {
  const node = rules as { match?: "all" | "any"; rules?: unknown[] } | undefined;
  if (!node || typeof node !== "object") return { match: "all", rules: [] };
  if (Array.isArray(node.rules)) {
    return {
      match: node.match === "any" ? "any" : "all",
      // Nested groups are dropped from the EDITOR only when the author changes something;
      // an untouched question round-trips because we only write back on save.
      rules: node.rules.filter(
        (r): r is ConditionRule => Boolean(r) && typeof r === "object" && !("rules" in (r as object)),
      ),
    };
  }
  if ("operator" in node) return { match: "all", rules: [node as unknown as ConditionRule] };
  return { match: "all", rules: [] };
}

export default function QuestionEditor({
  question,
  pending,
  onClose,
  onSave,
}: {
  question: AIQuestion | null;
  pending: boolean;
  onClose: () => void;
  onSave: (payload: AIQuestionInput) => void;
}) {
  const [form, setForm] = useState<AIQuestionInput>(() =>
    question
      ? {
          title: question.title,
          internal_key: question.internal_key,
          question_text: question.question_text,
          spoken_variations: question.spoken_variations ?? [],
          answer_type: question.answer_type,
          answer_options: question.answer_options ?? [],
          validation_rules: question.validation_rules ?? {},
          is_required: question.is_required,
          is_active: question.is_active,
          ask_on_inbound: question.ask_on_inbound,
          ask_on_outbound: question.ask_on_outbound,
          condition_rules: question.condition_rules ?? {},
          service_interest: question.service_interest,
          stale_after_days: question.stale_after_days ?? 0,
        }
      : blankQuestion(),
  );
  const [cond, setCond] = useState(() => toFlat(question?.condition_rules));
  const [sample, setSample] = useState("");

  const isChoice = CHOICE_TYPES.includes(form.answer_type as AnswerTypeValue);
  const isRange = RANGE_TYPES.includes(form.answer_type as AnswerTypeValue);

  const preview = useMutation({
    mutationFn: () =>
      api.previewQuestion({
        ...form,
        ...(question ? { question_id: question.id } : {}),
        sample_answer: sample,
      }),
  });

  const set = (patch: Partial<AIQuestionInput>) => setForm((f) => ({ ...f, ...patch }));

  /** Derive a key from the title so the author never has to think about it. */
  function onTitleChange(title: string) {
    const autoKey =
      !question &&
      (form.internal_key === "" ||
        form.internal_key === slugify(String(form.title ?? "")));
    set({ title, ...(autoKey ? { internal_key: slugify(title) } : {}) });
  }

  function submit() {
    const rules =
      cond.rules.length === 0
        ? {}
        : cond.rules.length === 1
          ? cond.rules[0]
          : { match: cond.match, rules: cond.rules };
    onSave({ ...form, condition_rules: rules as AIQuestionInput["condition_rules"] });
  }

  const canSave =
    Boolean(String(form.title ?? "").trim()) &&
    Boolean(String(form.question_text ?? "").trim()) &&
    Boolean(String(form.internal_key ?? "").trim()) &&
    (!isChoice || (form.answer_options ?? []).length > 0) &&
    (form.ask_on_inbound || form.ask_on_outbound);

  return (
    <Modal
      open
      onClose={onClose}
      wide
      title={question ? `Edit — ${question.title}` : "New question"}
      footer={
        <>
          <button className="btn-ghost" onClick={onClose} disabled={pending}>Cancel</button>
          <button className="btn-primary" disabled={pending || !canSave} onClick={submit}>
            {question ? "Save changes" : "Create question"}
          </button>
        </>
      }
    >
      <div className="space-y-5">
        {question && (
          <p className="rounded-lg border border-line bg-raised/50 p-2.5 text-xs text-muted">
            Editing the spoken wording, type or options creates <strong className="text-ink">
            version {question.version + 1}</strong>. Answers already collected keep the wording
            that was actually used.
          </p>
        )}

        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            <label className="label" htmlFor="q-title">Name</label>
            <input
              id="q-title"
              className="input"
              value={String(form.title ?? "")}
              onChange={(e) => onTitleChange(e.target.value)}
              placeholder="Budget"
            />
            <p className="field-hint">Internal only — the caller never hears this.</p>
          </div>
          <div>
            <label className="label" htmlFor="q-key">Key</label>
            <input
              id="q-key"
              className="input font-mono"
              value={String(form.internal_key ?? "")}
              onChange={(e) => set({ internal_key: e.target.value })}
              disabled={Boolean(question)}
            />
            <p className="field-hint">
              {question
                ? "Fixed once created — conditions and reports point at it."
                : "Used by conditions and reports."}
            </p>
          </div>
        </div>

        <div>
          <label className="label" htmlFor="q-text">What the AI says</label>
          <textarea
            id="q-text"
            className="textarea"
            rows={2}
            value={String(form.question_text ?? "")}
            onChange={(e) => set({ question_text: e.target.value })}
            placeholder="Roughly what budget did you have in mind?"
          />
          <p className="field-hint">Write it the way a person would say it out loud.</p>
        </div>

        <VariationsEditor
          variations={(form.spoken_variations as string[]) ?? []}
          onChange={(spoken_variations) => set({ spoken_variations })}
        />

        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            <label className="label" htmlFor="q-type">Answer type</label>
            <select
              id="q-type"
              className="select"
              value={form.answer_type}
              onChange={(e) => set({ answer_type: e.target.value as AnswerTypeValue })}
            >
              {ANSWER_TYPES.map((t) => (
                <option key={t.value} value={t.value}>{t.label}</option>
              ))}
            </select>
            {ANSWER_TYPES.find((t) => t.value === form.answer_type)?.hint && (
              <p className="field-hint">
                {ANSWER_TYPES.find((t) => t.value === form.answer_type)?.hint}
              </p>
            )}
          </div>
          <div className="flex items-end gap-4 pb-1">
            <label className="flex cursor-pointer items-center gap-2 text-sm text-ink">
              <input
                type="checkbox"
                className="accent-accent"
                checked={Boolean(form.is_required)}
                onChange={(e) => set({ is_required: e.target.checked })}
              />
              Required
            </label>
            <label className="flex cursor-pointer items-center gap-2 text-sm text-ink">
              <input
                type="checkbox"
                className="accent-accent"
                checked={Boolean(form.is_active)}
                onChange={(e) => set({ is_active: e.target.checked })}
              />
              Active
            </label>
          </div>
        </div>

        {isChoice && (
          <OptionsEditor
            options={(form.answer_options as AnswerOption[]) ?? []}
            onChange={(answer_options) => set({ answer_options })}
          />
        )}

        {isRange && (
          <RangeEditor
            rules={(form.validation_rules as Record<string, unknown>) ?? {}}
            answerType={form.answer_type as AnswerTypeValue}
            onChange={(validation_rules) => set({ validation_rules })}
          />
        )}

        <div>
          <p className="label">Ask on</p>
          <div className="flex gap-4">
            {(["ask_on_inbound", "ask_on_outbound"] as const).map((field) => (
              <label key={field} className="flex cursor-pointer items-center gap-2 text-sm text-ink">
                <input
                  type="checkbox"
                  className="accent-accent"
                  checked={Boolean(form[field])}
                  onChange={(e) => set({ [field]: e.target.checked })}
                />
                {field === "ask_on_inbound" ? "Inbound calls" : "Outbound calls"}
              </label>
            ))}
          </div>
          {!form.ask_on_inbound && !form.ask_on_outbound && (
            <p className="field-error">
              With both switched off this question is never asked.
            </p>
          )}
        </div>

        <div>
          <label className="label" htmlFor="q-stale">Re-confirm after</label>
          <div className="flex items-center gap-2">
            <input
              id="q-stale"
              className="input w-28"
              inputMode="numeric"
              value={String(form.stale_after_days ?? 0)}
              onChange={(e) =>
                set({ stale_after_days: Math.max(0, Number(e.target.value) || 0) })
              }
            />
            <span className="text-sm text-muted">days</span>
          </div>
          <p className="field-hint">
            {Number(form.stale_after_days) > 0
              ? `An answer older than ${form.stale_after_days} days is asked again — a stale value looks current and isn't.`
              : "0 = the answer never expires. Use this for things that change (budget, timeline), not things that don't."}
          </p>
        </div>

        <ConditionEditor value={cond} onChange={setCond} />

        <div className="rounded-lg border border-line bg-raised/40 p-3">
          <p className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-faint">
            <Volume2 className="h-3 w-3" />
            Try it
          </p>
          <div className="mt-2 flex gap-2">
            <input
              className="input"
              value={sample}
              onChange={(e) => setSample(e.target.value)}
              placeholder="Type an answer a caller might give…"
              aria-label="Sample answer"
            />
            <button
              className="btn-outline btn-sm shrink-0"
              onClick={() => preview.mutate()}
              disabled={preview.isPending || !String(form.question_text ?? "").trim()}
            >
              <Sparkles className="h-3.5 w-3.5" />
              Check
            </button>
          </div>

          {preview.data && (
            <div className="mt-3 space-y-2 text-sm">
              <div>
                <p className="text-xs text-faint">The AI will say:</p>
                <ul className="mt-1 space-y-0.5">
                  {preview.data.spoken.map((line, i) => (
                    <li key={i} className="text-ink">
                      {i === 0 ? "“" : "or “"}{line}”
                    </li>
                  ))}
                </ul>
              </div>
              {preview.data.sample && (
                <p
                  className={
                    preview.data.sample.ok
                      ? "rounded-lg bg-success/10 p-2 text-success"
                      : "rounded-lg bg-warning/10 p-2 text-warning"
                  }
                >
                  {preview.data.sample.outcome
                    ? preview.data.sample.message
                    : preview.data.sample.ok
                      ? `Accepted — stored as “${preview.data.sample.normalised}”${
                          preview.data.sample.needs_readback
                            ? ", and read back to the caller before it counts as confirmed."
                            : "."
                        }`
                      : `Rejected. The AI would say: “${preview.data.sample.message}”`}
                </p>
              )}
            </div>
          )}
        </div>
      </div>
    </Modal>
  );
}

function VariationsEditor({
  variations, onChange,
}: { variations: string[]; onChange: (v: string[]) => void }) {
  return (
    <div>
      <label className="label">Other ways to ask it</label>
      <p className="mb-1.5 text-xs text-faint">
        Used when the caller doesn't understand the first time — a genuinely different
        phrasing works better than repeating yourself.
      </p>
      <div className="space-y-1.5">
        {variations.map((v, i) => (
          <div key={i} className="flex gap-2">
            <input
              className="input"
              value={v}
              aria-label={`Variation ${i + 1}`}
              onChange={(e) => {
                const next = [...variations];
                next[i] = e.target.value;
                onChange(next);
              }}
            />
            <button
              className="btn-ghost btn-sm shrink-0"
              aria-label={`Remove variation ${i + 1}`}
              onClick={() => onChange(variations.filter((_, j) => j !== i))}
            >
              <Trash2 className="h-3.5 w-3.5" />
            </button>
          </div>
        ))}
      </div>
      <button className="btn-ghost btn-sm mt-1.5" onClick={() => onChange([...variations, ""])}>
        <Plus className="h-3.5 w-3.5" />
        Add a variation
      </button>
    </div>
  );
}

function OptionsEditor({
  options, onChange,
}: { options: AnswerOption[]; onChange: (o: AnswerOption[]) => void }) {
  return (
    <div>
      <label className="label">Options</label>
      <p className="mb-1.5 text-xs text-faint">
        The AI reads these out if the caller's answer doesn't match one.
      </p>
      <div className="space-y-1.5">
        {options.map((opt, i) => (
          <div key={i} className="flex gap-2">
            <input
              className="input"
              value={opt.label}
              aria-label={`Option ${i + 1}`}
              placeholder="What the caller might say"
              onChange={(e) => {
                const next = [...options];
                next[i] = { label: e.target.value, value: slugify(e.target.value) };
                onChange(next);
              }}
            />
            <button
              className="btn-ghost btn-sm shrink-0"
              aria-label={`Remove option ${i + 1}`}
              onClick={() => onChange(options.filter((_, j) => j !== i))}
            >
              <Trash2 className="h-3.5 w-3.5" />
            </button>
          </div>
        ))}
      </div>
      <button
        className="btn-ghost btn-sm mt-1.5"
        onClick={() => onChange([...options, { label: "", value: "" }])}
      >
        <Plus className="h-3.5 w-3.5" />
        Add an option
      </button>
      {options.length === 0 && (
        <p className="field-error">A choice question needs at least one option.</p>
      )}
    </div>
  );
}

function RangeEditor({
  rules, answerType, onChange,
}: {
  rules: Record<string, unknown>;
  answerType: AnswerTypeValue;
  onChange: (r: Record<string, unknown>) => void;
}) {
  const isRating = answerType === "rating";
  const num = (v: unknown) => (typeof v === "number" ? String(v) : "");
  const put = (key: string, raw: string) => {
    const next = { ...rules };
    if (raw.trim() === "") delete next[key];
    else next[key] = Number(raw);
    onChange(next);
  };

  return (
    <div className="grid gap-3 sm:grid-cols-2">
      <div>
        <label className="label" htmlFor="q-min">Minimum</label>
        <input
          id="q-min"
          className="input"
          inputMode="numeric"
          value={num(rules.min)}
          onChange={(e) => put("min", e.target.value)}
          placeholder="none"
        />
      </div>
      <div>
        <label className="label" htmlFor="q-max">{isRating ? "Scale" : "Maximum"}</label>
        <input
          id="q-max"
          className="input"
          inputMode="numeric"
          value={num(isRating ? rules.scale : rules.max)}
          onChange={(e) => put(isRating ? "scale" : "max", e.target.value)}
          placeholder={isRating ? "5" : "none"}
        />
      </div>
    </div>
  );
}

function ConditionEditor({
  value, onChange,
}: {
  value: { match: "all" | "any"; rules: ConditionRule[] };
  onChange: (v: { match: "all" | "any"; rules: ConditionRule[] }) => void;
}) {
  const summary = useMemo(() => {
    if (value.rules.length === 0) return "Asked on every matching call.";
    const joiner = value.match === "any" ? " or " : " and ";
    return `Asked only when ${value.rules
      .map((r) => {
        const op = OPERATORS.find((o) => o.value === r.operator)?.label ?? r.operator;
        const subject = r.source === "answer" ? `the answer to “${r.key || "…"}”` : r.source;
        return VALUELESS.includes(r.operator)
          ? `${subject} ${op}`
          : `${subject} ${op} “${r.value ?? ""}”`;
      })
      .join(joiner)}.`;
  }, [value]);

  function update(i: number, patch: Partial<ConditionRule>) {
    const next = [...value.rules];
    next[i] = { ...next[i], ...patch };
    onChange({ ...value, rules: next });
  }

  return (
    <div>
      <label className="label">When to ask it</label>
      {value.rules.length > 1 && (
        <div className="mb-2 flex items-center gap-2 text-xs text-muted">
          Match
          <select
            className="select w-auto text-xs"
            value={value.match}
            aria-label="Match all or any condition"
            onChange={(e) => onChange({ ...value, match: e.target.value as "all" | "any" })}
          >
            <option value="all">all of these</option>
            <option value="any">any of these</option>
          </select>
        </div>
      )}

      <div className="space-y-1.5">
        {value.rules.map((rule, i) => (
          <div key={i} className="flex flex-wrap items-center gap-1.5 rounded-lg border border-line bg-raised/40 p-2">
            <select
              className="select w-auto text-xs"
              value={rule.source}
              aria-label={`Condition ${i + 1} source`}
              onChange={(e) => update(i, { source: e.target.value as ConditionSource })}
            >
              {SOURCES.map((s) => (
                <option key={s.value} value={s.value}>{s.label}</option>
              ))}
            </select>

            {(rule.source === "answer" || rule.source === "lead") && (
              <input
                className="input w-auto flex-1 text-xs font-mono"
                value={rule.key ?? ""}
                aria-label={`Condition ${i + 1} key`}
                placeholder={rule.source === "answer" ? "question key" : "status"}
                onChange={(e) => update(i, { key: e.target.value })}
              />
            )}

            <select
              className="select w-auto text-xs"
              value={rule.operator}
              aria-label={`Condition ${i + 1} operator`}
              onChange={(e) => update(i, { operator: e.target.value as ConditionOperator })}
            >
              {OPERATORS.map((o) => (
                <option key={o.value} value={o.value}>{o.label}</option>
              ))}
            </select>

            {!VALUELESS.includes(rule.operator) && (
              <input
                className="input w-auto flex-1 text-xs"
                value={String(rule.value ?? "")}
                aria-label={`Condition ${i + 1} value`}
                onChange={(e) => update(i, { value: e.target.value })}
              />
            )}

            <button
              className="btn-ghost btn-sm"
              aria-label={`Remove condition ${i + 1}`}
              onClick={() => onChange({ ...value, rules: value.rules.filter((_, j) => j !== i) })}
            >
              <Trash2 className="h-3.5 w-3.5" />
            </button>
          </div>
        ))}
      </div>

      <button
        className="btn-ghost btn-sm mt-1.5"
        onClick={() =>
          onChange({
            ...value,
            rules: [...value.rules, { source: "answer", key: "", operator: "equals", value: "" }],
          })
        }
      >
        <Plus className="h-3.5 w-3.5" />
        Add a condition
      </button>

      <p className="field-hint">{summary}</p>
    </div>
  );
}

function slugify(text: string): string {
  return text
    .toLowerCase()
    .trim()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .slice(0, 60);
}
