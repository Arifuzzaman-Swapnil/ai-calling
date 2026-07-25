/**
 * Unwrap a server error message from an axios rejection.
 *
 * Replaces the ad-hoc cast repeated at Admin.tsx:50, Settings.tsx:81, LeadDetail.tsx:83.
 * The backend's structured-error handler (backend/api/errors.py) adds `safe_message`
 * alongside the legacy `error`/`detail` keys, so all three are checked.
 */
export function apiError(e: unknown, fallback: string): string {
  const data = (
    e as { response?: { data?: { error?: string; detail?: string; safe_message?: string } } }
  )?.response?.data;
  return data?.error || data?.safe_message || data?.detail || fallback;
}
