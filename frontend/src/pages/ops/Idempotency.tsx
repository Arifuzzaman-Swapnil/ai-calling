import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { AlertTriangle, ShieldCheck } from "lucide-react";
import { Fragment, useState } from "react";

import { api, type LedgerQuery, type LedgerRow } from "../../api/client";
import EmptyState from "../../components/EmptyState";
import ErrorState from "../../components/ErrorState";
import { DetailRow } from "../../components/Field";
import JsonBlock from "../../components/JsonBlock";
import Pager from "../../components/Pager";
import { TableSkeleton } from "../../components/Skeleton";
import { LedgerStatePill } from "../../components/StatePill";

const PAGE = 50;

/** Human labels for the protected operation types. The backend keeps the canonical list
 *  (`protected_operations` on the ledger response); every entry it serves must have a label
 *  here or the raw slug leaks into the UI — Idempotency.test.tsx fails the build if one does. */
const OP_LABEL: Record<string, string> = {
  "call:start": "Outbound dial",
  "webhook:retell": "Provider webhook",
  "fn:book": "Booking",
  "recording:store": "Recording store",
  "calendar:create": "Calendar event",
  "usage:record": "Usage metering",
  "extract:call": "Call extraction",
};

/** UPPERCASE to match crm.models.IdempotencyStatus, which stores "SUCCEEDED" etc. */
const STATUS_LABEL: Record<string, string> = {
  PROCESSING: "Processing",
  SUCCEEDED: "Succeeded",
  FAILED_RETRYABLE: "Failed (retryable)",
  FAILED_FINAL: "Failed (final)",
  EXPIRED: "Expired",
};

function fmt(ts: string | null) {
  return ts ? new Date(ts).toLocaleString() : "—";
}

