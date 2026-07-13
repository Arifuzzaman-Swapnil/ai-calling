import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Layers, Plus, Power, Save, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";

import { api } from "../api/client";
import type { AgentPrompt } from "../types";

export default function Prompts() {
  const qc = useQueryClient();
  const { data: prompts = [], isLoading } = useQuery({ queryKey: ["prompts"], queryFn: api.listPrompts });
  const { data: report = [] } = useQuery({ queryKey: ["prompt-report"], queryFn: api.promptReport });
  const stats = new Map(report.map((r) => [r.prompt_id, r]));

  const [sel, setSel] = useState<number | "new" | null>(null);
  const [name, setName] = useState("");
  const [content, setContent] = useState("");

  // Default to the live version (or the newest) once prompts load.
  useEffect(() => {
    if (sel === null && prompts.length) {
      const pick = prompts.find((p) => p.is_active) ?? prompts[0];
      setSel(pick.id);
      setName(pick.name);
      setContent(pick.content);
    }
  }, [prompts, sel]);

  const invalidate = () => qc.invalidateQueries({ queryKey: ["prompts"] });
  const createM = useMutation({
    mutationFn: () => api.createPrompt({ name: name || "Untitled", content }),
    onSuccess: (p) => { invalidate(); setSel(p.id); },
  });
  const updateM = useMutation({
    mutationFn: () => api.updatePrompt(sel as number, { name, content }),
    onSuccess: invalidate,
  });
  const activateM = useMutation({ mutationFn: (id: number) => api.activatePrompt(id, { exclusive: true }), onSuccess: invalidate });
  const abM = useMutation({ mutationFn: (id: number) => api.activatePrompt(id, { exclusive: false }), onSuccess: invalidate });
  const deactivateM = useMutation({ mutationFn: (id: number) => api.deactivatePrompt(id), onSuccess: invalidate });
  const deleteM = useMutation({ mutationFn: (id: number) => api.deletePrompt(id), onSuccess: () => { invalidate(); setSel(null); } });

  const selectVersion = (p: AgentPrompt) => { setSel(p.id); setName(p.name); setContent(p.content); };
  const startNew = () => { setSel("new"); setName(""); setContent(""); };

  const isNew = sel === "new";
  const activeCount = prompts.filter((p) => p.is_active).length;
  const liveNames = prompts.filter((p) => p.is_active).map((p) => `${p.name} v${p.version}`);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="flex items-center gap-2 text-xl font-semibold text-ink">
            <Layers className="h-5 w-5 text-accent" /> Agent prompts
          </h1>
          <p className="mt-1 text-sm text-muted">
            Author and version the live agent prompt. Activating a version takes effect on the next
            call — no restart. Activate two or more to run a weighted A/B test.
          </p>
        </div>
        <button
          onClick={startNew}
          className="inline-flex items-center gap-1.5 rounded-lg bg-accent px-3 py-2 text-sm font-medium text-white transition hover:bg-accent-hover"
        >
          <Plus className="h-4 w-4" /> New version
        </button>
      </div>

      <div className="rounded-lg border border-line bg-raised px-4 py-2.5 text-sm">
        {activeCount === 0 ? (
          <span className="text-muted">No version is live — the agent is using the tenant base prompt / bundled default.</span>
        ) : activeCount === 1 ? (
          <span className="text-ink">Live: <span className="font-medium">{liveNames[0]}</span></span>
        ) : (
          <span className="text-ink">A/B test live across <span className="font-medium">{liveNames.join(", ")}</span> (weighted).</span>
        )}
      </div>

      <div className="grid gap-5 lg:grid-cols-[300px_1fr]">
        {/* Version list */}
        <ul className="space-y-2">
          {isLoading && <li className="text-sm text-faint">Loading…</li>}
          {!isLoading && prompts.length === 0 && (
            <li className="rounded-lg border border-dashed border-line p-4 text-sm text-faint">
              No versions yet. Create one to start managing the prompt.
            </li>
          )}
          {prompts.map((p) => (
            <li key={p.id}>
              <button
                onClick={() => selectVersion(p)}
                className={`w-full rounded-lg border p-3 text-left transition ${
                  sel === p.id ? "border-accent/40 bg-accent/5 ring-1 ring-inset ring-accent/30" : "border-line hover:bg-raised"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate text-sm font-medium text-ink">{p.name}</span>
                  {p.is_active && (
                    <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/10 px-2 py-0.5 text-[11px] font-medium text-emerald-600">
                      <Power className="h-3 w-3" /> Live{activeCount > 1 ? ` · ${p.weight}` : ""}
                    </span>
                  )}
                </div>
                <div className="mt-1 flex items-center gap-2 text-[11px] text-faint">
                  <span>v{p.version}</span>
                  <span>·</span>
                  <span>{p.char_count.toLocaleString()} chars</span>
                </div>
                {(() => {
                  const s = stats.get(p.id);
                  if (!s || s.calls === 0) return null;
                  return (
                    <div className="mt-1.5 flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[11px] text-muted">
                      <span>{s.calls} call{s.calls === 1 ? "" : "s"}</span>
                      <span className="font-medium text-ink">{Math.round(s.booking_rate * 100)}% booked</span>
                      {s.avg_ai_score != null && <span>QA {s.avg_ai_score}</span>}
                      {s.hallucination_rate > 0 && (
                        <span className="text-red-600">{Math.round(s.hallucination_rate * 100)}% halluc.</span>
                      )}
                    </div>
                  );
                })()}
              </button>
            </li>
          ))}
        </ul>

        {/* Editor */}
        <div className="space-y-3">
          {sel === null ? (
            <p className="text-sm text-faint">Select a version to edit, or create a new one.</p>
          ) : (
            <>
              <input
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Version name (e.g. 'concise-v3')"
                className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink outline-none focus:ring-1 focus:ring-accent"
              />
              <textarea
                value={content}
                onChange={(e) => setContent(e.target.value)}
                spellCheck={false}
                placeholder="The full system prompt for the agent…"
                className="h-[52vh] w-full resize-y rounded-lg border border-line bg-surface p-3 font-mono text-xs leading-relaxed text-ink outline-none focus:ring-1 focus:ring-accent"
              />
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-[11px] text-faint">{content.length.toLocaleString()} chars</span>
                <div className="flex-1" />
                {isNew ? (
                  <button
                    onClick={() => createM.mutate()}
                    disabled={createM.isPending || !content.trim()}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-accent px-3 py-2 text-sm font-medium text-white transition hover:bg-accent-hover disabled:opacity-50"
                  >
                    <Plus className="h-4 w-4" /> Create version
                  </button>
                ) : (
                  <>
                    <button
                      onClick={() => updateM.mutate()}
                      disabled={updateM.isPending}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-line px-3 py-2 text-sm font-medium text-ink transition hover:bg-raised disabled:opacity-50"
                    >
                      <Save className="h-4 w-4" /> Save
                    </button>
                    {typeof sel === "number" && !prompts.find((p) => p.id === sel)?.is_active && (
                      <button
                        onClick={() => activateM.mutate(sel)}
                        disabled={activateM.isPending}
                        className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-2 text-sm font-medium text-white transition hover:bg-emerald-500 disabled:opacity-50"
                      >
                        <Check className="h-4 w-4" /> Make live
                      </button>
                    )}
                    {typeof sel === "number" && !prompts.find((p) => p.id === sel)?.is_active && activeCount >= 1 && (
                      <button
                        onClick={() => abM.mutate(sel)}
                        disabled={abM.isPending}
                        className="inline-flex items-center gap-1.5 rounded-lg border border-line px-3 py-2 text-sm font-medium text-ink transition hover:bg-raised disabled:opacity-50"
                      >
                        Add to A/B
                      </button>
                    )}
                    {typeof sel === "number" && prompts.find((p) => p.id === sel)?.is_active && (
                      <button
                        onClick={() => deactivateM.mutate(sel)}
                        disabled={deactivateM.isPending}
                        className="inline-flex items-center gap-1.5 rounded-lg border border-line px-3 py-2 text-sm font-medium text-ink transition hover:bg-raised disabled:opacity-50"
                      >
                        <Power className="h-4 w-4" /> Take offline
                      </button>
                    )}
                    <button
                      onClick={() => typeof sel === "number" && window.confirm("Delete this version?") && deleteM.mutate(sel)}
                      disabled={deleteM.isPending}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-line px-3 py-2 text-sm font-medium text-red-600 transition hover:bg-red-500/10 disabled:opacity-50"
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                  </>
                )}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
