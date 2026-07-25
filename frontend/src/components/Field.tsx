import type { ReactNode } from "react";

/**
 * Form-field wrapper — the shared version of the private `Labeled` in Settings.tsx:807.
 * Wraps a control you supply; it does not render the control itself (unlike Login.tsx's
 * `Field`, which is a controlled input and is deliberately left alone).
 */
export function Labeled({
  label,
  hint,
  error,
  required,
  htmlFor,
  children,
}: {
  label: string;
  hint?: string;
  error?: string;
  required?: boolean;
  htmlFor?: string;
  children: ReactNode;
}) {
  return (
    <div>
      <label className="label" htmlFor={htmlFor}>
        {label}
        {required && <span className="ml-1 text-danger">*</span>}
      </label>
      {children}
      {error ? <p className="field-error">{error}</p> : hint ? <p className="field-hint">{hint}</p> : null}
    </div>
  );
}

/**
 * Read-only key/value row — the shared version of the private `Row` in LeadDetail.tsx:1173.
 * Renders an em dash for a missing value, per the house convention.
 */
export function DetailRow({
  label,
  value,
  mono,
}: {
  label: string;
  value?: ReactNode;
  mono?: boolean;
}) {
  const empty = value === null || value === undefined || value === "";
  return (
    <div className="flex items-start justify-between gap-4 py-1.5">
      <span className="shrink-0 text-xs text-faint">{label}</span>
      <span className={`min-w-0 text-right text-sm ${empty ? "text-faint" : "text-ink"} ${mono ? "font-mono text-xs" : ""}`}>
        {empty ? "—" : value}
      </span>
    </div>
  );
}
