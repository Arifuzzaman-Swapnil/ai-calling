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
