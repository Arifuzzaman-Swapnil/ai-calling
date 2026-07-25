import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Loader2, ShieldCheck } from "lucide-react";
import { useState } from "react";
import { Navigate } from "react-router-dom";

import { api, type AdminTenant } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import EmptyState from "../components/EmptyState";
import ErrorState from "../components/ErrorState";
import { Skeleton, TableSkeleton } from "../components/Skeleton";
import { useToast } from "../components/Toast";

export default function Admin() {
  const { user } = useAuth();
  if (!user?.is_staff) return <Navigate to="/" replace />;
  return (
    <div className="space-y-6">
      <AiProvidersCard />
      <TenantsCard />
      <AuditCard />
    </div>
  );
}

// Phase 1.5 — platform AI Providers: the OpenAI + Gemini credentials plus the system-default
// reasoning brain. Keys are write-only (never echoed); a provider can't be made the default
// until its key is set (the server enforces this too).
function AiProvidersCard() {
  const qc = useQueryClient();
  const toast = useToast();
  const { data, isLoading, isError, refetch } = useQuery({ queryKey: ["admin-openai"], queryFn: () => api.adminGetOpenAiKey() });
  const [openaiKey, setOpenaiKey] = useState("");
  const [geminiKey, setGeminiKey] = useState("");
  const invalidate = () => qc.invalidateQueries({ queryKey: ["admin-openai"] });

  const saveOpenai = useMutation({
    mutationFn: () => api.adminSetOpenAiKey(openaiKey),
    onSuccess: () => { setOpenaiKey(""); invalidate(); toast.success("OpenAI key saved"); },
    onError: () => toast.error("Couldn’t save the OpenAI key"),
  });
  const saveGemini = useMutation({
    mutationFn: () => api.adminSetAiProviders({ gemini_api_key: geminiKey }),
    onSuccess: () => { setGeminiKey(""); invalidate(); toast.success("Gemini key saved"); },
    onError: () => toast.error("Couldn’t save the Gemini key"),
  });
  const setDefault = useMutation({
    mutationFn: (provider: string) => api.adminSetAiProviders({ default_brain_provider: provider }),
    onSuccess: (_r, provider) => { invalidate(); toast.success(`Default brain → ${provider === "gemini" ? "Gemini" : "OpenAI"}`); },
    onError: (e: unknown) => {
      const msg = (e as { response?: { data?: { error?: string } } })?.response?.data?.error;
      toast.error(msg || "Couldn’t change the default brain");
    },
  });

  const current = data?.default_brain_provider ?? "openai";

  return (
    <Card title="AI Providers" subtitle="Reasoning brains available to every tenant. Keys are never displayed.">
      {isLoading ? (
        <Skeleton className="h-24 w-full" />
      ) : isError ? (
        <ErrorState title="Couldn’t load provider status" onRetry={refetch} />
      ) : (
        <div className="space-y-5">
          {/* OpenAI */}
          <ProviderRow
            name="OpenAI"
            configured={!!data?.configured}
            detail={data?.configured ? `model ${data.model}` : "Not configured"}
            updatedAt={data?.updated_at}
            placeholder="sk-…"
            value={openaiKey}
            onChange={setOpenaiKey}
            onSave={() => saveOpenai.mutate()}
            saving={saveOpenai.isPending}
          />
          {/* Gemini */}
          <ProviderRow
            name="Gemini"
            configured={!!data?.gemini_configured}
            detail={data?.gemini_configured ? `model ${data.gemini_model}` : "Not configured"}
            placeholder="AIza…"
            value={geminiKey}
            onChange={setGeminiKey}
            onSave={() => saveGemini.mutate()}
            saving={saveGemini.isPending}
          />
          {/* System-default brain */}
          <div className="border-t border-line pt-4">
            <p className="mb-2 text-sm font-medium text-ink">System-default brain</p>
            <p className="mb-3 text-xs text-muted">
              Runs every call unless a tenant or an individual call overrides it.
            </p>
            <div className="flex flex-wrap gap-2">
              {[
                { id: "openai", label: "OpenAI", enabled: !!data?.configured },
                { id: "gemini", label: "Gemini", enabled: !!data?.gemini_configured },
              ].map((opt) => (
                <button
                  key={opt.id}
                  className={`btn-sm ${current === opt.id ? "btn-primary" : "btn-outline"}`}
                  disabled={!opt.enabled || setDefault.isPending || current === opt.id}
                  title={opt.enabled ? "" : `Add a ${opt.label} key first`}
                  onClick={() => setDefault.mutate(opt.id)}
                >
                  {current === opt.id && <Check className="h-3.5 w-3.5" />}
                  {opt.label}
                  {!opt.enabled && <span className="text-faint"> (no key)</span>}
                </button>
              ))}
            </div>
          </div>
        </div>
      )}
    </Card>
  );
}

