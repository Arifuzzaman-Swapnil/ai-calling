import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, Search, Trash2, Users } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";

import { api, type LeadFilters } from "../api/client";
import EmptyState from "../components/EmptyState";
import ErrorState from "../components/ErrorState";
import ScoreBadge from "../components/ScoreBadge";
import { TableSkeleton } from "../components/Skeleton";
import StatusBadge from "../components/StatusBadge";
import { useToast } from "../components/Toast";
import { initials, timeAgo } from "../lib/format";

const STATUS_OPTIONS = [
  ["", "All statuses"],
  ["new", "New"],
  ["contacted", "Contacted"],
  ["booked", "Booked"],
  ["callback", "Callback"],
  ["nurture", "Nurture"],
  ["dnc", "DNC"],
];

const SERVICE_OPTIONS = [
  ["", "All interests"],
  ["buying", "Buying"],
  ["selling", "Selling"],
  ["rental", "Rental"],
  ["investor", "Investor"],
  ["mortgage", "Mortgage"],
  ["foreclosure", "Foreclosure"],
  ["general", "General"],
];

const SCORE_OPTIONS = [
  ["", "All scores"],
  ["hot", "Hot"],
  ["warm", "Warm"],
  ["nurture", "Nurture"],
];

export default function Leads() {
  const [filters, setFilters] = useState<LeadFilters>({ page: 1 });
  const qc = useQueryClient();
  const toast = useToast();

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["leads", filters],
    queryFn: () => api.getLeads(filters),
    placeholderData: keepPreviousData,
  });

  const deleteMut = useMutation({
    mutationFn: (id: number) => api.deleteLead(id),
    onSuccess: () => {
      toast.success("Lead archived.");
      qc.invalidateQueries({ queryKey: ["leads"] });
      qc.invalidateQueries({ queryKey: ["metrics"] });
    },
    onError: () => toast.error("Could not archive lead."),
  });

  const set = (patch: Partial<LeadFilters>) =>
    setFilters((f) => ({ ...f, ...patch, page: 1 }));

  const pageSize = 25;
  const totalPages = data ? Math.max(1, Math.ceil(data.count / pageSize)) : 1;

  return (
    <div className="space-y-4">
      {/* Filters */}
      <div className="card flex flex-wrap items-center gap-3 p-4">
        <div className="relative max-w-xs flex-1">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-faint" />
          <input
            className="input pl-9"
            placeholder="Search name, phone, email…"
            value={filters.search ?? ""}
            onChange={(e) => set({ search: e.target.value })}
          />
        </div>
        <Select value={filters.status} onChange={(v) => set({ status: v })} options={STATUS_OPTIONS} />
        <Select
          value={filters.service_interest}
          onChange={(v) => set({ service_interest: v })}
          options={SERVICE_OPTIONS}
        />
        <Select
          value={filters.urgency_score}
          onChange={(v) => set({ urgency_score: v })}
          options={SCORE_OPTIONS}
        />
        <span className="ml-auto text-sm text-muted">{data?.count ?? 0} leads</span>
      </div>

      {isLoading ? (
        <TableSkeleton rows={8} />
      ) : isError ? (
        <ErrorState title="Couldn’t load leads" onRetry={refetch} />
      ) : !data?.results.length ? (
        <EmptyState
          title="No leads match"
          hint="Try clearing filters, or submit a lead from the public form at /apply."
          icon={<Users className="h-5 w-5" />}
        />
      ) : (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>Lead</th>
                <th>Interest</th>
                <th>Score</th>
                <th>Status</th>
                <th>Created</th>
                <th className="w-px" />
              </tr>
            </thead>
            <tbody>
              {data.results.map((l) => (
                <tr key={l.id} className="hover:bg-raised">
                  <td>
                    <Link to={`/leads/${l.id}`} className="flex items-center gap-3">
                      <span className="flex h-9 w-9 items-center justify-center rounded-full bg-accent-soft text-xs font-semibold text-accent">
                        {initials(l.full_name || l.phone)}
                      </span>
                      <span className="min-w-0">
                        <span className="block font-medium text-ink">
                          {l.full_name || "(no name)"}
                          {l.is_dnc && <span className="badge ml-2 bg-danger/15 text-danger">DNC</span>}
                        </span>
                        <span className="block text-xs text-faint">{l.phone}</span>
                      </span>
                    </Link>
                  </td>
                  <td className="text-muted">{l.service_interest_display}</td>
                  <td>
                    <ScoreBadge score={l.urgency_score} />
                  </td>
                  <td>
                    <StatusBadge status={l.status} label={l.status_display} />
                  </td>
                  <td className="text-faint">{timeAgo(l.created_at)}</td>
                  <td>
                    <button
                      className="btn-ghost btn-sm text-faint hover:text-danger"
                      title="Archive lead"
                      aria-label={`Archive ${l.full_name || l.phone}`}
                      disabled={deleteMut.isPending}
                      onClick={() => {
                        if (
                          window.confirm(
                            `Archive ${l.full_name || l.phone}? They'll leave the active list and all automated workflows, but their history is kept and they can be restored.`,
                          )
                        ) {
                          deleteMut.mutate(l.id);
                        }
                      }}
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {/* Pagination */}
      {data && data.count > pageSize && (
        <div className="flex items-center justify-end gap-2">
          <button
            className="btn-outline btn-sm"
            disabled={!data.previous}
            onClick={() => setFilters((f) => ({ ...f, page: (f.page ?? 1) - 1 }))}
          >
            <ChevronLeft className="h-4 w-4" /> Prev
          </button>
          <span className="text-sm text-muted">
            Page {filters.page ?? 1} / {totalPages}
          </span>
          <button
            className="btn-outline btn-sm"
            disabled={!data.next}
            onClick={() => setFilters((f) => ({ ...f, page: (f.page ?? 1) + 1 }))}
          >
            Next <ChevronRight className="h-4 w-4" />
          </button>
        </div>
      )}
    </div>
  );
}

function Select({
  value,
  onChange,
  options,
}: {
  value?: string;
  onChange: (v: string) => void;
  options: string[][];
}) {
  return (
    <select
      className="select max-w-[11rem]"
      value={value ?? ""}
      onChange={(e) => onChange(e.target.value)}
    >
      {options.map(([v, label]) => (
        <option key={v} value={v}>
          {label}
        </option>
      ))}
    </select>
  );
}
