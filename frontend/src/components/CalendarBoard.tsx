import { ChevronLeft, ChevronRight } from "lucide-react";

import type { CalendarItem, CalendarKind } from "../types";

const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

/** Per-kind chip styling for the month grid. */
const KIND_CHIP: Record<CalendarKind, string> = {
  appointment: "bg-accent/15 text-accent hover:bg-accent/25",
  task: "bg-warning/15 text-warning hover:bg-warning/25",
  timeoff: "bg-danger/15 text-danger hover:bg-danger/25",
  google: "bg-info/15 text-info hover:bg-info/25",
};

export const KIND_LABEL: Record<CalendarKind, string> = {
  appointment: "Appointment",
  task: "Task",
  timeoff: "Day off",
  google: "Google",
};

/** YYYY-MM-DD for an ISO instant in the given IANA tz. */
export function dayKey(iso: string | null | undefined, tz: string): string {
  if (!iso) return "";
  return new Date(iso).toLocaleDateString("en-CA", { timeZone: tz });
}

/** Inclusive list of YYYY-MM-DD keys between two date-string keys. */
function keysBetween(startKey: string, endKey: string): string[] {
  if (!startKey) return [];
  if (!endKey || endKey < startKey) return [startKey];
  const out: string[] = [];
  const d = new Date(startKey + "T00:00:00Z");
  const end = new Date(endKey + "T00:00:00Z");
  let guard = 0;
  while (d <= end && guard < 370) {
    out.push(d.toISOString().slice(0, 10));
    d.setUTCDate(d.getUTCDate() + 1);
    guard++;
  }
  return out;
}

/** The day keys an item occupies (multi-day day-offs / all-day events span). */
export function coveredDayKeys(item: CalendarItem, tz: string): string[] {
  if (!item.start) return [];
  const startKey = dayKey(item.start, tz);
  if (!item.end) return [startKey];
  // All-day end is an exclusive midnight — back off a minute so it lands on the last day.
  const endMs = new Date(item.end).getTime() - (item.all_day ? 60_000 : 0);
  const endKey = dayKey(new Date(endMs).toISOString(), tz);
  return keysBetween(startKey, endKey);
}

function chipTime(item: CalendarItem, tz: string): string {
  if (item.all_day || !item.start) return "";
  return new Date(item.start).toLocaleTimeString(undefined, {
    timeZone: tz,
    hour: "numeric",
    minute: "2-digit",
  });
}

export default function CalendarBoard({
  cursor,
  onShift,
  tz,
  itemsByDay,
  selectedKey,
  onSelectDay,
}: {
  cursor: { y: number; m: number };
  onShift: (delta: number) => void;
  tz: string;
  itemsByDay: Record<string, CalendarItem[]>;
  selectedKey: string | null;
  onSelectDay: (key: string) => void;
}) {
  const first = new Date(cursor.y, cursor.m, 1);
  const startPad = first.getDay();
  const daysInMonth = new Date(cursor.y, cursor.m + 1, 0).getDate();
  const todayKey = new Date().toLocaleDateString("en-CA", { timeZone: tz });

  const cells: (number | null)[] = [
    ...Array(startPad).fill(null),
    ...Array.from({ length: daysInMonth }, (_, i) => i + 1),
  ];
  while (cells.length % 7 !== 0) cells.push(null);

  const monthLabel = first.toLocaleDateString(undefined, { month: "long", year: "numeric" });
  const keyFor = (d: number) =>
    `${cursor.y}-${String(cursor.m + 1).padStart(2, "0")}-${String(d).padStart(2, "0")}`;

  return (
    <div className="card p-4">
      <div className="mb-3 flex items-center justify-between">
        <button className="btn-outline btn-sm" onClick={() => onShift(-1)} aria-label="Previous month">
          <ChevronLeft className="h-4 w-4" />
        </button>
        <h2 className="font-semibold text-ink">{monthLabel}</h2>
        <button className="btn-outline btn-sm" onClick={() => onShift(1)} aria-label="Next month">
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
          const items = d ? itemsByDay[k] ?? [] : [];
          const isToday = k === todayKey;
          const isSelected = k && k === selectedKey;
          const hasOff = items.some((it) => it.kind === "timeoff");
          return (
            <button
              key={i}
              disabled={!d}
              onClick={() => d && onSelectDay(k)}
              className={`min-h-[96px] cursor-pointer p-1.5 text-left align-top transition ${
                !d ? "bg-base" : isSelected ? "bg-accent/10 ring-2 ring-inset ring-accent/50" : "bg-surface hover:bg-raised"
              } ${hasOff && d && !isSelected ? "bg-danger/5" : ""} ${isToday && !isSelected ? "ring-1 ring-inset ring-accent/40" : ""}`}
            >
              {d && (
                <>
                  <div className={`mb-1 text-xs ${isToday ? "font-bold text-accent" : "text-faint"}`}>
                    {d}
                  </div>
                  <div className="space-y-1">
                    {items.slice(0, 3).map((it) => (
                      <div
                        key={it.id}
                        title={`${KIND_LABEL[it.kind]}: ${it.title}`}
                        className={`block w-full truncate rounded px-1.5 py-0.5 text-[11px] ${KIND_CHIP[it.kind]} ${
                          it.status === "done" ? "line-through opacity-60" : ""
                        }`}
                      >
                        {chipTime(it, tz) && <span className="font-medium">{chipTime(it, tz)} </span>}
                        {it.title}
                      </div>
                    ))}
                    {items.length > 3 && (
                      <div className="px-1 text-[10px] text-faint">+{items.length - 3} more</div>
                    )}
                  </div>
                </>
              )}
            </button>
          );
        })}
      </div>

      <div className="mt-3 flex flex-wrap gap-3 text-[11px] text-muted">
        <Legend className="bg-accent" label="Appointment" />
        <Legend className="bg-warning" label="Task" />
        <Legend className="bg-danger" label="Day off" />
        <Legend className="bg-info" label="Google" />
      </div>
    </div>
  );
}

function Legend({ className, label }: { className: string; label: string }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <span className={`inline-block h-2.5 w-2.5 rounded-full ${className}`} />
      {label}
    </span>
  );
}
