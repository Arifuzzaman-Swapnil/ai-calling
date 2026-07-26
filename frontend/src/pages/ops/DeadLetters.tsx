import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, PackageX, RotateCw, Trash2 } from "lucide-react";
import { Fragment, useState } from "react";

import { api, type DeadLetterQuery, type DeadLetterRow } from "../../api/client";
import ConfirmDialog from "../../components/ConfirmDialog";
import EmptyState from "../../components/EmptyState";
import ErrorState from "../../components/ErrorState";
import { DetailRow } from "../../components/Field";
import JsonBlock from "../../components/JsonBlock";
import Pager from "../../components/Pager";
import { TableSkeleton } from "../../components/Skeleton";
import { useToast } from "../../components/Toast";
import { apiError } from "../../lib/errors";

const PAGE = 50;
const TABS = [
  { key: "pending", label: "Pending" },
  { key: "replayed", label: "Replayed" },
  { key: "discarded", label: "Discarded" },
  { key: "", label: "All" },
] as const;

/**
 * Grouped by WHAT THE OPERATOR SHOULD DO, not by severity name — an incident console should
 * answer "can I just retry this?" at a glance.
 *   warning = transient, safe to replay
 *   danger  = needs a code or data fix; replaying will fail the same way
 *   muted   = policy/permission; a human decision, not a retry
 */
const CATEGORY_TONE: Record<string, string> = {
  TEMPORARY_EXTERNAL_FAILURE: "bg-warning/15 text-warning",
  RATE_LIMITED: "bg-warning/15 text-warning",
  UNKNOWN_EXTERNAL_OUTCOME: "bg-warning/15 text-warning",
  PERMANENT_EXTERNAL_FAILURE: "bg-danger/15 text-danger",
  DATA_INTEGRITY_FAILURE: "bg-danger/15 text-danger",
  INTERNAL_BUG: "bg-danger/15 text-danger",
  VALIDATION_ERROR: "bg-danger/15 text-danger",
  POLICY_DENIAL: "bg-raised text-muted",
  AUTHORIZATION_FAILURE: "bg-raised text-muted",
  AUTHENTICATION_FAILURE: "bg-raised text-muted",
  SECURITY_FAILURE: "bg-raised text-muted",
  TENANT_ISOLATION_FAILURE: "bg-raised text-muted",
  CONFLICT: "bg-raised text-muted",
};

const STATUS_TONE: Record<string, string> = {
  pending: "bg-warning/15 text-warning",
  replayed: "bg-success/15 text-success",
  discarded: "bg-raised text-faint",
};

function fmt(ts: string | null) {
  return ts ? new Date(ts).toLocaleString() : "—";
}

