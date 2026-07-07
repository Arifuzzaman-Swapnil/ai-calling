import { ChevronLeft, ChevronRight } from "lucide-react";
import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";

import { formatInTz } from "../lib/format";
import type { Appointment } from "../types";

const BIZ_TZ = "America/New_York";
const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

/** YYYY-MM-DD for an appointment in the business timezone (so it lands on the right day). */
function dayKey(iso: string | null): string {
  if (!iso) return "";
  // en-CA gives ISO-like YYYY-MM-DD; force the business tz.
  return new Date(iso).toLocaleDateString("en-CA", { timeZone: BIZ_TZ });
}

export default function MonthCalendar({ appointments }: { appointments: Appointment[] }) {
  const navigate = useNavigate();
  const [cursor, setCursor] = useState(() => {
    const now = new Date();
    return { y: now.getFullYear(), m: now.getMonth() }; // m = 0-11
  });

  const byDay = useMemo(() => {
    const map: Record<string, Appointment[]> = {};
    for (const a of appointments) {
      const k = dayKey(a.start_time);
      if (k) (map[k] ??= []).push(a);
    }
    return map;
  }, [appointments]);

  const first = new Date(cursor.y, cursor.m, 1);
  const startPad = first.getDay(); // leading blanks
  const daysInMonth = new Date(cursor.y, cursor.m + 1, 0).getDate();
  const todayKey = new Date().toLocaleDateString("en-CA", { timeZone: BIZ_TZ });

  const cells: (number | null)[] = [
    ...Array(startPad).fill(null),
    ...Array.from({ length: daysInMonth }, (_, i) => i + 1),
  ];
  while (cells.length % 7 !== 0) cells.push(null);

  const monthLabel = first.toLocaleDateString(undefined, { month: "long", year: "numeric" });
  const shift = (delta: number) => {
    const m = cursor.m + delta;
    setCursor({ y: cursor.y + Math.floor(m / 12), m: ((m % 12) + 12) % 12 });
  };

  const keyFor = (d: number) =>
    `${cursor.y}-${String(cursor.m + 1).padStart(2, "0")}-${String(d).padStart(2, "0")}`;

  return (
    <div className="card p-4">
      <div className="mb-3 flex items-center justify-between">
        <button className="btn-outline btn-sm" onClick={() => shift(-1)} aria-label="Previous month">
          <ChevronLeft className="h-4 w-4" />
        </button>
        <h2 className="font-semibold text-ink">{monthLabel} <span className="text-xs text-faint">(ET)</span></h2>
        <button className="btn-outline btn-sm" onClick={() => shift(1)} aria-label="Next month">
          <ChevronRight className="h-4 w-4" />
        </button>
      </div>

      <div className="grid grid-cols-7 gap-px overflow-hidden rounded-lg border border-line bg-line text-sm">
        {WEEKDAYS.map((d) => (
          <div key={d} className="bg-raised py-1.5 text-center text-xs font-medium text-muted">
            {d}
          </div>
        ))}
        {cells.map((d, i) => {
          const k = d ? keyFor(d) : "";
          const appts = d ? byDay[k] ?? [] : [];
          const isToday = k === todayKey;
          return (
            <div
              key={i}
              className={`min-h-[92px] p-1.5 align-top ${d ? "bg-surface" : "bg-base"} ${
                isToday ? "ring-1 ring-inset ring-accent/40" : ""
              }`}
            >
              {d && (
                <>
                  <div className={`mb-1 text-xs ${isToday ? "font-bold text-accent" : "text-faint"}`}>
                    {d}
                  </div>
                  <div className="space-y-1">
                    {appts.slice(0, 3).map((a) => (
                      <button
                        key={a.id}
                        onClick={() => navigate(`/leads/${a.lead}`)}
                        title={`${a.event_type_display} — ${a.lead_name || a.lead_phone}`}
                        className={`block w-full truncate rounded px-1.5 py-0.5 text-left text-[11px] ${
                          a.status === "cancelled"
                            ? "bg-raised text-faint line-through"
                            : "bg-accent/15 text-accent hover:bg-accent/25"
                        }`}
                      >
                        {formatInTz(a.start_time, a.timezone, { month: undefined, day: undefined })} ·{" "}
                        {a.lead_name || a.lead_phone}
                      </button>
                    ))}
                    {appts.length > 3 && (
                      <div className="px-1 text-[10px] text-faint">+{appts.length - 3} more</div>
                    )}
                  </div>
                </>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