function ProviderRow({
  name, configured, detail, updatedAt, placeholder, value, onChange, onSave, saving,
}: {
  name: string; configured: boolean; detail: string; updatedAt?: string;
  placeholder: string; value: string; onChange: (v: string) => void; onSave: () => void; saving: boolean;
}) {
  return (
    <div>
      <div className="mb-2 flex items-center gap-2 text-sm">
        <span className="font-medium text-ink">{name}</span>
        <span className={`dot ${configured ? "bg-success" : "bg-faint"}`} />
        <span className="text-muted">
          {configured ? `Configured · ${detail}` : detail}
          {updatedAt && ` · updated ${new Date(updatedAt).toLocaleDateString()}`}
        </span>
      </div>
      <div className="flex gap-2">
        <input className="input" type="password" placeholder={placeholder} value={value} onChange={(e) => onChange(e.target.value)} />
        <button className="btn-primary shrink-0" disabled={!value || saving} onClick={onSave}>
          {saving ? <><Loader2 className="h-4 w-4 animate-spin" /> Saving…</> : configured ? "Rotate key" : "Set key"}
        </button>
      </div>
    </div>
  );
}

function TenantsCard() {
  const qc = useQueryClient();
  const toast = useToast();
  const { data, isLoading, isError, refetch } = useQuery({ queryKey: ["admin-tenants"], queryFn: () => api.adminTenants() });
  const suspend = useMutation({
    mutationFn: (id: number) => api.adminSuspend(id),
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: ["admin-tenants"] });
      toast.success(r.status === "suspended" ? "Tenant suspended" : "Tenant reactivated");
    },
    onError: () => toast.error("Action failed"),
  });

  if (isLoading) return <Card title="Tenants"><TableSkeleton rows={5} /></Card>;
  if (isError) return <Card title="Tenants"><ErrorState title="Couldn’t load tenants" onRetry={refetch} /></Card>;
  if (!data?.length) {
    return (
      <Card title="Tenants">
        <EmptyState title="No tenants yet" hint="Workspaces appear here once they sign up." icon={<ShieldCheck className="h-5 w-5" />} />
      </Card>
    );
  }

  return (
    <Card title={`Tenants (${data.length})`} subtitle="Every workspace on the platform — usage is this billing period.">
      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              <th>Tenant</th>
              <th>Plan</th>
              <th>Status</th>
              <th>Calls / min</th>
              <th>SMS</th>
              <th>Leads</th>
              <th>KB</th>
              <th>Twilio</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {data.map((t: AdminTenant) => (
              <tr key={t.id}>
                <td>
                  <p className="font-medium text-ink">{t.name}</p>
                  <p className="text-xs text-faint">{t.owner_email}</p>
                </td>
                <td className="capitalize text-muted">{t.plan ?? "—"}</td>
                <td>
                  <span className={`badge ${
                    t.status === "suspended" ? "bg-danger/15 text-danger" : "bg-success/15 text-success"
                  }`}>{t.status}</span>
                </td>
                <td className="tabular-nums">
                  {t.usage.calls} / {t.usage.call_minutes}
                  <span className="text-faint">{t.limits.call_minutes != null ? ` of ${t.limits.call_minutes}` : ""}</span>
                </td>
                <td className="tabular-nums">{t.usage.sms}</td>
                <td className="tabular-nums">{t.leads}</td>
                <td className="tabular-nums">{t.kb_chunks}</td>
                <td>
                  {t.twilio_configured
                    ? <Check className="h-4 w-4 text-success" aria-label="Configured" />
                    : <span className="dot bg-faint" aria-label="Not configured" />}
                </td>
                <td className="text-right">
                  <button
                    className={t.status === "suspended" ? "btn-outline btn-sm" : "btn-danger btn-sm"}
                    disabled={suspend.isPending}
                    onClick={() => suspend.mutate(t.id)}
                  >
                    {t.status === "suspended" ? "Activate" : "Suspend"}
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

function AuditCard() {
  // Wrapped, not a bare reference: adminAudit now takes params, and React Query would
  // otherwise pass its QueryFunctionContext as arg 0 and spread it into axios `params`.
  const { data, isLoading, isError, refetch } = useQuery({ queryKey: ["admin-audit"], queryFn: () => api.adminAudit() });
  if (isLoading) return <Card title="Audit log"><TableSkeleton rows={6} /></Card>;
  if (isError) return <Card title="Audit log"><ErrorState title="Couldn’t load audit log" onRetry={refetch} /></Card>;
  if (!data?.length) {
    return (
      <Card title="Audit log">
        <EmptyState title="No activity yet" hint="Security-relevant actions across the platform will show up here." icon={<ShieldCheck className="h-5 w-5" />} />
      </Card>
    );
  }
  return (
    <Card title="Audit log" subtitle="Recent security-relevant actions across the platform.">
      <ul className="divide-y divide-line text-sm">
        {data.slice(0, 40).map((a) => (
          <li key={a.id} className="flex items-center justify-between gap-3 py-2">
            <div className="min-w-0">
              <span className="font-mono text-xs text-accent">{a.action}</span>
              <span className="ml-2 text-muted">
                {a.actor ?? "system"}{a.tenant ? ` · ${a.tenant}` : ""}
                {a.target_type ? ` · ${a.target_type}#${a.target_id}` : ""}
                {a.ip ? ` · ${a.ip}` : ""}
              </span>
            </div>
            <span className="shrink-0 text-xs text-faint tabular-nums">{new Date(a.created_at).toLocaleString()}</span>
          </li>
        ))}
      </ul>
    </Card>
  );
}

function Card({ title, subtitle, children }: { title: string; subtitle?: string; children: React.ReactNode }) {
  return (
    <div className="card p-6">
      <h2 className="text-lg font-semibold text-ink">{title}</h2>
      {subtitle && <p className="mb-4 mt-0.5 text-sm text-muted">{subtitle}</p>}
      <div className="mt-4">{children}</div>
    </div>
  );
}
