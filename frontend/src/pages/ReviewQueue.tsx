/**
 * Memory review queue (roadmap P4-05, P4-08).
 *
 * Everything the AI was NOT confident enough to write to a lead's record lands here. That
 * is the design: an extraction or a mid-call contradiction never becomes a confirmed fact on
 * its own, so this page is the only path from "the model thinks" to "we know".
 *
 * The reviewer needs both sides to decide anything, so every row shows the proposed value
 * AND what is currently on file, each with its own evidence quote. A row with only the
 * proposal would be unanswerable.
 */
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Check,
  ClipboardCheck,
  HelpCircle,
  Quote,
  ShieldQuestion,
  X,
} from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";

import { api, type ReviewItem, type ReviewKind, type ReviewStatus } from "../api/client";
import Card from "../components/Card";
import EmptyState from "../components/EmptyState";
import ErrorState from "../components/ErrorState";
import Modal from "../components/Modal";
import Pager from "../components/Pager";
import { TableSkeleton } from "../components/Skeleton";
import { useToast } from "../components/Toast";

const LIMIT = 25;

const KIND_META: Record<ReviewKind, { label: string; cls: string; hint: string }> = {
  conflict: {
    label: "Conflicts",
    cls: "bg-danger/15 text-danger",
    hint: "The caller said something that contradicts a value they had already confirmed.",
  },
  low_confidence: {
    label: "Low confidence",
    cls: "bg-warning/15 text-warning",
    hint: "The AI was not sure enough to record this, so it asked for a human.",
  },
  needs_readback: {
    label: "Never read back",
    cls: "bg-info/15 text-info",
    hint: "A critical value was captured but never confirmed aloud with the caller.",
  },
  unverified_identity: {
    label: "Identity change",
    cls: "bg-accent/15 text-accent",
    hint: "Name, email, phone or address changes are never applied automatically.",
  },
};

const STATUS_TABS: { value: ReviewStatus | "all"; label: string }[] = [
  { value: "open", label: "Open" },
  { value: "accepted", label: "Accepted" },
  { value: "rejected", label: "Rejected" },
  { value: "all", label: "All" },
];

