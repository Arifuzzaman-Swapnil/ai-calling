import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RotateCcw, Trash2 } from "lucide-react";
import { Navigate } from "react-router-dom";

import { api } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import EmptyState from "../components/EmptyState";
import ErrorState from "../components/ErrorState";
import { TableSkeleton } from "../components/Skeleton";
import { useToast } from "../components/Toast";
import type { BinnedLead } from "../types";

export default function LeadsBin() {
  const { user } = useAuth();
  // Admin-only (owner/admin) — mirrors the backend IsTenantAdmin guard. Guard lives in this thin
  // wrapper so the data hooks (below) are never called conditionally.
  if (!(user?.role === "owner" || user?.role === "admin")) return <Navigate to="/" replace />;
  return <BinTable />;
}

function BinTable() {
  const qc = useQueryClient();
  const toast = useToast();
  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["leads-bin"],
    queryFn: api.getBinnedLeads,
  });

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ["leads-bin"] });
    qc.invalidateQueries({ queryKey: ["leads"] });
    qc.invalidateQueries({ queryKey: ["metrics"] });
  };

  const restore = useMutation({
    mutationFn: (id: number) => api.restoreLead(id),
    onSuccess: () => { invalidate(); toast.success("Lead restored"); },
    onError: () => toast.error("Couldn’t restore lead"),
  });
  const purge = useMutation({
    mutationFn: (id: number) => api.permanentDeleteLead(id),
    onSuccess: () => { invalidate(); toast.success("Lead permanently deleted"); },
    onError: () => toast.error("Couldn’t delete lead"),
  });

  const rows: BinnedLead[] = Array.isArray(data) ? data : (data?.results ?? []);

  return (
    <div className="space-y-4">
      <div>
        <h1 className="flex items-center gap-2 text-xl font-semibold text-ink">
          <Trash2 className="h-5 w-5" /> Bin
        </h1>
        <p className="text-sm text-muted">
          Deleted leads are kept here. Restore one to bring it back, or permanently delete it —
          that also removes its call history and can’t be undone.
        </p>
      </div>

      {isLoading ? (
        <TableSkeleton />
      ) : isError ? (
        <ErrorState onRetry={refetch} />
      ) : rows.length === 0 ? (
        <EmptyState title="Bin is empty" hint="Deleted leads will appear here." icon={<Trash2 className="h-5 w-5" />} />
      ) : (
        <div className="overflow-x-auto rounded-lg border border-line">
          <table className="min-w-full text-sm">
            <thead className="bg-raised text-left text-xs text-faint">
              <tr>
                <th className="px-3 py-2 font-medium">Name</th>
                <th className="px-3 py-2 font-medium">Phone</th>
                <th className="px-3 py-2 font-medium">Status</th>
                <th className="px-3 py-2 font-medium">Deleted</th>
                <th className="px-3 py-2 font-medium">By</th>
                <th className="px-3 py-2 text-right font-medium">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {rows.map((l) => (
                <tr key={l.id}>
                  <td className="px-3 py-2 font-medium text-ink">{l.full_name || "(no name)"}</td>
                  <td className="px-3 py-2 text-muted">{l.phone}</td>
                  <td className="px-3 py-2"><span className="chip">{l.status_display || l.status}</span></td>
                  <td className="px-3 py-2 text-faint">{l.deleted_at ? new Date(l.deleted_at).toLocaleString() : "—"}</td>
                  <td className="px-3 py-2 text-faint">{l.deleted_by_email || "—"}</td>
                  <td className="px-3 py-2">
                    <div className="flex justify-end gap-2">
                      <button className="btn-outline btn-sm" disabled={restore.isPending}
                        onClick={() => restore.mutate(l.id)}>
                        <RotateCcw className="h-3.5 w-3.5" /> Restore
                      </button>
                      <button className="btn-ghost btn-sm text-danger hover:text-danger" disabled={purge.isPending}
                        onClick={() => {
                          if (window.confirm(`Permanently delete ${l.full_name || l.phone}? This also removes their call history and cannot be undone.`))
                            purge.mutate(l.id);
                        }}>
                        <Trash2 className="h-3.5 w-3.5" /> Delete forever
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
