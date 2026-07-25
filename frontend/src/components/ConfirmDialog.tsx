import { useEffect, useState, type ReactNode } from "react";

import Modal from "./Modal";

/**
 * Destructive-action confirmation (Phase 3).
 *
 * The rest of the codebase confirms with `window.confirm()` (Leads.tsx:153, Settings.tsx:358).
 * That cannot collect a typed confirmation string or a required reason, both of which the
 * P3-02/03/05/07 requirements mandate — so this is a deliberate, narrow deviation. It is built
 * ON TOP of the shared Modal, so Escape-to-close, backdrop-click and the footer contract
 * (.btn-ghost Cancel first, then the confirm variant) are inherited rather than re-implemented.
 */
export interface ConfirmDialogProps {
  open: boolean;
  onClose: () => void;
  /** Receives the trimmed reason, or "" when requireReason is false. */
  onConfirm: (reason: string) => void;
  title: string;
  /** Say exactly what will happen, and to how many rows. */
  message: ReactNode;
  confirmLabel?: string;
  tone?: "danger" | "primary";
  /** When set, the operator must type this EXACTLY before Confirm enables. */
  confirmText?: string;
  requireReason?: boolean;
  reasonLabel?: string;
  reasonPlaceholder?: string;
  pending?: boolean;
}

export default function ConfirmDialog({
  open,
  onClose,
  onConfirm,
  title,
  message,
  confirmLabel = "Confirm",
  tone = "primary",
  confirmText,
  requireReason = false,
  reasonLabel = "Reason (recorded in the audit log)",
  reasonPlaceholder = "Why are you doing this?",
  pending = false,
}: ConfirmDialogProps) {
  const [typed, setTyped] = useState("");
  const [reason, setReason] = useState("");

  // Reset on every open. Without this, state leaks across openings and a second
  // confirmation sails through instantly with the previous answer still filled in.
  useEffect(() => {
    if (open) {
      setTyped("");
      setReason("");
    }
  }, [open]);

  // Exact match — no trim, no case-fold. "delete 12" must not pass for "DELETE 12".
  const textOk = !confirmText || typed === confirmText;
  const reasonOk = !requireReason || reason.trim().length > 0;
  const canConfirm = !pending && textOk && reasonOk;

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={title}
      footer={
        <>
          <button className="btn-ghost" onClick={onClose} disabled={pending}>
            Cancel
          </button>
          <button
            className={tone === "danger" ? "btn-danger" : "btn-primary"}
            onClick={() => canConfirm && onConfirm(reason.trim())}
            disabled={!canConfirm}
          >
            {pending ? "Working…" : confirmLabel}
          </button>
        </>
      }
    >
      <div className="space-y-4">
        <div className="text-sm text-muted">{message}</div>

        {confirmText && (
          <div>
            <label className="label" htmlFor="confirm-text">
              Type <span className="kbd">{confirmText}</span> to confirm
            </label>
            <input
              id="confirm-text"
              className="input"
              value={typed}
              onChange={(e) => setTyped(e.target.value)}
              autoComplete="off"
              spellCheck={false}
              disabled={pending}
            />
            {typed.length > 0 && !textOk && (
              <p className="field-error">That doesn’t match — check for typos or extra spaces.</p>
            )}
          </div>
        )}

        {requireReason && (
          <div>
            <label className="label" htmlFor="confirm-reason">
              {reasonLabel}
            </label>
            <textarea
              id="confirm-reason"
              className="textarea"
              rows={2}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder={reasonPlaceholder}
              disabled={pending}
            />
          </div>
        )}
      </div>
    </Modal>
  );
}