export default function DeadLetters() {
  const toast = useToast();
  const qc = useQueryClient();

  const [statusTab, setStatusTab] = useState<string>("pending");
  const [taskName, setTaskName] = useState("");
  const [q, setQ] = useState("");
  // P3-05 names five filters. Three of them worked server-side and had no control here at
  // all (S12), which made them unreachable for an operator — the requirement is about what
  // the dashboard can do, so an endpoint nobody can call does not satisfy it.
  const [tenantId, setTenantId] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [errorCategory, setErrorCategory] = useState("");
  const [offset, setOffset] = useState(0);
  const [open, setOpen] = useState<number | null>(null);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [bulk, setBulk] = useState<null | "replay" | "discard">(null);
  const [reviewing, setReviewing] = useState<DeadLetterRow | null>(null);

  const resetTo = (fn: () => void) => {
    fn();
    setOffset(0);
    setSelected(new Set());
  };

  const params: DeadLetterQuery = {
    ...(statusTab ? { status: statusTab } : {}),
    ...(taskName ? { task_name: taskName } : {}),
    ...(q.trim() ? { q: q.trim() } : {}),
    ...(tenantId ? { tenant_id: tenantId } : {}),
    ...(from ? { from } : {}),
    ...(to ? { to } : {}),
    ...(errorCategory ? { error_category: errorCategory } : {}),
    limit: PAGE,
    offset,
  };

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["dead-letters", params],
    queryFn: () => api.deadLetters(params),
    placeholderData: keepPreviousData,
  });

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ["dead-letters"] });
    setSelected(new Set());
  };

  const replay = useMutation({
    mutationFn: (id: number) => api.deadLetterReplay(id),
    onSuccess: () => {
      toast.success("Replayed.");
      invalidate();
    },
    // A refused replay comes back as 409 with a reason — surface it verbatim.
    onError: (e) => toast.error(apiError(e, "Couldn’t replay this task")),
  });

  const discard = useMutation({
    mutationFn: (id: number) => api.deadLetterDiscard(id),
    onSuccess: () => {
      toast.success("Discarded.");
      invalidate();
    },
    onError: (e) => toast.error(apiError(e, "Couldn’t discard this record")),
  });

  const review = useMutation({
    mutationFn: ({ id, note }: { id: number; note: string }) => api.deadLetterReview(id, note),
    onSuccess: () => {
      toast.success("Review recorded.");
      setReviewing(null);
      invalidate();
    },
    onError: (e) => toast.error(apiError(e, "Couldn’t record the review")),
  });

  const runBulk = useMutation({
    mutationFn: ({ action, note }: { action: "replay" | "discard"; note: string }) =>
      api.deadLetterBulk(action, [...selected], `${action.toUpperCase()} ${selected.size}`, note),
    onSuccess: (res) => {
      // Partial failure is the contract — report it honestly rather than claiming success.
      if (res.applied === res.requested) toast.success(`${res.applied} record(s) actioned.`);
      else
        toast.info(
          `${res.applied} of ${res.requested} actioned — the rest were already handled or refused.`,
        );
      setBulk(null);
      invalidate();
    },
    onError: (e) => toast.error(apiError(e, "The bulk action failed")),
  });

  const rows = data?.results ?? [];
  const facets = data?.facets;

  const toggle = (id: number) =>
    setSelected((s) => {
      const next = new Set(s);
      next.has(id) ? next.delete(id) : next.add(id);
      return next;
    });

  return (
    <div className="space-y-5">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-semibold text-ink">
          <PackageX className="h-6 w-6 text-accent" /> Dead-letter queue
        </h1>
        <p className="mt-1 text-sm text-muted">
          Background tasks that exhausted their retries. Replay is duplicate-safe — downstream
          idempotency makes replaying an already-completed task a no-op, not a second send.
        </p>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        {TABS.map((t) => {
          const active = statusTab === t.key;
          const n = t.key ? facets?.statuses?.[t.key] : data?.count;
          return (
            <button
              key={t.key || "all"}
              onClick={() => resetTo(() => setStatusTab(t.key))}
              className={`inline-flex items-center gap-2 rounded-lg px-3 py-1.5 text-sm font-medium transition ${
                active
                  ? "bg-accent/10 text-ink ring-1 ring-inset ring-accent/30"
                  : "text-muted hover:bg-raised hover:text-ink"
              }`}
            >
              {t.label}
              {n !== undefined && <span className="chip tabular-nums">{n}</span>}
            </button>
          );
        })}
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <input
          className="input max-w-xs"
          placeholder="Search task, error or correlation ID…"
          value={q}
          onChange={(e) => resetTo(() => setQ(e.target.value))}
        />
        <select
          className="select w-auto max-w-[18rem]"
          value={taskName}
          onChange={(e) => resetTo(() => setTaskName(e.target.value))}
        >
          <option value="">All tasks</option>
          {(facets?.task_names ?? []).map((t) => (
            <option key={t.value} value={t.value}>
              {t.value} ({t.count})
            </option>
          ))}
        </select>

        {/* The `error_categories` facet was computed by the API and never read (S12). */}
        <select
          className="select w-auto max-w-[16rem]"
          aria-label="Error category"
          value={errorCategory}
          onChange={(e) => resetTo(() => setErrorCategory(e.target.value))}
        >
          <option value="">All error categories</option>
          {/* Shaped as Record<string, number>, unlike task_names which is an array. */}
          {Object.entries(facets?.error_categories ?? {}).map(([value, count]) => (
            <option key={value} value={value}>
              {value} ({count})
            </option>
          ))}
        </select>

        <input
          className="input w-auto"
          type="number"
          min={1}
          placeholder="Tenant ID"
          aria-label="Tenant ID"
          value={tenantId}
          onChange={(e) => resetTo(() => setTenantId(e.target.value))}
        />

        <label className="flex items-center gap-1 text-xs text-muted">
          From
          <input
            className="input w-auto"
            type="date"
            aria-label="From date"
            value={from}
            onChange={(e) => resetTo(() => setFrom(e.target.value))}
          />
        </label>
        <label className="flex items-center gap-1 text-xs text-muted">
          To
          <input
            className="input w-auto"
            type="date"
            aria-label="To date"
            value={to}
            onChange={(e) => resetTo(() => setTo(e.target.value))}
          />
        </label>

        {(tenantId || from || to || errorCategory || taskName || q) && (
          <button
            className="btn-ghost btn-sm"
            onClick={() =>
              resetTo(() => {
                setTenantId("");
                setFrom("");
                setTo("");
                setErrorCategory("");
                setTaskName("");
                setQ("");
              })
            }
          >
            Clear filters
          </button>
        )}

        {selected.size > 0 && (
          <div className="ml-auto flex items-center gap-2">
            <span className="text-xs text-muted tabular-nums">{selected.size} selected</span>
            <button className="btn-outline btn-sm" onClick={() => setBulk("replay")}>
              <RotateCw className="h-3.5 w-3.5" /> Replay
            </button>
            <button className="btn-danger btn-sm" onClick={() => setBulk("discard")}>
              <Trash2 className="h-3.5 w-3.5" /> Discard
            </button>
          </div>
        )}
      </div>

      {isLoading ? (
        <TableSkeleton rows={8} />
      ) : isError ? (
        <ErrorState title="Couldn’t load the dead-letter queue" onRetry={refetch} />
      ) : rows.length === 0 ? (
        <EmptyState
          title="Nothing here"
          hint="Tasks land here only after exhausting their retries. An empty queue is good news."
          icon={<PackageX className="h-5 w-5" />}
        />
      ) : (
        <div className="space-y-1">
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th className="w-10" />
                  <th>Task</th>
                  <th className="w-40">Failure</th>
                  <th className="w-28">Status</th>
                  <th className="w-32">Tenant</th>
                  <th className="w-44">Failed at</th>
                  <th className="w-32" />
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <Fragment key={r.id}>
                    <tr>
                      <td>
                        <input
                          type="checkbox"
                          className="accent-accent"
                          checked={selected.has(r.id)}
                          onChange={() => toggle(r.id)}
                          aria-label={`Select dead letter ${r.id}`}
                        />
                      </td>
                      <td
                        className="cursor-pointer"
                        onClick={() => setOpen(open === r.id ? null : r.id)}
                      >
                        <span className="font-mono text-xs text-ink">{r.task_name}</span>
                        {r.error_message && (
                          <div className="max-w-[26rem] truncate text-xs text-muted">
                            {r.error_message}
                          </div>
                        )}
                        {r.replay_count > 0 && (
                          <span className="text-[11px] text-warning">
                            replayed {r.replay_count}×
                          </span>
                        )}
                      </td>
                      <td>
                        {r.error_category ? (
                          <span
                            className={`badge ${CATEGORY_TONE[r.error_category] ?? "bg-raised text-muted"}`}
                            title={r.error_code}
                          >
                            {r.error_category.replace(/_/g, " ").toLowerCase()}
                          </span>
                        ) : (
                          <span className="text-xs text-faint">{r.error_code || "—"}</span>
                        )}
                      </td>
                      <td>
                        <span className={`badge ${STATUS_TONE[r.status] ?? "bg-raised text-muted"}`}>
                          {r.status}
                        </span>
                      </td>
                      <td className="text-xs text-muted">{r.tenant?.slug ?? "platform"}</td>
                      <td className="whitespace-nowrap text-xs text-faint tabular-nums">
                        {fmt(r.created_at)}
                      </td>
                      <td>
                        <div className="flex items-center gap-1">
                          <button
                            className="btn-ghost btn-sm"
                            onClick={() => replay.mutate(r.id)}
                            disabled={r.status === "discarded" || replay.isPending}
                            title="Replay this task"
                            aria-label={`Replay dead letter ${r.id}`}
                          >
                            <RotateCw className="h-3.5 w-3.5" />
                          </button>
                          <button
                            className="btn-ghost btn-sm"
                            onClick={() => setReviewing(r)}
                            title="Record a review note"
                            aria-label={`Review dead letter ${r.id}`}
                          >
                            <Check className="h-3.5 w-3.5" />
                          </button>
                          <button
                            className="btn-ghost btn-sm"
                            onClick={() => discard.mutate(r.id)}
                            disabled={r.status === "discarded" || discard.isPending}
                            title="Discard"
                            aria-label={`Discard dead letter ${r.id}`}
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </td>
                    </tr>
                    {open === r.id && (
                      <tr>
                        <td colSpan={7} className="bg-raised/30">
                          <DetailPanel id={r.id} row={r} />
                        </td>
                      </tr>
                    )}
                  </Fragment>
                ))}
              </tbody>
            </table>
          </div>
          <Pager count={data!.count} limit={data!.limit} offset={offset} setOffset={setOffset} />
        </div>
      )}

      <ConfirmDialog
        open={!!bulk}
        onClose={() => setBulk(null)}
        onConfirm={(note) => bulk && runBulk.mutate({ action: bulk, note })}
        title={bulk === "replay" ? "Replay selected tasks?" : "Discard selected records?"}
        tone={bulk === "discard" ? "danger" : "primary"}
        confirmLabel={bulk === "replay" ? "Replay" : "Discard"}
        confirmText={bulk ? `${bulk.toUpperCase()} ${selected.size}` : undefined}
        requireReason={bulk === "discard"}
        pending={runBulk.isPending}
        message={
          bulk === "replay" ? (
            <>
              Re-dispatches <strong className="text-ink">{selected.size}</strong> task(s). Records
              that are already replayed or discarded are skipped and reported, not re-run.
            </>
          ) : (
            <>
              Marks <strong className="text-ink">{selected.size}</strong> record(s) as discarded.
              The work is <strong className="text-ink">not</strong> performed and the rows stay
              for audit.
            </>
          )
        }
      />

      <ConfirmDialog
        open={!!reviewing}
        onClose={() => setReviewing(null)}
        onConfirm={(note) => reviewing && review.mutate({ id: reviewing.id, note })}
        title="Record a review"
        confirmLabel="Save review"
        requireReason
        reasonLabel="What did you find? (required)"
        pending={review.isPending}
        message={
          <>
            Notes who looked at{" "}
            <span className="font-mono text-ink">{reviewing?.task_name}</span> and what they
            concluded. The status is <strong className="text-ink">not</strong> changed — use
            Replay or Discard for that.
          </>
        }
      />
    </div>
  );
}

