import type { ReactNode } from "react";
import { Navigate } from "react-router-dom";

import { useAuth } from "./AuthContext";

/**
 * Platform-staff-only page gate.
 *
 * This is UX, not security — every endpoint behind these pages is `IsAdminUser` and the
 * server is the enforcement point.
 *
 * A wrapper rather than the in-component early return used at Admin.tsx:15: that pattern
 * only works because it precedes any hook call. Every Phase 3 ops page calls useQuery, so
 * an early return inside the component would violate the rules of hooks.
 *
 * Sits inside RequireAuth, which already guarantees `ready && user`, so no loading branch
 * is needed here.
 */
export default function RequireStaff({ children }: { children: ReactNode }) {
  const { user } = useAuth();
  if (!user?.is_staff) return <Navigate to="/" replace />;
  return <>{children}</>;
}
