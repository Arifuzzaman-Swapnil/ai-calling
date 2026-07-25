import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, PhoneOff, Search, ShieldBan, Trash2 } from "lucide-react";
import { useState } from "react";

import {
  api,
  type SuppressionQuery,
  type SuppressionRow,
} from "../../api/client";
import Card from "../../components/Card";
import ConfirmDialog from "../../components/ConfirmDialog";
import EmptyState from "../../components/EmptyState";
import ErrorState from "../../components/ErrorState";
import { Labeled } from "../../components/Field";
import Pager from "../../components/Pager";
import { TableSkeleton } from "../../components/Skeleton";
import { useToast } from "../../components/Toast";
import { apiError } from "../../lib/errors";

const PAGE = 50;

const SOURCE_LABEL: Record<string, string> = {
  operator: "Operator",
  lead_purge: "Lead purge",
  complaint: "Complaint",
  import: "Import",
  api: "API",
};

function ScopeBadge({ scope }: { scope: string }) {
  // Global is the higher-blast state — one row silences a number for every tenant on the
  // platform — so it carries the danger tint and tenant rows stay neutral.
  return scope === "global" ? (
    <span className="badge bg-danger/15 text-danger">Platform-wide</span>
  ) : (
    <span className="badge bg-raised text-muted">Tenant</span>
  );
}

function fmt(ts: string) {
  return new Date(ts).toLocaleString();
}

