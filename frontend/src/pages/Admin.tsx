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
      <OpenAiKeyCard />
      <TenantsCard />
      <AuditCard />
    </div>
  );
}

function OpenAiKeyCard() {
  const qc = useQueryClient();
  const toast = useToast();
  const { data, isLoading, isError, refetch } = useQuery({ queryKey: ["admin-openai"], queryFn: api.adminGetOpenAiKey });
  const [key, setKey] = useState("");
  const mut = useMutation({
    mutationFn: () => api.adminSetOpenAiKey(key),
    onSuccess: () => {
      setKey("");
      qc.invalidateQueries({ queryKey: ["admin-openai"] });
      toast.success("OpenAI key saved");
    },
    onError: () => toast.error("Couldn’t save the key"),
  });
  return (
    <Card title="Platform OpenAI key" subtitle="Global key used for all tenants' agents & embeddings. Never displayed.">
      {isLoading ? (
        <Skeleton className="h-5 w-64" />
      ) : isError ? (
        <ErrorState title="Couldn’t load key status" onRetry={refetch} />
      ) : (
        <div className="mb-3 flex items-center gap-2 text-sm">
          <span className={`dot ${data?.configured ? "bg-success" : "bg-faint"}`} />
          <span className="text-muted">
            {data?.configured ? `Configured · model ${data.model}` : "Not configured"}
            {data?.updated_at && ` · updated ${new Date(data.updated_at).toLocaleDateString()}`}
          </span>
        </div>
      )}
      <div className="flex gap-2">
        <input className="input" type="password" placeholder="sk-…" value={key} onChange={(e) => setKey(e.target.value)} />
        <button className="btn-primary shrink-0" disabled={!key || mut.isPending} onClick={() => mut.mutate()}>
          {mut.isPending ? <><Loader2 className="h-4 w-4 animate-spin" /> Saving…</> : data?.configured ? "Rotate key" : "Set key"}
        </button>
      </div>
    </Card>
  );
}

function TenantsCard() {
  const qc = useQueryClient();
  const toast = useToast();
  const { data, isLoading, isError, refetch } = useQuery({ queryKey: ["admin-tenants"], queryFn: api.adminTenants });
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
  const { data, isLoading, isError, refetch } = useQuery({ queryKey: ["admin-audit"], queryFn: api.adminAudit });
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
