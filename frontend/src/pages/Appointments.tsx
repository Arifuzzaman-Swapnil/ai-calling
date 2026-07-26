import { useQuery } from "@tanstack/react-query";
import { CalendarCheck, ClipboardList, LayoutGrid, List, Video } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";

import { api } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import AppointmentBriefModal from "../components/AppointmentBrief";
import EmptyState from "../components/EmptyState";
import ErrorState from "../components/ErrorState";
import MonthCalendar from "../components/MonthCalendar";
import { TableSkeleton } from "../components/Skeleton";
import StatusBadge from "../components/StatusBadge";
import { formatInTz } from "../lib/format";
import type { Appointment } from "../types";

type Tab = "upcoming" | "past";
type View = "list" | "calendar";

export default function Appointments() {
  // Phase 4 (P4-19): the rep's preparation brief. Regenerating overwrites what someone
  // may already have printed, so it is gated on tenant-admin the same way the server is.
  const { user } = useAuth();
  const [briefFor, setBriefFor] = useState<number | null>(null);
  const [view, setView] = useState<View>("list");
  const [tab, setTab] = useState<Tab>("upcoming");

  // List view shows the chosen tab; calendar view shows everything.
  const list = useQuery({
    queryKey: ["appointments", tab],
    queryFn: () => api.getAppointments(tab),
    enabled: view === "list",
  });
  const all = useQuery({
    queryKey: ["appointments", "all"],
    queryFn: () => api.getAppointments(),
    enabled: view === "calendar",
  });

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        {/* List/Calendar toggle */}
        <div className="inline-flex rounded-lg border border-line bg-surface p-1">
          {(["list", "calendar"] as View[]).map((v) => (
            <button
              key={v}
              onClick={() => setView(v)}
              className={`inline-flex items-center gap-1.5 rounded-md px-3.5 py-1.5 text-sm font-medium capitalize transition ${
                view === v ? "bg-accent text-accent-fg" : "text-muted hover:text-ink"
              }`}
            >
              {v === "calendar" ? (
                <>
                  <LayoutGrid className="h-3.5 w-3.5" /> Calendar
                </>
              ) : (
                <>
                  <List className="h-3.5 w-3.5" /> List
                </>
              )}
            </button>
          ))}
        </div>

        {/* upcoming/past only matters in list view */}
        {view === "list" && (
          <div className="inline-flex rounded-lg border border-line bg-surface p-1">
            {(["upcoming", "past"] as Tab[]).map((t) => (
              <button
                key={t}
                onClick={() => setTab(t)}
                className={`rounded-md px-3.5 py-1.5 text-sm font-medium capitalize transition ${
                  tab === t ? "bg-accent text-accent-fg" : "text-muted hover:text-ink"
                }`}
              >
                {t}
              </button>
            ))}
          </div>
        )}
      </div>

      {view === "calendar" ? (
        all.isLoading ? (
          <TableSkeleton />
        ) : all.isError ? (
          <ErrorState
            title="Couldn’t load appointments"
            hint="There was a problem fetching your appointments."
            onRetry={() => all.refetch()}
          />
        ) : (
          <MonthCalendar appointments={(all.data?.results as Appointment[]) ?? []} />
        )
      ) : list.isLoading ? (
        <TableSkeleton />
      ) : list.isError ? (
        <ErrorState
          title="Couldn’t load appointments"
          hint="There was a problem fetching your appointments."
          onRetry={() => list.refetch()}
        />
      ) : !list.data?.results.length ? (
        <EmptyState
          title={`No ${tab} appointments`}
          hint="Appointments booked by the AI agent (native calendar) appear here."
          icon={<CalendarCheck className="h-5 w-5" />}
        />
      ) : (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>When (ET)</th>
                <th>Type</th>
                <th>Lead</th>
                <th>Status</th>
                <th>Meet</th>
                <th className="w-28" />
              </tr>
            </thead>
            <tbody>
              {list.data.results.map((a) => (
                <tr key={a.id}>
                  <td className="font-medium text-ink">
                    {formatInTz(a.start_time, a.timezone)}
                  </td>
                  <td className="text-muted">{a.event_type_display}</td>
                  <td>
                    <Link to={`/leads/${a.lead}`} className="link">
                      {a.lead_name || a.lead_phone}
                    </Link>
                  </td>
                  <td>
                    <StatusBadge status={a.status} />
                  </td>
                  <td>
                    {a.meet_link && (
                      <a
                        href={a.meet_link}
                        target="_blank"
                        rel="noreferrer"
                        className="link inline-flex items-center"
                        title="Google Meet"
                        aria-label="Google Meet"
                      >
                        <Video className="h-4 w-4" />
                      </a>
                    )}
                  </td>
                  <td>
                    <button
                      className="btn-outline btn-sm"
                      onClick={() => setBriefFor(a.id)}
                      aria-label={`Preparation brief for ${a.lead_name || a.lead_phone}`}
                    >
                      <ClipboardList className="h-3.5 w-3.5" />
                      Brief
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {briefFor !== null && (
        <AppointmentBriefModal
          appointmentId={briefFor}
          canRegenerate={Boolean(user)}
          onClose={() => setBriefFor(null)}
        />
      )}
    </div>
  );
}