export default function Suppressions() {
  const toast = useToast();
  const qc = useQueryClient();

  const [scope, setScope] = useState<"" | "global" | "tenant">("");
  const [source, setSource] = useState("");
  const [q, setQ] = useState("");
  const [offset, setOffset] = useState(0);
  const [toRemove, setToRemove] = useState<SuppressionRow | null>(null);

  const resetTo = (fn: () => void) => {
    fn();
    setOffset(0);
  };

  const params: SuppressionQuery = {
    ...(scope ? { scope } : {}),
    ...(source ? { source } : {}),
    ...(q.trim() ? { q: q.trim() } : {}),
    limit: PAGE,
    offset,
  };

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["suppressions", params],
    queryFn: () => api.adminSuppressions(params),
    placeholderData: keepPreviousData,
  });

  const invalidate = () => qc.invalidateQueries({ queryKey: ["suppressions"] });

  const remove = useMutation({
    mutationFn: (row: SuppressionRow) =>
      api.adminSuppressionDelete(row.id, row.phone_hash_prefix, removeReason),
    onSuccess: () => {
      toast.success("Suppression removed — this number can be contacted again.");
      setToRemove(null);
      invalidate();
    },
    onError: (e) => toast.error(apiError(e, "Couldn’t remove the suppression")),
  });
  const [removeReason, setRemoveReason] = useState("");

  return (
    <div className="space-y-5">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-semibold text-ink">
          <PhoneOff className="h-6 w-6 text-accent" /> Number suppression
        </h1>
        <p className="mt-1 text-sm text-muted">
          Numbers that must never be contacted again, on any channel. Only a hash is stored — the
          number itself is never kept.
        </p>
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <CheckPanel />
        <AddPanel onAdded={invalidate} />
      </div>

      {data && (
        <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
          <Stat label="Total" value={data.counts.total} />
          <Stat label="Platform-wide" value={data.counts.global} tone="danger" />
          <Stat label="Tenant-scoped" value={data.counts.tenant} />
          <Stat label="Added last 7 days" value={data.counts.last_7d} />
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <input
          className="input max-w-xs"
          placeholder="Search reasons…"
          value={q}
          onChange={(e) => resetTo(() => setQ(e.target.value))}
        />
        <select
          className="select w-auto"
          value={scope}
          onChange={(e) => resetTo(() => setScope(e.target.value as "" | "global" | "tenant"))}
        >
          <option value="">All scopes</option>
          <option value="global">Platform-wide</option>
          <option value="tenant">Tenant-scoped</option>
        </select>
        <select
          className="select w-auto"
          value={source}
          onChange={(e) => resetTo(() => setSource(e.target.value))}
        >
          <option value="">All sources</option>
          {Object.entries(SOURCE_LABEL).map(([v, l]) => (
            <option key={v} value={v}>
              {l}
            </option>
          ))}
        </select>
      </div>

      {isLoading ? (
        <TableSkeleton rows={8} />
      ) : isError ? (
        <ErrorState title="Couldn’t load the suppression list" onRetry={refetch} />
      ) : !data || data.count === 0 ? (
        <EmptyState
          title="No suppressed numbers"
          hint="Numbers added here are blocked for calls, SMS and email across every tenant."
          icon={<ShieldBan className="h-5 w-5" />}
        />
      ) : (
        <div className="space-y-1">
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th className="w-36">Number hash</th>
                  <th className="w-32">Scope</th>
                  <th className="w-32">Tenant</th>
                  <th>Reason</th>
                  <th className="w-28">Source</th>
                  <th className="w-44">Added by</th>
                  <th className="w-44">Added</th>
                  <th className="w-16" />
                </tr>
              </thead>
              <tbody>
                {data.results.map((r) => (
                  <tr key={r.id}>
                    <td>
                      <span className="font-mono text-xs text-muted">{r.phone_hash_prefix}…</span>
                    </td>
                    <td>
                      <ScopeBadge scope={r.scope} />
                    </td>
                    <td className="text-xs text-muted">{r.tenant ?? "—"}</td>
                    <td className="text-sm text-ink">{r.reason || "—"}</td>
                    <td className="text-xs text-muted">{SOURCE_LABEL[r.source] ?? r.source ?? "—"}</td>
                    <td className="text-xs text-muted">{r.created_by ?? "—"}</td>
                    <td className="whitespace-nowrap text-xs text-faint tabular-nums">
                      {fmt(r.created_at)}
                    </td>
                    <td>
                      <button
                        className="btn-ghost btn-sm"
                        onClick={() => {
                          setRemoveReason("");
                          setToRemove(r);
                        }}
                        aria-label={`Remove suppression ${r.phone_hash_prefix}`}
                        title="Remove suppression"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pager count={data.count} limit={data.limit} offset={offset} setOffset={setOffset} />
        </div>
      )}

      <ConfirmDialog
        open={!!toRemove}
        onClose={() => setToRemove(null)}
        onConfirm={(reason) => {
          setRemoveReason(reason);
          if (toRemove) remove.mutate(toRemove);
        }}
        title="Remove this suppression?"
        tone="danger"
        confirmLabel="Remove suppression"
        confirmText={toRemove?.phone_hash_prefix}
        requireReason
        reasonLabel="Why is it safe to contact this number again?"
        pending={remove.isPending}
        message={
          <>
            This number will become contactable again by{" "}
            {toRemove?.scope === "global" ? "every tenant on the platform" : "this tenant"}. It was
            suppressed
            {toRemove?.created_by ? ` by ${toRemove.created_by}` : ""}
            {toRemove?.reason ? ` — “${toRemove.reason}”` : ""}.
          </>
        }
      />
    </div>
  );
}

function Stat({ label, value, tone }: { label: string; value: number; tone?: "danger" }) {
  return (
    <div className="card p-4">
      <p className="text-xs text-muted">{label}</p>
      <p className={`mt-1 text-2xl font-bold tabular-nums ${tone === "danger" ? "text-danger" : "text-ink"}`}>
        {value}
      </p>
    </div>
  );
}

/** Check whether a number is already blocked, without ever putting it in a URL. */
function CheckPanel() {
  const toast = useToast();
  const [phone, setPhone] = useState("");
  const check = useMutation({
    mutationFn: (p: string) => api.adminSuppressionCheck(p),
    onError: (e) => toast.error(apiError(e, "Couldn’t check that number")),
  });

  return (
    <Card title="Check a number" icon={<Search className="h-4 w-4" />}>
      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (phone.trim()) check.mutate(phone.trim());
        }}
      >
        <div className="min-w-0 flex-1">
          <Labeled label="Phone number" htmlFor="check-phone" hint="Sent in the request body, never in the URL.">
            <input
              id="check-phone"
              className="input"
              placeholder="+15550101234"
              value={phone}
              onChange={(e) => setPhone(e.target.value)}
              autoComplete="off"
            />
          </Labeled>
        </div>
        <button className="btn-outline" disabled={!phone.trim() || check.isPending}>
          {check.isPending ? "Checking…" : "Check"}
        </button>
      </form>

      {check.data && (
        <div className="mt-4">
          {check.data.suppressed ? (
            <div className="flex items-start gap-2 rounded-lg border border-danger/30 bg-danger/5 px-3 py-2 text-sm text-danger">
              <ShieldBan className="mt-0.5 h-4 w-4 shrink-0" />
              <div>
                <p className="font-medium">Suppressed — this number is blocked.</p>
                <p className="mt-0.5 text-xs text-muted">
                  {check.data.matches.length} matching{" "}
                  {check.data.matches.length === 1 ? "row" : "rows"}:{" "}
                  {check.data.matches.map((m) => (m.scope === "global" ? "platform-wide" : `tenant ${m.tenant}`)).join(", ")}
                </p>
              </div>
            </div>
          ) : (
            <div className="flex items-start gap-2 rounded-lg border border-line bg-raised/40 px-3 py-2 text-sm text-muted">
              <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-success" />
              <p>Not suppressed anywhere — this number can be contacted.</p>
            </div>
          )}
        </div>
      )}
    </Card>
  );
}

/** Add a suppression. Global scope demands a typed confirmation because it hits every tenant. */
function AddPanel({ onAdded }: { onAdded: () => void }) {
  const toast = useToast();
  const [phone, setPhone] = useState("");
  const [reason, setReason] = useState("");
  const [tenantSlug, setTenantSlug] = useState("");
  const [confirming, setConfirming] = useState(false);

  const add = useMutation({
    mutationFn: () =>
      api.adminSuppressCreate({
        phone: phone.trim(),
        reason: reason.trim(),
        ...(tenantSlug.trim() ? { tenant_slug: tenantSlug.trim() } : { confirm: "GLOBAL" }),
      }),
    onSuccess: (res) => {
      toast.success(
        res.created
          ? `Suppressed (${res.scope === "global" ? "platform-wide" : "this tenant"}).`
          : "That number was already suppressed.",
      );
      setPhone("");
      setReason("");
      setConfirming(false);
      onAdded();
    },
    onError: (e) => {
      setConfirming(false);
      toast.error(apiError(e, "Couldn’t suppress that number"));
    },
  });

  // A reason is required: the row stores no number, so the reason is the only context a
  // future operator has when deciding whether removing it is safe.
  const ready = phone.trim().length > 0 && reason.trim().length >= 3;
  const isGlobal = !tenantSlug.trim();

  return (
    <Card title="Suppress a number" icon={<ShieldBan className="h-4 w-4" />}>
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          if (!ready) return;
          if (isGlobal) setConfirming(true);
          else add.mutate();
        }}
      >
        <Labeled label="Phone number" htmlFor="add-phone" required>
          <input
            id="add-phone"
            className="input"
            placeholder="+15550101234"
            value={phone}
            onChange={(e) => setPhone(e.target.value)}
            autoComplete="off"
          />
        </Labeled>
        <Labeled
          label="Reason"
          htmlFor="add-reason"
          required
          hint="Stored on the row. The number is not — this is the only context anyone will have later."
        >
          <input
            id="add-reason"
            className="input"
            placeholder="Carrier complaint, regulator request…"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
        </Labeled>
        <Labeled
          label="Tenant slug"
          htmlFor="add-tenant"
          hint={isGlobal ? "Leave blank to block this number for every tenant." : undefined}
        >
          <input
            id="add-tenant"
            className="input"
            placeholder="Blank = platform-wide"
            value={tenantSlug}
            onChange={(e) => setTenantSlug(e.target.value)}
            autoComplete="off"
          />
        </Labeled>
        <button className={isGlobal ? "btn-danger" : "btn-primary"} disabled={!ready || add.isPending}>
          {add.isPending ? "Suppressing…" : isGlobal ? "Suppress platform-wide" : "Suppress for tenant"}
        </button>
      </form>

      <ConfirmDialog
        open={confirming}
        onClose={() => setConfirming(false)}
        onConfirm={() => add.mutate()}
        title="Suppress platform-wide?"
        tone="danger"
        confirmLabel="Suppress everywhere"
        confirmText="GLOBAL"
        pending={add.isPending}
        message={
          <>
            This blocks the number for <strong className="text-ink">every tenant</strong> on the
            platform — calls, SMS and email. To limit it to one workspace, cancel and fill in a
            tenant slug.
          </>
        }
      />
    </Card>
  );
}
