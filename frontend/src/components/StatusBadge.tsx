// Dark status pills with a leading status dot (mirrors crm/admin.py statuses).
const COLORS: Record<string, { cls: string; dot: string }> = {
  new: { cls: "bg-info/15 text-info", dot: "bg-info" },
  calling: { cls: "bg-accent/15 text-accent", dot: "bg-accent animate-pulse" },
  contacted: { cls: "bg-info/15 text-info", dot: "bg-info" },
  booked: { cls: "bg-success/15 text-success", dot: "bg-success" },
  transferred: { cls: "bg-success/15 text-success", dot: "bg-success" },
  callback: { cls: "bg-warning/15 text-warning", dot: "bg-warning" },
  no_answer: { cls: "bg-warning/15 text-warning", dot: "bg-warning" },
  nurture: { cls: "bg-raised text-muted", dot: "bg-muted" },
  closed: { cls: "bg-raised text-faint", dot: "bg-faint" },
  dnc: { cls: "bg-danger/15 text-danger", dot: "bg-danger" },
};

export default function StatusBadge({ status, label }: { status: string; label?: string }) {
  const s = COLORS[status] ?? { cls: "bg-raised text-muted", dot: "bg-muted" };
  return (
    <span className={`badge ${s.cls}`}>
      <span className={`dot ${s.dot}`} />
      {label ?? status}
    </span>
  );
}