/** Fetched lazily so the redacted payload only leaves the server when someone asks. */
function DetailPanel({ id, row }: { id: number; row: DeadLetterRow }) {
  const toast = useToast();
  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["dead-letter", id],
    queryFn: () => api.deadLetterDetail(id),
  });

  return (
    <div className="space-y-3 p-3">
      <div className="grid gap-x-8 lg:grid-cols-2">
        <div className="divide-y divide-line">
          <DetailRow label="Exception" value={row.error_code} mono />
          <DetailRow label="Category" value={row.error_category || undefined} />
          <DetailRow label="Original task id" value={row.task_id || undefined} mono />
          <DetailRow label="Replay task id" value={row.replay_task_id || undefined} mono />
        </div>
        <div className="divide-y divide-line">
          <DetailRow label="Replayed" value={fmt(row.replayed_at)} />
          <DetailRow label="Replayed by" value={row.replayed_by ?? undefined} />
          <DetailRow label="Reviewed by" value={row.reviewed_by ?? undefined} />
          <DetailRow label="Review note" value={row.review_note || undefined} />
        </div>
      </div>

      {row.correlation_id && (
        <button
          className="btn-outline btn-sm"
          onClick={() => {
            navigator.clipboard
              .writeText(row.correlation_id)
              .then(() => toast.success("Correlation ID copied."))
              .catch(() => toast.error("Couldn’t copy to the clipboard"));
          }}
        >
          <Copy className="h-3.5 w-3.5" /> Copy correlation ID
        </button>
      )}

      {isLoading ? (
        <p className="text-xs text-muted">Loading payload…</p>
      ) : isError ? (
        <ErrorState title="Couldn’t load the payload" onRetry={refetch} />
      ) : (
        <div className="grid gap-4 lg:grid-cols-2">
          <JsonBlock label="args (redacted)" value={data?.args ?? "—"} />
          <JsonBlock label="kwargs (redacted)" value={data?.kwargs ?? "—"} />
        </div>
      )}
    </div>
  );
}
