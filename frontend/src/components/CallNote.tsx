/**
 * The structured call note (roadmap P4-17).
 *
 * The whole point is the four sections. In a prose summary, "their budget is £700k" and "they
 * seem motivated by the school catchment" look identical — one is a number the caller spelled
 * out and agreed, the other is a model's read of their tone. A rep who acts on the second as
 * if it were the first walks into a meeting with a wrong premise.
 *
 * So each section gets its own visual weight and its own sentence explaining what it is.
 * Colour alone would not do it: `success` vs `info` is meaningless to anyone who hasn't been
 * told the convention, and invisible to a colourblind reader. The headings carry the meaning.
 */
import { useQuery } from "@tanstack/react-query";
import {
  BadgeCheck,
  CircleHelp,
  ClipboardCopy,
  FileText,
  Sparkles,
  TriangleAlert,
} from "lucide-react";
import { useState } from "react";

import { api, type NoteFact } from "../api/client";
import Card from "./Card";
import { TableSkeleton } from "./Skeleton";
import { useToast } from "./Toast";

function Quote({ text }: { text: string }) {
  if (!text) return null;
  return <p className="mt-0.5 text-xs italic text-muted">“{text}”</p>;
}

function FactList({ items, showConfidence }: { items: NoteFact[]; showConfidence?: boolean }) {
  return (
    <ul className="space-y-2">
      {items.map((item, i) => (
        <li key={i}>
          <p className="text-sm text-ink">
            <span className="text-muted">{item.label}:</span> {item.value}
            {showConfidence && typeof item.confidence === "number" && (
              <span className="ml-1.5 text-[11px] tabular-nums text-faint">
                {Math.round(item.confidence * 100)}%
              </span>
            )}
          </p>
          <Quote text={item.evidence} />
        </li>
      ))}
    </ul>
  );
}

function Section({
  title,
  explain,
  tone,
  icon,
  children,
}: {
  title: string;
  explain: string;
  tone: "confirmed" | "unconfirmed" | "interpretation" | "outstanding";
  icon: React.ReactNode;
  children: React.ReactNode;
}) {
  const border = {
    confirmed: "border-success/30 bg-success/5",
    unconfirmed: "border-warning/30 bg-warning/5",
    interpretation: "border-info/30 bg-info/5",
    outstanding: "border-line bg-raised/40",
  }[tone];
  const text = {
    confirmed: "text-success",
    unconfirmed: "text-warning",
    interpretation: "text-info",
    outstanding: "text-muted",
  }[tone];

  return (
    <div className={`rounded-lg border p-3 ${border}`}>
      <p className={`flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide ${text}`}>
        {icon}
        {title}
      </p>
      <p className="mb-2 mt-0.5 text-[11px] text-faint">{explain}</p>
      {children}
    </div>
  );
}

