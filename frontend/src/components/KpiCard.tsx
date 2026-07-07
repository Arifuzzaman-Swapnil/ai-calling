import { TrendingDown, TrendingUp } from "lucide-react";
import type { ReactNode } from "react";

export default function KpiCard({
  label,
  value,
  accent,
  icon,
  iconTone = "text-muted",
  hint,
  trend,
}: {
  label: string;
  value: ReactNode;
  accent?: string;
  icon?: ReactNode;
  iconTone?: string;
  hint?: string;
  trend?: { label: string; dir: "up" | "down" | "flat" };
}) {
  return (
    <div className="card card-hover p-5">
      <div className="flex items-start justify-between">
        <p className="text-sm font-medium text-muted">{label}</p>
        {icon && (
          <span className={`grid h-9 w-9 place-items-center rounded-lg border border-line bg-raised ${iconTone}`}>
            {icon}
          </span>
        )}
      </div>
      <p className={`mt-3 text-3xl font-bold tabular-nums ${accent ?? "text-ink"}`}>{value}</p>
      {(trend || hint) && (
        <div className="mt-1.5 flex items-center gap-2 text-xs">
          {trend && (
            <span
              className={`inline-flex items-center gap-1 font-medium ${
                trend.dir === "down" ? "text-danger" : trend.dir === "up" ? "text-success" : "text-faint"
              }`}
            >
              {trend.dir === "up" && <TrendingUp className="h-3 w-3" />}
              {trend.dir === "down" && <TrendingDown className="h-3 w-3" />}
              {trend.label}
            </span>
          )}
          {hint && <span className="text-faint">{hint}</span>}
        </div>
      )}
    </div>
  );
}
