import { Navigate, useLocation } from "react-router-dom";

import Spinner from "../components/Spinner";
import { useAuth } from "./AuthContext";

/** Gate dashboard routes: wait for the boot check, then require a logged-in user. */
export default function RequireAuth({ children }: { children: React.ReactNode }) {
  const { user, ready } = useAuth();
  const loc = useLocation();

  if (!ready) {
    return (
      <div className="flex h-screen items-center justify-center">
        <Spinner />
      </div>
    );
  }
  if (!user) {
    return <Navigate to="/login" replace state={{ from: loc.pathname }} />;
  }
  return <>{children}</>;
}