export default function Idempotency() {
  const [operation, setOperation] = useState("");
  const [statusF, setStatusF] = useState("");
  const [key, setKey] = useState("");
  const [offset, setOffset] = useState(0);
  const [open, setOpen] = useState<number | null>(null);

  const resetTo = (fn: () => void) => {
    fn();
    setOffset(0);
  };

  const params: LedgerQuery = {
    ...(operation ? { operation } : {}),
    ...(statusF ? { status: statusF } : {}),
    ...(key.trim() ? { key: key.trim() } : {}),
    limit: PAGE,
    offset,
  };

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["idempotency", params],
    queryFn: () => api.adminIdempotency(params),
    placeholderData: keepPreviousData,
  });

  const ops = data?.protected_operations ?? [];
  const counts = data?.facets.operations ?? {};
  const unexercised = ops.filter((o) => !counts[o]);

  return (
    <div className="space-y-5">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-semibold text-ink">
          <ShieldCheck className="h-6 w-6 text-accent" /> Idempotency ledger
        </h1>
        <p className="mt-1 text-sm text-muted">
          Every duplicate-sensitive operation claims a key here before it runs, so a retry replays
          the original result instead of doing the work twice.
        </p>
      </div>

      {/* Coverage strip — the P3-01 acceptance criterion, on screen. */}
      {data && (
        <div className="card p-5">
          <div className="mb-3 flex items-center justify-between gap-3">
            <h2 className="section-title">Protected operations</h2>
            {unexercised.length > 0 && (
              <span className="badge bg-warning/15 text-warning">
                <AlertTriangle className="h-3 w-3" />
                {unexercised.length} never exercised
              </span>
            )}
          </div>
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-3">
            {ops.map((op) => {
              const n = counts[op] ?? 0;
              return (
                <button
                  key={op}
                  onClick={() => resetTo(() => setOperation(operation === op ? "" : op))}
                  className={`flex items-center justify-between gap-2 rounded-lg border px-3 py-2 text-left transition ${
                    operation === op
                      ? "border-accent/30 bg-accent/10"
                      : "border-line bg-raised/40 hover:bg-raised"
                  }`}
                >
                  <div className="min-w-0">
                    <p className="truncate text-sm text-ink">{OP_LABEL[op] ?? op}</p>
                    <p className="truncate font-mono text-[11px] text-faint">{op}</p>
                  </div>
                  <span
                    className={`shrink-0 text-lg font-bold tabular-nums ${
                      n ? "text-ink" : "text-faint"
                    }`}
                  >
                    {n}
                  </span>
                </button>
              );
            })}
          </div>
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <input
          className="input max-w-xs"
          placeholder="Search keys…"
          value={key}
          onChange={(e) => resetTo(() => setKey(e.target.value))}
        />
        <select
          className="select w-auto"
          value={operation}
          onChange={(e) => resetTo(() => setOperation(e.target.value))}
        >
          <option value="">All operations</option>
          {ops.map((o) => (
            <option key={o} value={o}>
              {OP_LABEL[o] ?? o}
            </option>
          ))}
        </select>
        <select
          className="select w-auto"
          value={statusF}
          onChange={(e) => resetTo(() => setStatusF(e.target.value))}
        >
          <option value="">All statuses</option>
          {Object.entries(STATUS_LABEL).map(([v, l]) => (
            <option key={v} value={v}>
              {l}
            </option>
          ))}
        </select>
      </div>

      {isLoading ? (
        <TableSkeleton rows={8} />
      ) : isError ? (
        <ErrorState title="Couldn’t load the idempotency ledger" onRetry={refetch} />
      ) : !data || data.count === 0 ? (
        <EmptyState
          title="No ledger entries"
          hint="Entries appear as calls, bookings, recordings, calendar writes and usage events run."
          icon={<ShieldCheck className="h-5 w-5" />}
        />
      ) : (
        <div className="space-y-1">
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th className="w-40">Operation</th>
                  <th>Key</th>
                  <th className="w-32">Status</th>
                  <th className="w-40">Result</th>
                  <th className="w-32">Error</th>
                  <th className="w-32">Tenant</th>
                  <th className="w-44">Created</th>
                </tr>
              </thead>
              <tbody>
                {data.results.map((r) => (
                  <Fragment key={r.id}>
                    <tr className="cursor-pointer" onClick={() => setOpen(open === r.id ? null : r.id)}>
                      <td className="text-sm text-ink">{OP_LABEL[r.operation] ?? r.operation}</td>
                      <td>
                        <span className="font-mono text-xs text-muted">{r.idempotency_key}</span>
                      </td>
                      <td>
                        <LedgerStatePill status={r.status} />
                      </td>
                      <td className="text-xs text-muted">
                        {r.result_type ? `${r.result_type}#${r.result_id}` : "—"}
                      </td>
                      <td className="text-xs text-danger">{r.error_code || "—"}</td>
                      <td className="text-xs text-muted">{r.tenant ?? "—"}</td>
                      <td className="whitespace-nowrap text-xs text-faint tabular-nums">
                        {fmt(r.created_at)}
                      </td>
                    </tr>
                    {open === r.id && (
                      <tr>
                        <td colSpan={7} className="bg-raised/30">
                          <LedgerDetail id={r.id} row={r} />
                        </td>
                      </tr>
                    )}
                  </Fragment>
                ))}
              </tbody>
            </table>
          </div>
          <Pager count={data.count} limit={data.limit} offset={offset} setOffset={setOffset} />
        </div>
      )}
    </div>
  );
}

/** Lazily fetched so the stored result payload only leaves the server when asked for. */
function LedgerDetail({ id, row }: { id: number; row: LedgerRow }) {
  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["idempotency", id],
    queryFn: () => api.adminIdempotencyDetail(id),
  });

  return (
    <div className="grid gap-4 p-3 lg:grid-cols-2">
      <div className="divide-y divide-line">
        <DetailRow label="Operation" value={row.operation} mono />
        <DetailRow label="Key" value={row.idempotency_key} mono />
        <DetailRow label="Response code" value={row.response_code ?? undefined} />
        <DetailRow label="Lease held until" value={fmt(row.locked_until)} />
        <DetailRow label="Prunes at" value={fmt(row.expires_at)} />
        <DetailRow label="Last updated" value={fmt(row.updated_at)} />
      </div>
      <div>
        {isLoading ? (
          <p className="text-xs text-muted">Loading stored result…</p>
        ) : isError ? (
          <ErrorState title="Couldn’t load the stored result" onRetry={refetch} />
        ) : (
          <JsonBlock label="Stored result (replayed to duplicates)" value={data?.response_payload ?? {}} />
        )}
      </div>
    </div>
  );
}
