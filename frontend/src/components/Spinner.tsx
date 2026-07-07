import { Loader2 } from "lucide-react";

export default function Spinner({ label = "Loading…" }: { label?: string }) {
  return (
    <div className="flex items-center justify-center gap-3 py-16 text-muted">
      <Loader2 className="h-5 w-5 animate-spin text-accent" />
      <span className="text-sm">{label}</span>
    </div>
  );
}
