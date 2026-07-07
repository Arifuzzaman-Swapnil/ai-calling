import { Inbox } from "lucide-react";
import type { ReactNode } from "react";

export default function EmptyState({
  title,
  hint,
  icon,
  action,
}: {
  title: string;
  hint?: string;
  icon?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-line bg-surface/40 py-16 text-center">
      <div className="grid h-12 w-12 place-items-center rounded-xl border border-line bg-raised text-muted">
        {icon ?? <Inbox className="h-5 w-5" />}
      </div>
      <p className="mt-4 font-medium text-ink">{title}</p>
      {hint && <p className="mt-1 max-w-sm text-sm text-muted">{hint}</p>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}
