import {
  CalendarCheck,
  CalendarDays,
  ClipboardCheck,
  ExternalLink,
  Fingerprint,
  HeartPulse,
  Layers,
  LayoutDashboard,
  ListChecks,
  Mic,
  PackageX,
  PhoneCall,
  PhoneOff,
  ScrollText,
  Settings,
  ShieldAlert,
  ShieldCheck,
  Trash2,
  Users,
  type LucideIcon,
} from "lucide-react";
import { Fragment } from "react";
import { NavLink } from "react-router-dom";

import { useAuth } from "../auth/AuthContext";

interface NavItem {
  to: string;
  label: string;
  icon: LucideIcon;
  end?: boolean;
  /** undefined = the top, unlabelled group. */
  section?: string;
  /** Render only for platform staff. */
  staff?: boolean;
}

const NAV: NavItem[] = [
  { to: "/", label: "Overview", icon: LayoutDashboard, end: true },
  { to: "/leads", label: "Leads", icon: Users },
  { to: "/calls/live", label: "Live calls", icon: PhoneCall },
  { to: "/appointments", label: "Appointments", icon: CalendarCheck },
  { to: "/calendar", label: "Calendar", icon: CalendarDays },
  { to: "/test-agent", label: "Test agent", icon: Mic },
  { to: "/prompts", label: "Prompts", icon: Layers },
  // Phase 4 (P4-05/P4-08). Sits with the lead-facing pages, not under Operations: it is the
  // tenant's own lead data, reviewed by their admins, not a platform-staff surface.
  // Phase 4 (P4-09…P4-11): what the AI asks. Sits next to Prompts — both are "what the
  // agent says", as opposed to the lead-data pages above.
  { to: "/questions", label: "AI questions", icon: ListChecks },
  { to: "/review-queue", label: "Memory review", icon: ClipboardCheck },
  { to: "/leads/bin", label: "Bin", icon: Trash2 },

  { section: "Operations", to: "/ops/health", label: "System health", icon: HeartPulse, staff: true },
  { section: "Operations", to: "/ops/flags", label: "Feature flags", icon: ShieldAlert, staff: true },
  { section: "Operations", to: "/ops/dead-letters", label: "Dead letters", icon: PackageX, staff: true },
  { section: "Operations", to: "/logs", label: "Logs", icon: ScrollText },
  { section: "Operations", to: "/ops/idempotency", label: "Idempotency ledger", icon: Fingerprint, staff: true },
  { section: "Operations", to: "/ops/suppression", label: "Suppression list", icon: PhoneOff, staff: true },

  { section: "Account", to: "/settings", label: "Settings", icon: Settings },
  { section: "Account", to: "/admin", label: "Platform admin", icon: ShieldCheck, staff: true },
];

export function SidebarContent({ onNavigate }: { onNavigate?: () => void }) {
  const { user } = useAuth();
  const items = NAV.filter((i) => !i.staff || user?.is_staff);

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

      {/* overflow-y-auto: with the Operations/Account sections the list can exceed the
          viewport on a short screen and would otherwise clip the footer card below. */}
      <nav className="mt-2 flex-1 space-y-1 overflow-y-auto px-3">
        {items.map((item, i) => {
          const Icon = item.icon;
          // Fragment emits no DOM node, so the header <p> and the NavLinks stay direct
          // children of the nav and `space-y-1` keeps working.
          return (
            <Fragment key={item.to}>
              {item.section && item.section !== items[i - 1]?.section && (
                <p className="px-3 pb-1 pt-4 text-[10px] font-semibold uppercase tracking-wider text-faint">
                  {item.section}
                </p>
              )}
              <NavLink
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
            </Fragment>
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