export default function CallNote({ callId }: { callId: number }) {
  const toast = useToast();
  const [showJson, setShowJson] = useState(false);

  const { data, isLoading } = useQuery({
    queryKey: ["call-note", callId],
    queryFn: () => api.getCallNote(callId),
  });

  if (isLoading) return <TableSkeleton rows={3} />;
  const note = data?.note;
  if (!note) return null;

  const s = note.structured;
  const commitments = s.commitments ?? { lead: [], business: [] };

  return (
    <Card
      title="Call note"
      icon={<FileText className="h-4 w-4" />}
      subtitle={note.short_summary}
      actions={
        <div className="flex gap-1.5">
          <button
            className="btn-outline btn-sm"
            onClick={() =>
              navigator.clipboard
                .writeText(note.crm_note)
                .then(() => toast.success("Note copied."))
                .catch(() => toast.error("Couldn't copy to the clipboard."))
            }
          >
            <ClipboardCopy className="h-3.5 w-3.5" />
            Copy note
          </button>
          <button className="btn-ghost btn-sm" onClick={() => setShowJson((v) => !v)}>
            {showJson ? "Hide JSON" : "JSON"}
          </button>
        </div>
      }
    >
      <div className="space-y-3">
        {s.purpose && <p className="text-sm text-muted">{s.purpose}</p>}

        {s.confirmed?.length > 0 && (
          <Section
            title={`Confirmed (${s.confirmed.length})`}
            explain="The caller said this and agreed it back. Safe to rely on."
            tone="confirmed"
            icon={<BadgeCheck className="h-3 w-3" />}
          >
            <FactList items={s.confirmed} />
          </Section>
        )}

        {s.unconfirmed?.length > 0 && (
          <Section
            title={`Not confirmed (${s.unconfirmed.length})`}
            explain="Mentioned on the call but never read back. Verify before acting on it."
            tone="unconfirmed"
            icon={<TriangleAlert className="h-3 w-3" />}
          >
            <FactList items={s.unconfirmed} showConfidence />
          </Section>
        )}

        {s.interpretation?.length > 0 && (
          <Section
            title={`AI interpretation (${s.interpretation.length})`}
            explain="The AI's read of the caller — NOT something they said. Don't repeat it back to them."
            tone="interpretation"
            icon={<Sparkles className="h-3 w-3" />}
          >
            <ul className="space-y-2">
              {s.interpretation.map((item, i) => (
                <li key={i}>
                  <p className="text-sm text-ink">{item.claim}</p>
                  <Quote text={item.basis} />
                </li>
              ))}
            </ul>
          </Section>
        )}

        {s.outstanding?.length > 0 && (
          <Section
            title={`Still open (${s.outstanding.length})`}
            explain="Asked and never answered, or required and never completed."
            tone="outstanding"
            icon={<CircleHelp className="h-3 w-3" />}
          >
            <ul className="space-y-1">
              {s.outstanding.map((item, i) => (
                <li key={i} className="text-sm text-ink">
                  {item.question}
                  {item.reason && (
                    <span className="ml-1.5 text-[11px] text-faint">({item.reason})</span>
                  )}
                </li>
              ))}
            </ul>
          </Section>
        )}

        {(s.corrections?.length > 0 ||
          s.objections?.length > 0 ||
          commitments.business?.length > 0 ||
          commitments.lead?.length > 0) && (
          <div className="grid gap-3 sm:grid-cols-2">
            {s.corrections?.length > 0 && (
              <div className="rounded-lg border border-line bg-raised/40 p-3">
                <p className="text-xs font-semibold uppercase tracking-wide text-faint">
                  Corrected on this call
                </p>
                <ul className="mt-1.5 space-y-1 text-sm">
                  {s.corrections.map((c, i) => (
                    <li key={i}>
                      <span className="text-muted">{c.label}: </span>
                      <span className="text-faint line-through">{String(c.old ?? "—")}</span>
                      <span className="mx-1.5 text-faint">→</span>
                      <span className="text-ink">{String(c.new ?? "—")}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {s.objections?.length > 0 && (
              <div className="rounded-lg border border-line bg-raised/40 p-3">
                <p className="text-xs font-semibold uppercase tracking-wide text-faint">
                  Concerns raised
                </p>
                <ul className="mt-1.5 space-y-1.5">
                  {s.objections.map((o, i) => (
                    <li key={i}>
                      <p className="text-sm text-ink">{o.detail}</p>
                      <Quote text={o.evidence} />
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {commitments.business?.length > 0 && (
              <div className="rounded-lg border border-accent/25 bg-accent/5 p-3">
                <p className="text-xs font-semibold uppercase tracking-wide text-accent">
                  We promised
                </p>
                <ul className="mt-1.5 space-y-1 text-sm text-ink">
                  {commitments.business.map((c, i) => <li key={i}>{c.detail}</li>)}
                </ul>
              </div>
            )}

            {commitments.lead?.length > 0 && (
              <div className="rounded-lg border border-line bg-raised/40 p-3">
                <p className="text-xs font-semibold uppercase tracking-wide text-faint">
                  They said they would
                </p>
                <ul className="mt-1.5 space-y-1 text-sm text-ink">
                  {commitments.lead.map((c, i) => <li key={i}>{c.detail}</li>)}
                </ul>
              </div>
            )}
          </div>
        )}

        {s.next_action?.action && (
          <p className="rounded-lg border border-line bg-surface p-3 text-sm">
            <span className="text-muted">Next: </span>
            <span className="text-ink">{s.next_action.action}</span>
            {s.next_action.reason && (
              <span className="ml-1.5 text-xs text-faint">— {s.next_action.reason}</span>
            )}
          </p>
        )}

        {showJson && (
          <pre className="max-h-80 overflow-auto rounded-lg border border-line bg-base p-3 text-[11px] text-muted">
            {JSON.stringify(s, null, 2)}
          </pre>
        )}

        {data?.summary && (
          <details className="text-sm">
            <summary className="cursor-pointer text-xs text-faint">
              The AI's own summary of the call
            </summary>
            <p className="mt-1.5 whitespace-pre-wrap text-muted">{data.summary}</p>
          </details>
        )}
      </div>
    </Card>
  );
}