function fmt(ts: string) {
  return new Date(ts).toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function KindBadge({ kind }: { kind: ReviewKind }) {
  const meta = KIND_META[kind] ?? {
    label: kind,
    cls: "bg-raised text-muted",
    hint: "",
  };
  return (
    <span className={`badge ${meta.cls}`} title={meta.hint}>
      {meta.label}
    </span>
  );
}

/** A verbatim quote from the call. Styled as a quote so it reads as evidence, not prose. */
function Evidence({ text }: { text: string }) {
  if (!text) return <span className="text-faint">— no quote recorded</span>;
  return (
    <span className="flex items-start gap-1.5 text-muted">
      <Quote className="mt-0.5 h-3 w-3 shrink-0 text-faint" />
      <span className="italic">“{text}”</span>
    </span>
  );
}

export default function ReviewQueue() {
  const qc = useQueryClient();
  const toast = useToast();
  const [status, setStatus] = useState<ReviewStatus | "all">("open");
  const [kind, setKind] = useState<ReviewKind | "">("");
  const [offset, setOffset] = useState(0);
  const [editing, setEditing] = useState<ReviewItem | null>(null);

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["review-queue", status, kind, offset],
    queryFn: () =>
      api.getReviewQueue({
        status,
        ...(kind ? { kind } : {}),
        limit: LIMIT,
        offset,
      }),
    placeholderData: keepPreviousData,
  });

  const resolve = useMutation({
    mutationFn: ({
      id,
      accept,
      value,
      note,
    }: {
      id: number;
      accept: boolean;
      value?: string;
      note?: string;
    }) => api.resolveReview(id, { accept, value, note }),
    onSuccess: (_res, vars) => {
      toast.success(
        vars.accept ? "Saved to the lead's record." : "Discarded — the record is unchanged.",
      );
      setEditing(null);
      qc.invalidateQueries({ queryKey: ["review-queue"] });
      // The lead profile shows these facts, so its cache is stale the moment one lands.
      qc.invalidateQueries({ queryKey: ["lead-facts"] });
    },
    onError: () => toast.error("That didn't go through. Try again."),
  });

  const rows = data?.results ?? [];

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-ink">Memory review</h1>
          <p className="mt-0.5 text-sm text-muted">
            Nothing here has been saved to a lead yet. Accepting is what writes it.
          </p>
        </div>
        {data !== undefined && data.open_count > 0 && (
          <span className="badge bg-warning/15 text-warning">
            <AlertTriangle className="h-3 w-3" />
            {data.open_count} awaiting review
          </span>
        )}
      </div>

      <Card
        title="Queue"
        icon={<ClipboardCheck className="h-4 w-4" />}
        count={data?.count}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <div className="flex gap-1">
              {STATUS_TABS.map((tab) => (
                <button
                  key={tab.value}
                  onClick={() => {
                    setStatus(tab.value);
                    setOffset(0);
                  }}
                  className={`btn-sm rounded-lg px-2.5 py-1 text-xs font-medium transition ${
                    status === tab.value
                      ? "bg-accent/10 text-ink ring-1 ring-inset ring-accent/30"
                      : "text-muted hover:bg-raised hover:text-ink"
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>
            <select
              className="select w-auto text-xs"
              value={kind}
              onChange={(e) => {
                setKind(e.target.value as ReviewKind | "");
                setOffset(0);
              }}
              aria-label="Filter by type"
            >
              <option value="">All types</option>
              {(Object.keys(KIND_META) as ReviewKind[]).map((k) => (
                <option key={k} value={k}>
                  {KIND_META[k].label}
                </option>
              ))}
            </select>
          </div>
        }
      >
        {isLoading && <TableSkeleton rows={4} />}
        {isError && <ErrorState onRetry={() => refetch()} />}

        {!isLoading && !isError && rows.length === 0 && (
          <EmptyState
            icon={<ShieldQuestion className="h-5 w-5" />}
            title={status === "open" ? "Nothing waiting" : "No items"}
            hint={
              status === "open"
                ? "When the AI is unsure about something a caller said, or a caller contradicts a confirmed detail, it lands here instead of on the lead's record."
                : "Try a different status filter."
            }
          />
        )}

        {rows.length > 0 && (
          <>
            <div className="space-y-3">
              {rows.map((item) => (
                <ReviewRow
                  key={item.id}
                  item={item}
                  pending={resolve.isPending}
                  onAccept={() => resolve.mutate({ id: item.id, accept: true })}
                  onReject={() => resolve.mutate({ id: item.id, accept: false })}
                  onEdit={() => setEditing(item)}
                />
              ))}
            </div>
            <Pager
              count={data?.count ?? 0}
              limit={LIMIT}
              offset={offset}
              setOffset={setOffset}
            />
          </>
        )}
      </Card>

      <EditAndAcceptModal
        item={editing}
        pending={resolve.isPending}
        onClose={() => setEditing(null)}
        onSave={(value, note) =>
          editing && resolve.mutate({ id: editing.id, accept: true, value, note })
        }
      />
    </div>
  );
}

function ReviewRow({
  item,
  pending,
  onAccept,
  onReject,
  onEdit,
}: {
  item: ReviewItem;
  pending: boolean;
  onAccept: () => void;
  onReject: () => void;
  onEdit: () => void;
}) {
  const open = item.status === "open";
  const factKey = String(item.proposed?.fact_key ?? "");
  const proposed = String(item.proposed?.value ?? "");

  return (
    <div className="rounded-xl border border-line bg-raised/40 p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <KindBadge kind={item.kind} />
            <Link to={`/leads/${item.lead.id}`} className="link text-sm font-medium">
              {item.lead.name}
            </Link>
            <span className="text-xs text-faint">{fmt(item.created_at)}</span>
            {item.source_call_id && (
              <span className="chip" title="The call this came from">
                call #{item.source_call_id}
              </span>
            )}
          </div>
          {factKey && <p className="font-mono text-xs text-faint">{factKey}</p>}
        </div>

        {open ? (
          <div className="flex shrink-0 gap-2">
            <button className="btn-outline btn-sm" onClick={onEdit} disabled={pending}>
              Edit &amp; accept
            </button>
            <button
              className="btn-outline btn-sm"
              onClick={onReject}
              disabled={pending}
              aria-label={`Reject ${factKey || "item"} for ${item.lead.name}`}
            >
              <X className="h-3.5 w-3.5" />
              Reject
            </button>
            <button
              className="btn-primary btn-sm"
              onClick={onAccept}
              disabled={pending}
              aria-label={`Accept ${factKey || "item"} for ${item.lead.name}`}
            >
              <Check className="h-3.5 w-3.5" />
              Accept
            </button>
          </div>
        ) : (
          <span className="badge bg-raised text-muted">
            {item.status}
            {item.resolved_by ? ` · ${item.resolved_by}` : ""}
          </span>
        )}
      </div>

      <div className="mt-3 grid gap-3 sm:grid-cols-2">
        <div className="rounded-lg border border-accent/25 bg-accent/5 p-3">
          <p className="text-xs font-semibold uppercase tracking-wide text-faint">
            Proposed
          </p>
          <p className="mt-1 break-words text-sm text-ink">{proposed || "—"}</p>
          <p className="mt-2 text-xs">
            <Evidence text={item.evidence_text} />
          </p>
          <p className="mt-2 text-xs text-faint tabular-nums">
            confidence {(item.confidence * 100).toFixed(0)}%
          </p>
        </div>

        <div className="rounded-lg border border-line bg-surface p-3">
          <p className="text-xs font-semibold uppercase tracking-wide text-faint">
            Currently on file
          </p>
          {item.conflicting ? (
            <>
              <p className="mt-1 break-words text-sm text-ink">{item.conflicting.value}</p>
              <p className="mt-2 text-xs">
                <Evidence text={item.conflicting.evidence_text} />
              </p>
              <p className="mt-2 text-xs text-faint">
                {item.conflicting.explicitly_confirmed
                  ? "confirmed by the caller"
                  : "not confirmed"}
              </p>
            </>
          ) : (
            <p className="mt-1 flex items-center gap-1.5 text-sm text-muted">
              <HelpCircle className="h-3.5 w-3.5 text-faint" />
              Nothing on file — this would be new.
            </p>
          )}
        </div>
      </div>

      {item.resolution_note && (
        <p className="mt-3 text-xs text-muted">Note: {item.resolution_note}</p>
      )}
    </div>
  );
}

function EditAndAcceptModal({
  item,
  pending,
  onClose,
  onSave,
}: {
  item: ReviewItem | null;
  pending: boolean;
  onClose: () => void;
  onSave: (value: string, note: string) => void;
}) {
  const [value, setValue] = useState("");
  const [note, setNote] = useState("");

  // Seed from the proposal each time a different item opens, so the reviewer edits the
  // model's suggestion rather than retyping it.
  const key = item?.id ?? 0;
  const [seeded, setSeeded] = useState(0);
  if (item && seeded !== key) {
    setSeeded(key);
    setValue(String(item.proposed?.value ?? ""));
    setNote("");
  }

  if (!item) return null;

  return (
    <Modal
      open
      onClose={onClose}
      title="Edit and accept"
      footer={
        <>
          <button className="btn-ghost" onClick={onClose} disabled={pending}>
            Cancel
          </button>
          <button
            className="btn-primary"
            disabled={pending || !value.trim()}
            onClick={() => onSave(value.trim(), note.trim())}
          >
            Save to the lead
          </button>
        </>
      }
    >
      <div className="space-y-4">
        <p className="text-sm text-muted">
          This is saved as a <strong className="text-ink">confirmed</strong> fact for{" "}
          <strong className="text-ink">{item.lead.name}</strong>, because you are vouching for
          it. Any value it supersedes is kept in their history.
        </p>

        <div>
          <label className="label" htmlFor="review-value">
            Value
          </label>
          <input
            id="review-value"
            className="input"
            value={value}
            onChange={(e) => setValue(e.target.value)}
          />
          <p className="field-hint">{String(item.proposed?.fact_key ?? "")}</p>
        </div>

        <div>
          <label className="label" htmlFor="review-note">
            Note (recorded in the audit log)
          </label>
          <input
            id="review-note"
            className="input"
            value={note}
            onChange={(e) => setNote(e.target.value)}
            placeholder="e.g. confirmed by email"
          />
        </div>

        <div className="rounded-lg border border-line bg-raised p-3 text-xs">
          <p className="font-semibold text-muted">What the caller said</p>
          <p className="mt-1">
            <Evidence text={item.evidence_text} />
          </p>
        </div>
      </div>
    </Modal>
  );
}
