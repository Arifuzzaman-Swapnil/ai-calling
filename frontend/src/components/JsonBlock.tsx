import { Check, Copy } from "lucide-react";
import { useState } from "react";

import { useToast } from "./Toast";

/**
 * Read-only JSON viewer for dead-letter args/kwargs, audit metadata and health `meta`.
 * The server is responsible for redaction before this ever renders — see
 * crm/utils/log_redaction.redact().
 */
export default function JsonBlock({
  value,
  label,
  maxHeight = "18rem",
}: {
  value: unknown;
  label?: string;
  maxHeight?: string;
}) {
  const toast = useToast();
  const [copied, setCopied] = useState(false);

  let text: string;
  try {
    text = typeof value === "string" ? value : JSON.stringify(value, null, 2);
  } catch {
    text = String(value);
  }
  if (!text || text === "{}" || text === "null") text = "—";

  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      toast.error("Couldn’t copy to the clipboard");
    }
  }

  return (
    <div className="min-w-0">
      <div className="mb-1 flex items-center justify-between gap-2">
        {label && <p className="text-xs font-medium text-muted">{label}</p>}
        <button
          onClick={copy}
          className="btn-ghost btn-sm ml-auto"
          aria-label={`Copy ${label ?? "JSON"} to clipboard`}
        >
          {copied ? <Check className="h-3.5 w-3.5 text-success" /> : <Copy className="h-3.5 w-3.5" />}
        </button>
      </div>
      <pre
        className="overflow-auto whitespace-pre-wrap break-words rounded-lg border border-line bg-base p-3 font-mono text-xs text-muted"
        style={{ maxHeight }}
      >
        {text}
      </pre>
    </div>
  );
}
