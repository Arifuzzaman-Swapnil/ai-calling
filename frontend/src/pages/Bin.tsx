import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RotateCcw, Trash2 } from "lucide-react";
import { Link } from "react-router-dom";

import { api } from "../api/client";
import EmptyState from "../components/EmptyState";
import ErrorState from "../components/ErrorState";
import { TableSkeleton } from "../components/Skeleton";
import { useToast } from "../components/Toast";

export default function Bin() {
  const qc = useQueryClient();
  const toast = useToast();
  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["bin"],
    queryFn: () => api.getLeads({ archived: 1 }),
  });

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ["bin"] });
    qc.invalidateQueries({ queryKey: ["leads"] });
    qc.invalidateQueries({ queryKey: ["metrics"] });
  };

  const restore = useMutation({
    mutationFn: (id: number) => api.restoreLead(id),
    onSuccess: () => {
      toast.success("Lead restored to the active list.");
      invalidate();
    },
    onError: () => toast.error("Couldn’t restore the lead."),
  });

  const purge = useMutation({
    mutationFn: (id: number) => api.purgeLead(id),
    onSuccess: () => {
      toast.success("Lead permanently deleted.");
      invalidate();
    },
    onError: () => toast.error("Couldn’t delete the lead."),
  });

  return (
    <div className="space-y-5">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-semibold text-ink">
          <Trash2 className="h-6 w-6 text-accent" /> Bin
        </h1>
        <p className="mt-1 text-sm text-muted">
          Archived leads. Restore one to bring it back into active workflows, or delete it forever
          (this also removes its call history and cannot be undone).
        </p>
      </div>

      {isLoading ? (
        <TableSkeleton rows={6} />
      ) : isError ? (
        <ErrorState title="Couldn’t load the bin" onRetry={refetch} />
      ) : !data || data.count === 0 ? (
        <EmptyState title="Bin is empty" hint="Archived leads show up here." icon={<Trash2 className="h-5 w-5" />} />
      ) : (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>Name</th>
                <th className="w-40">Phone</th>
                <th className="w-32">Status</th>
                <th className="w-56 text-right">Actions</th>
              </tr>
            </thead>
            <tbody>
              {data.results.map((l) => (
                <tr key={l.id}>
                  <td>
                    <Link to={`/leads/${l.id}`} className="font-medium text-ink hover:text-accent">
                      {l.full_name || "—"}
                    </Link>
                    {l.is_dnc && <span className="badge ml-2 bg-danger/15 text-danger">DNC</span>}
                  </td>
                  <td className="text-sm text-muted tabular-nums">{l.phone}</td>
                  <td className="text-xs text-muted">{l.status_display || l.status}</td>
                  <td>
                    <div className="flex justify-end gap-2">
                      <button
                        className="btn-outline btn-sm"
                        disabled={restore.isPending}
                        onClick={() => restore.mutate(l.id)}
                      >
                        <RotateCcw className="h-3.5 w-3.5" /> Restore
                      </button>
                      <button
                        className="btn-danger btn-sm"
                        disabled={purge.isPending}
                        onClick={() => {
                          if (
                            window.confirm(
                              `Permanently delete ${l.full_name || l.phone}? This removes the lead and its call history and cannot be undone.`,
                            )
                          )
                            purge.mutate(l.id);
                        }}
                      >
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
