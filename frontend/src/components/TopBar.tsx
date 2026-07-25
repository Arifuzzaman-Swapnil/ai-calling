import { LogOut, Menu, Plus, UserRound } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";

import { useAuth } from "../auth/AuthContext";
import SystemStatus from "./SystemStatus";

const TITLES: Record<string, string> = {
  "/": "Overview",
  "/leads": "Leads",
  // Explicit: without it the /leads/ prefix fallback below mislabels the Bin "Lead detail".
  "/leads/bin": "Bin",
  "/calls/live": "Live calls",
  "/appointments": "Appointments",
  "/calendar": "Calendar",
  "/test-agent": "Test agent",
  "/prompts": "Prompts",
  "/logs": "Logs",
  "/settings": "Settings",
  "/admin": "Platform admin",
  "/ops/suppression": "Number suppression",
  "/ops/idempotency": "Idempotency ledger",
  "/ops/health": "System health",
  "/ops/flags": "Feature flags & emergency controls",
  "/ops/dead-letters": "Dead-letter queue",
};

function titleFor(pathname: string): string {
  if (TITLES[pathname]) return TITLES[pathname];
  if (pathname.startsWith("/calls/")) return "Call detail";
  if (pathname.startsWith("/leads/")) return "Lead detail";
  return "Dashboard";
}

export default function TopBar({ onMenu }: { onMenu: () => void }) {
  const { pathname } = useLocation();
  const { user, logout } = useAuth();
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const onClick = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) setMenuOpen(false);
    };
    document.addEventListener("mousedown", onClick);
    return () => document.removeEventListener("mousedown", onClick);
  }, []);

  const tenantName = user?.tenant?.name ?? "";
  const initials = (tenantName || user?.email || "?")
    .split(/\s+/)
    .map((w) => w[0])
    .slice(0, 2)
    .join("")
    .toUpperCase();

  return (
    <header className="sticky top-0 z-30 flex items-center justify-between border-b border-line bg-base/80 px-4 py-3 backdrop-blur sm:px-6">
      <div className="flex items-center gap-3">
        <button onClick={onMenu} className="btn-ghost -ml-2 p-2 lg:hidden" aria-label="Open menu">
          <Menu className="h-5 w-5" />
        </button>
        <div>
          <h1 className="text-base font-semibold text-ink">{titleFor(pathname)}</h1>
          <p className="hidden text-xs text-faint sm:block">{tenantName || "AI calling & lead qualification"}</p>
        </div>
      </div>

      <div className="flex items-center gap-3">
        <SystemStatus />
        <Link to="/apply" target="_blank" className="btn-outline btn-sm hidden sm:inline-flex">
          <Plus className="h-3.5 w-3.5" /> New lead
        </Link>

        <div className="relative" ref={menuRef}>
          <button
            onClick={() => setMenuOpen((v) => !v)}
            className="grid h-9 w-9 place-items-center rounded-full border border-line bg-raised text-sm font-semibold text-ink transition hover:border-line-strong"
            title={user?.email}
          >
            {initials}
          </button>
          {menuOpen && (
            <div className="absolute right-0 mt-2 w-56 animate-fade-in overflow-hidden rounded-xl border border-line bg-overlay shadow-pop">
              <div className="border-b border-line px-4 py-3">
                <p className="flex items-center gap-2 text-sm font-medium text-ink">
                  <UserRound className="h-4 w-4 text-muted" /> {tenantName || "Account"}
                </p>
                <p className="mt-0.5 truncate text-xs text-faint">{user?.email}</p>
              </div>
              <button
                onClick={logout}
                className="flex w-full items-center gap-2 px-4 py-2.5 text-left text-sm text-muted transition hover:bg-raised hover:text-ink"
              >
                <LogOut className="h-4 w-4" /> Sign out
              </button>
            </div>
          )}
        </div>
      </div>
    </header>
  );
}
