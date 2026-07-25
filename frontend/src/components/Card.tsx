import type { ReactNode } from "react";

/**
 * The shared panel. Consolidates the three private copies that exist today
 * (Admin.tsx:260 plain, Settings.tsx:788 with an icon chip, LeadDetail.tsx:1146 `Panel`
 * with a count) into one component. Those files are left alone — new pages use this.
 *
 * `.card` ships with no padding by design, so this adds it.
 */
export default function Card({
  title,
  subtitle,
  icon,
  count,
  actions,
  tone = "default",
  pad = "p-5",
  children,
}: {
  title?: ReactNode;
  subtitle?: string;
  /** An h-4 w-4 lucide icon; rendered in a raised chip like Settings.tsx:790. */
  icon?: ReactNode;
  count?: number;
  /** Right-aligned header slot — buttons, filters, a status chip. */
  actions?: ReactNode;
  /** "danger" is the emergency-stop treatment (P3-02). */
  tone?: "default" | "danger";
  pad?: string;
  children: ReactNode;
}) {
  const toneCls = tone === "danger" ? "border-danger/40 bg-danger/5" : "";
  const hasHeader = title !== undefined || actions !== undefined;

  return (
    <section className={`card ${toneCls} ${pad}`}>
      {hasHeader && (
        <div className="mb-4 flex items-start justify-between gap-3">
          <div className="flex min-w-0 items-start gap-3">
            {icon && (
              <div
                className={`grid h-8 w-8 shrink-0 place-items-center rounded-lg border ${
                  tone === "danger"
                    ? "border-danger/30 bg-danger/10 text-danger"
                    : "border-line bg-raised text-muted"
                }`}
              >
                {icon}
              </div>
            )}
            <div className="min-w-0">
              {title !== undefined && (
                <h2 className="flex items-center gap-2 text-lg font-semibold text-ink">
                  <span className="truncate">{title}</span>
                  {count !== undefined && (
                    <span className="chip shrink-0 tabular-nums">{count}</span>
                  )}
                </h2>
              )}
              {subtitle && <p className="mt-0.5 text-sm text-muted">{subtitle}</p>}
            </div>
          </div>
          {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
        </div>
      )}
      {children}
    </section>
  );
}
