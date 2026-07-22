import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Layers, Loader2, Power, Trash2 } from "lucide-react";
import { useState } from "react";

import { api, type AgentPrompt } from "../api/client";
import EmptyState from "../components/EmptyState";
import ErrorState from "../components/ErrorState";
import { TableSkeleton } from "../components/Skeleton";
import { useToast } from "../components/Toast";

export default function Prompts() {
  const qc = useQueryClient();
  const toast = useToast();
  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["prompts"],
    queryFn: api.listPrompts,
  });

  const [name, setName] = useState("");
  const [content, setContent] = useState("");
  const [weight, setWeight] = useState(50);
  const invalidate = () => qc.invalidateQueries({ queryKey: ["prompts"] });

  const create = useMutation({
    mutationFn: () => api.createPrompt({ name, content, weight }),
    onSuccess: () => {
      setName("");
      setContent("");
      setWeight(50);
      toast.success("Prompt version created.");
      invalidate();
    },
    onError: () => toast.error("Couldn’t create the prompt (are you a tenant owner/admin?)."),
  });

  const toggle = useMutation({
    mutationFn: (p: AgentPrompt) => (p.is_active ? api.deactivatePrompt(p.id) : api.activatePrompt(p.id)),
    onSuccess: () => invalidate(),
    onError: () => toast.error("Couldn’t change the prompt state."),
  });

  const remove = useMutation({
    mutationFn: (id: number) => api.deletePrompt(id),
    onSuccess: () => {
      toast.success("Prompt deleted.");
      invalidate();
    },
    onError: () => toast.error("Couldn’t delete the prompt."),
  });

  const activeCount = data?.filter((p) => p.is_active).length ?? 0;

  return (
    <div className="space-y-5">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-semibold text-ink">
          <Layers className="h-6 w-6 text-accent" /> Agent prompts
        </h1>
        <p className="mt-1 text-sm text-muted">
          Version your agent’s system prompt and A/B test live. When several versions are active, each
          call picks one at random weighted by its A/B weight — no restart needed.
          {activeCount > 1 && (
            <span className="ml-1 text-accent">{activeCount} versions are live in the A/B pool.</span>
          )}
        </p>
      </div>

      {/* New version */}
      <div className="card p-5">
        <h2 className="section-title mb-3">New version</h2>
        <div className="grid gap-3">
          <div className="grid gap-3 sm:grid-cols-[1fr_auto]">
            <input
              className="input"
              placeholder="Version name (e.g. 'Warmer intro')"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
            <label className="flex items-center gap-2 text-sm text-muted">
              A/B weight
              <input
                className="input w-24"
                type="number"
                min={1}
                max={100}
                value={weight}
                onChange={(e) => setWeight(Number(e.target.value) || 1)}
              />
            </label>
          </div>
          <textarea
            className="input min-h-[140px] font-mono text-sm"
            placeholder="You are …"
            value={content}
            onChange={(e) => setContent(e.target.value)}
          />
          <div className="flex justify-end">
            <button
              className="btn-primary"
              disabled={!name.trim() || !content.trim() || create.isPending}
              onClick={() => create.mutate()}
            >
              {create.isPending ? <><Loader2 className="h-4 w-4 animate-spin" /> Creating…</> : "Create version"}
            </button>
          </div>
        </div>
      </div>

      <PromptResults />

      {/* Versions */}
      {isLoading ? (
        <TableSkeleton rows={4} />
      ) : isError ? (
        <ErrorState title="Couldn’t load prompts" onRetry={refetch} />
      ) : !data || data.length === 0 ? (
        <EmptyState
          title="No prompt versions yet"
          hint="Create one above. Until you do, the agent uses the tenant’s configured prompt."
          icon={<Layers className="h-5 w-5" />}
        />
      ) : (
        <div className="space-y-3">
          {data.map((p) => (
            <div key={p.id} className={`card p-5 ${p.is_active ? "ring-1 ring-inset ring-accent/30" : ""}`}>
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-2">
                  <span className="font-semibold text-ink">{p.name}</span>
                  <span className="text-xs text-faint">v{p.version}</span>
                  {p.is_active ? (
                    <span className="badge bg-success/15 text-success"><span className="dot bg-success" /> Active · weight {p.weight}</span>
                  ) : (
                    <span className="badge bg-raised text-faint">Inactive</span>
                  )}
                </div>
                <div className="flex gap-2">
                  <button className="btn-outline btn-sm" disabled={toggle.isPending} onClick={() => toggle.mutate(p)}>
                    <Power className="h-3.5 w-3.5" /> {p.is_active ? "Deactivate" : "Activate"}
                  </button>
                  <button
                    className="btn-danger btn-sm"
                    disabled={remove.isPending}
                    onClick={() => {
                      if (window.confirm(`Delete "${p.name}" v${p.version}?`)) remove.mutate(p.id);
                    }}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
              <pre className="mt-3 max-h-40 overflow-auto whitespace-pre-wrap rounded-lg bg-raised/40 p-3 text-xs text-muted">
                {p.content}
              </pre>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

// Phase 2 T1.3 — per-version A/B outcomes on real calls (backend + client already existed, just unrendered).
function PromptResults() {
  const { data, isLoading } = useQuery({ queryKey: ["prompt-report"], queryFn: api.promptReport });
  const rows = data?.report ?? [];
  const withCalls = rows.filter((r) => (r.calls ?? 0) > 0);
  if (isLoading || withCalls.length === 0) return null; // hide until versions have real-call data

  return (
    <div className="card p-5">
      <h2 className="section-title mb-1">A/B results (live calls)</h2>
      <p className="mb-4 text-xs text-muted">How each version actually performed on real calls.</p>
      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              <th>Version</th><th>Calls</th><th>Booking</th><th>QA</th><th>Objection</th><th>Hallucination</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.prompt_id}>
                <td>
                  <span className="font-medium text-ink">{r.name}</span>{" "}
                  <span className="text-xs text-faint">v{r.version}</span>
                  {r.is_active && <span className="badge ml-2 bg-success/15 text-success">active</span>}
                </td>
                <td className="tabular-nums">{r.calls ?? 0}</td>
                <td className="tabular-nums">{r.calls ? `${Math.round((r.booking_rate ?? 0) * 100)}%` : "—"}</td>
                <td className="tabular-nums">{r.avg_ai_score != null ? r.avg_ai_score : "—"}</td>
                <td className="tabular-nums">{r.avg_objection_score != null ? r.avg_objection_score : "—"}</td>
                <td className="tabular-nums">{r.calls ? `${Math.round((r.hallucination_rate ?? 0) * 100)}%` : "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
