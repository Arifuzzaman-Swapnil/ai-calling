import {
  CalendarCheck,
  CalendarDays,
  ExternalLink,
  Layers,
  LayoutDashboard,
  Mic,
  PhoneCall,
  ScrollText,
  Settings,
  ShieldCheck,
  Trash2,
  Users,
  type LucideIcon,
} from "lucide-react";
import { NavLink } from "react-router-dom";

import { useAuth } from "../auth/AuthContext";

interface NavItem {
  to: string;
  label: string;
  icon: LucideIcon;
  end?: boolean;
}

const NAV: NavItem[] = [
  { to: "/", label: "Overview", icon: LayoutDashboard, end: true },
  { to: "/calls/live", label: "Live calls", icon: PhoneCall },
  { to: "/leads", label: "Leads", icon: Users },
  { to: "/appointments", label: "Appointments", icon: CalendarCheck },
  { to: "/calendar", label: "Calendar", icon: CalendarDays },
  { to: "/test-agent", label: "Test agent", icon: Mic },
  { to: "/logs", label: "Logs", icon: ScrollText },
  { to: "/settings", label: "Settings", icon: Settings },
];

export function SidebarContent({ onNavigate }: { onNavigate?: () => void }) {
  const { user } = useAuth();
  const isTenantAdmin = user?.role === "owner" || user?.role === "admin";
  const items: NavItem[] = [
    ...NAV,
    // Admin-only pages — visible to tenant owner/admin (matches the backend IsTenantAdmin guard).
    ...(isTenantAdmin ? [{ to: "/prompts", label: "Prompts", icon: Layers } as NavItem] : []),
    ...(isTenantAdmin ? [{ to: "/leads/bin", label: "Bin", icon: Trash2 } as NavItem] : []),
    ...(user?.is_staff ? [{ to: "/admin", label: "Platform admin", icon: ShieldCheck } as NavItem] : []),
  ];

  return (
    <div className="flex h-full flex-col bg-surface bg-sidebar-grad">
      <div className="flex items-center gap-2.5 px-5 py-5">
        <div className="grid h-9 w-9 place-items-center rounded-lg bg-accent-grad text-sm font-bold text-white shadow-glow">
          <Mic className="h-4 w-4" />
        </div>
        <div className="min-w-0">
          <p className="truncate text-sm font-semibold leading-tight text-ink">
            {user?.tenant?.name ?? "AI Calling"}
          </p>
          <p className="text-[11px] text-faint">Voice agent platform</p>
        </div>
      </div>

      <nav className="mt-2 flex-1 space-y-1 px-3">
        {items.map((item) => {
          const Icon = item.icon;
          return (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              onClick={onNavigate}
              className={({ isActive }) =>
                `group flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition ${
                  isActive
                    ? "bg-accent/10 text-ink ring-1 ring-inset ring-accent/30"
                    : "text-muted hover:bg-raised hover:text-ink"
                }`
              }
            >
              {({ isActive }) => (
                <>
                  <Icon className={`h-4 w-4 ${isActive ? "text-accent" : "text-faint group-hover:text-ink"}`} />
                  {item.label}
                </>
              )}
            </NavLink>
          );
        })}
      </nav>

      <div className="m-3 rounded-lg border border-line bg-raised p-3">
        <p className="text-xs font-semibold text-ink">Public lead form</p>
        <p className="mt-0.5 text-[11px] text-muted">Share to capture new leads.</p>
        <a
          href="/apply"
          target="_blank"
          rel="noreferrer"
          className="mt-2 inline-flex items-center gap-1.5 text-xs font-medium text-accent hover:text-accent-hover"
        >
          Open /apply <ExternalLink className="h-3 w-3" />
        </a>
      </div>
    </div>
  );
}

/** Static desktop sidebar column. */
export default function Sidebar() {
  return (
    <aside className="hidden w-64 shrink-0 border-r border-line lg:block">
      <SidebarContent />
    </aside>
  );
}
