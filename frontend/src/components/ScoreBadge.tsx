import type { UrgencyScore } from "../types";

const MAP: Record<UrgencyScore, { label: string; cls: string; dot: string }> = {
  hot: { label: "Hot", cls: "bg-danger/15 text-danger", dot: "bg-danger" },
  warm: { label: "Warm", cls: "bg-warning/15 text-warning", dot: "bg-warning" },
  nurture: { label: "Nurture", cls: "bg-info/15 text-info", dot: "bg-info" },
  unqualified: { label: "Unqualified", cls: "bg-raised text-faint", dot: "bg-faint" },
  unknown: { label: "—", cls: "bg-raised text-faint", dot: "bg-faint" },
};

export default function ScoreBadge({ score }: { score: UrgencyScore }) {
  const s = MAP[score] ?? MAP.unknown;
  return (
    <span className={`badge ${s.cls}`}>
      <span className={`dot ${s.dot}`} />
      {s.label}
    </span>
  );
}
