import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowUpRight,
  CalendarDays,
  Check,
  Palmtree,
  Pencil,
  Plus,
  RefreshCw,
  Trash2,
  X,
} from "lucide-react";
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { api } from "../api/client";
import CalendarBoard, { coveredDayKeys, dayKey, KIND_LABEL } from "../components/CalendarBoard";
import EmptyState from "../components/EmptyState";
import ErrorState from "../components/ErrorState";
import Spinner from "../components/Spinner";
import { useToast } from "../components/Toast";
import type { CalendarItem, GoogleStatus, Task } from "../types";

const DEFAULT_TZ = "America/New_York";

// ── small date helpers (work on YYYY-MM-DD strings) ──
const pad = (n: number) => String(n).padStart(2, "0");
const isoDate = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
function addDaysStr(dateStr: string, n: number): string {
  const d = new Date(dateStr + "T00:00:00Z");
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}

export default function Calendar() {
  const qc = useQueryClient();
  const toast = useToast();
  const [params, setParams] = useSearchParams();
  const [cursor, setCursor] = useState(() => {
    const n = new Date();
    return { y: n.getFullYear(), m: n.getMonth() };
  });
  const todayKey = new Date().toLocaleDateString("en-CA", { timeZone: DEFAULT_TZ });
  const [selectedKey, setSelectedKey] = useState<string>(todayKey);
  const [taskModal, setTaskModal] = useState<{ task: Task | null; date?: string; startIso?: string } | null>(null);
  const [offModalDate, setOffModalDate] = useState<string | null>(null);

  // Range covering the visible month (+/- a week of overflow days).
  const range = useMemo(() => {
    const start = isoDate(new Date(cursor.y, cursor.m, -7));
    const end = isoDate(new Date(cursor.y, cursor.m + 1, 7));
    return { start, end };
  }, [cursor]);

  const feed = useQuery({
    queryKey: ["calendar", range.start, range.end],
    queryFn: () => api.getCalendar(range.start, range.end),
  });
  const gstatus = useQuery({ queryKey: ["google-status"], queryFn: api.googleStatus });
  const avail = useQuery({
    queryKey: ["availability", "calendar"],
    queryFn: () => api.getAvailability({ days: 21, limit: 60 }),
  });

  const tz = feed.data?.timezone || DEFAULT_TZ;

  // Bucket items by day (multi-day day-offs span multiple cells).
  const itemsByDay = useMemo(() => {
    const map: Record<string, CalendarItem[]> = {};
    for (const it of feed.data?.items ?? []) {
      for (const k of coveredDayKeys(it, tz)) (map[k] ??= []).push(it);
    }
    const rank: Record<string, number> = { timeoff: 0, google: 1, appointment: 2, task: 3 };
    for (const k of Object.keys(map)) {
      map[k].sort((a, b) => {
        if (a.all_day !== b.all_day) return a.all_day ? -1 : 1;
        if (a.start && b.start && a.start !== b.start) return a.start < b.start ? -1 : 1;
        return (rank[a.kind] ?? 9) - (rank[b.kind] ?? 9);
      });
    }
    return map;
  }, [feed.data, tz]);

  const undatedTasks = useMemo(
    () => (feed.data?.items ?? []).filter((it) => it.kind === "task" && !it.start),
    [feed.data],
  );

  const selectedItems = (itemsByDay[selectedKey] ?? []).filter((it) => it.start);
  const openSlots = (avail.data?.slots ?? []).filter((s) => dayKey(s, tz) === selectedKey);

  // OAuth callback result (?google=connected|error).
  useEffect(() => {
    const g = params.get("google");
    if (!g) return;
    if (g === "connected") {
      toast.success("Google Calendar connected — your events were imported.");
    } else {
      toast.error("Couldn't connect Google Calendar. Please try again.");
    }
    qc.invalidateQueries({ queryKey: ["google-status"] });
    qc.invalidateQueries({ queryKey: ["calendar"] });
    params.delete("google");
    setParams(params, { replace: true });
  }, [params, qc, setParams, toast]);

  const shift = (delta: number) => {
    const m = cursor.m + delta;
    setCursor({ y: cursor.y + Math.floor(m / 12), m: ((m % 12) + 12) % 12 });
  };

  const refreshAll = () => {
    qc.invalidateQueries({ queryKey: ["calendar"] });
    qc.invalidateQueries({ queryKey: ["availability"] });
  };

  const delTask = useMutation({
    mutationFn: (id: number) => api.deleteTask(id),
    onSuccess: () => {
      refreshAll();
      toast.success("Task deleted.");
    },
    onError: () => toast.error("Couldn't delete the task."),
  });
  const toggleTask = useMutation({
    mutationFn: (it: CalendarItem) => api.updateTask(it.ref_id, { is_done: it.status !== "done" }),
    onSuccess: () => {
      refreshAll();
      toast.success("Task updated.");
    },
    onError: () => toast.error("Couldn't update the task."),
  });
  const delOff = useMutation({
    mutationFn: (id: number) => api.deleteTimeOff(id),
    onSuccess: () => {
      refreshAll();
      toast.success("Day off removed.");
    },
    onError: () => toast.error("Couldn't remove the day off."),
  });

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-ink">Calendar</h1>
          <p className="text-sm text-muted">
            Appointments, tasks, day-offs and imported Google events — all in one place.
          </p>
        </div>
        <div className="flex gap-2">
          <button className="btn-outline" onClick={() => setTaskModal({ task: null, date: selectedKey })}>
            <Plus className="h-4 w-4" /> Task
          </button>
          <button className="btn-outline" onClick={() => setOffModalDate(selectedKey)}>
            <Palmtree className="h-4 w-4" /> Day off
          </button>
        </div>
      </div>

      <div className="grid gap-4 lg:grid-cols-3">
        <div className="lg:col-span-2">
          {feed.isLoading ? (
            <div className="card p-10">
              <Spinner />
            </div>
          ) : feed.isError ? (
            <ErrorState
              title="Couldn't load the calendar."
              onRetry={() => feed.refetch()}
            />
          ) : (
            <CalendarBoard
              cursor={cursor}
              onShift={shift}
              tz={tz}
              itemsByDay={itemsByDay}
              selectedKey={selectedKey}
              onSelectDay={setSelectedKey}
            />
          )}
        </div>

        <div className="space-y-4">
          <GoogleCard
            status={gstatus.data}
            loading={gstatus.isLoading}
            onChanged={() => {
              qc.invalidateQueries({ queryKey: ["google-status"] });
              qc.invalidateQueries({ queryKey: ["calendar"] });
            }}
            toast={toast}
          />

          {/* Selected-day detail */}
          <div className="card p-4">
            <div className="mb-3 flex items-center justify-between">
              <h3 className="font-semibold text-ink">{prettyDay(selectedKey)}</h3>
              <span className="text-xs text-faint">{selectedItems.length} item(s)</span>
            </div>

            {selectedItems.length === 0 ? (
              <p className="text-sm text-muted">Nothing scheduled.</p>
            ) : (
              <ul className="space-y-2">
                {selectedItems.map((it) => (
                  <li key={it.id} className="flex items-start gap-2 rounded-lg border border-line bg-raised p-2 text-sm">
                    <span className={`mt-0.5 inline-block h-2.5 w-2.5 shrink-0 rounded-full ${dotFor(it.kind)}`} />
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2">
                        <span className={`truncate font-medium text-ink ${it.status === "done" ? "line-through text-faint" : ""}`}>
                          {it.title}
                        </span>
                        <span className="shrink-0 text-[10px] uppercase tracking-wide text-faint">
                          {KIND_LABEL[it.kind]}
                        </span>
                      </div>
                      <div className="text-xs text-muted">
                        {it.all_day ? "All day" : timeLabel(it, tz)}
                        {it.subtitle ? ` · ${it.subtitle}` : ""}
                      </div>
                    </div>
                    <RowActions
                      item={it}
                      onEdit={() =>
                        it.kind === "task" &&
                        setTaskModal({ task: taskFromItem(it), date: selectedKey })
                      }
                      onToggle={() => it.kind === "task" && toggleTask.mutate(it)}
                      onDelete={() => {
                        if (it.kind === "task") delTask.mutate(it.ref_id);
                        else if (it.kind === "timeoff") delOff.mutate(it.ref_id);
                      }}
                    />
                  </li>
                ))}
              </ul>
            )}

            {/* Open booking slots for this day */}
            <div className="mt-4 border-t border-line pt-3">
              <div className="mb-2 flex items-center justify-between">
                <h4 className="text-xs font-semibold uppercase tracking-wide text-faint">Open slots</h4>
                {avail.isLoading && <span className="text-xs text-faint">…</span>}
              </div>
              {openSlots.length === 0 ? (
                <p className="text-xs text-muted">
                  No open slots (closed, fully booked, or a day off).
                </p>
              ) : (
                <div className="flex flex-wrap gap-1.5">
                  {openSlots.slice(0, 12).map((s) => (
                    <button
                      key={s}
                      title="Add a task at this time"
                      onClick={() => setTaskModal({ task: null, date: selectedKey, startIso: s })}
                      className="rounded-md bg-accent/15 px-2 py-1 text-xs font-medium text-accent hover:bg-accent/25"
                    >
                      {new Date(s).toLocaleTimeString(undefined, { timeZone: tz, hour: "numeric", minute: "2-digit" })}
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>

          {undatedTasks.length > 0 && (
            <div className="card p-4">
              <h3 className="mb-2 font-semibold text-ink">Backlog (undated)</h3>
              <ul className="space-y-1.5">
                {undatedTasks.map((it) => (
                  <li key={it.id} className="flex items-center justify-between gap-2 text-sm">
                    <button
                      className={`truncate text-left text-muted hover:text-ink ${it.status === "done" ? "line-through text-faint" : ""}`}
                      onClick={() => setTaskModal({ task: taskFromItem(it) })}
                    >
                      {it.title}
                    </button>
                    <button
                      className="text-faint transition hover:text-danger"
                      title="Delete"
                      onClick={() => delTask.mutate(it.ref_id)}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </div>

      {taskModal && (
        <TaskModal
          initial={taskModal.task}
          defaultDate={taskModal.date}
          defaultStartIso={taskModal.startIso}
          tz={tz}
          onClose={() => setTaskModal(null)}
          onSaved={() => {
            setTaskModal(null);
            refreshAll();
          }}
        />
      )}
      {offModalDate !== null && (
        <TimeOffModal
          defaultDate={offModalDate}
          onClose={() => setOffModalDate(null)}
          onSaved={() => {
            setOffModalDate(null);
            refreshAll();
          }}
        />
      )}
    </div>
  );
}

// ── helpers ──

function prettyDay(key: string): string {
  if (!key) return "";
  return new Date(key + "T12:00:00").toLocaleDateString(undefined, {
    weekday: "long",
    month: "short",
    day: "numeric",
  });
}

function dotFor(kind: string): string {
  return (
    { appointment: "bg-accent", task: "bg-warning", timeoff: "bg-danger", google: "bg-info" }[
      kind
    ] ?? "bg-faint"
  );
}

function timeLabel(it: CalendarItem, tz: string): string {
  if (!it.start) return "";
  const f = (iso: string) =>
    new Date(iso).toLocaleTimeString(undefined, { timeZone: tz, hour: "numeric", minute: "2-digit" });
  return it.end ? `${f(it.start)} – ${f(it.end)}` : f(it.start);
}

function taskFromItem(it: CalendarItem): Task {
  return {
    id: it.ref_id,
    title: it.title,
    notes: it.subtitle ?? "",
    start: it.start,
    end: it.end,
    all_day: it.all_day,
    is_done: it.status === "done",
    color: it.color ?? "",
    created_at: "",
    updated_at: "",
  };
}

function RowActions({
  item,
  onEdit,
  onToggle,
  onDelete,
}: {
  item: CalendarItem;
  onEdit: () => void;
  onToggle: () => void;
  onDelete: () => void;
}) {
  if (item.kind === "appointment") {
    return item.lead ? (
      <Link to={`/leads/${item.lead}`} className="link shrink-0 text-xs">
        View lead
      </Link>
    ) : null;
  }
  if (item.kind === "google") {
    return item.url ? (
      <a
        href={item.url}
        target="_blank"
        rel="noreferrer"
        className="inline-flex shrink-0 items-center gap-1 text-xs text-info transition hover:text-info/80"
      >
        Open <ArrowUpRight className="h-3 w-3" />
      </a>
    ) : null;
  }
  return (
    <div className="flex shrink-0 items-center gap-1">
      {item.kind === "task" && (
        <>
          <button className="rounded p-1 text-faint transition hover:bg-raised hover:text-success" title="Toggle done" onClick={onToggle}>
            <Check className="h-3.5 w-3.5" />
          </button>
          <button className="rounded p-1 text-faint transition hover:bg-raised hover:text-accent" title="Edit" onClick={onEdit}>
            <Pencil className="h-3.5 w-3.5" />
          </button>
        </>
      )}
      <button className="rounded p-1 text-faint transition hover:bg-raised hover:text-danger" title="Delete" onClick={onDelete}>
        <Trash2 className="h-3.5 w-3.5" />
      </button>
    </div>
  );
}

// ── Google integration card ──

function GoogleCard({
  status,
  loading,
  onChanged,
  toast,
}: {
  status: GoogleStatus | undefined;
  loading: boolean;
  onChanged: () => void;
  toast: ReturnType<typeof useToast>;
}) {
  const [busy, setBusy] = useState(false);

  const connect = async () => {
    setBusy(true);
    try {
      const { auth_url } = await api.googleConnect();
      window.location.assign(auth_url);
    } catch {
      toast.error("Could not start Google connection.");
      setBusy(false);
    }
  };
  const sync = async () => {
    setBusy(true);
    try {
      const r = await api.googleSync();
      toast.success(`Imported ${r.imported} Google event(s).`);
      onChanged();
    } catch {
      toast.error("Google sync failed. Try reconnecting.");
    } finally {
      setBusy(false);
    }
  };
  const disconnect = async () => {
    setBusy(true);
    try {
      await api.googleDisconnect();
      toast.info("Google Calendar disconnected.");
      onChanged();
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="card p-4">
      <div className="mb-3 flex items-center gap-2">
        <span className="grid h-8 w-8 place-items-center rounded-lg border border-line bg-raised text-muted">
          <CalendarDays className="h-4 w-4" />
        </span>
        <h3 className="section-title">Google Calendar</h3>
      </div>

      {loading ? (
        <p className="text-sm text-faint">Loading…</p>
      ) : !status?.configured ? (
        <p className="text-sm text-muted">
          Not configured yet. Paste your Google OAuth credentials in Settings → Google Calendar.
        </p>
      ) : status.connected ? (
        <div className="space-y-2 text-sm">
          <p className="text-muted">
            Connected as <span className="font-medium text-ink">{status.email || "Google account"}</span>
          </p>
          <p className="text-xs text-faint">
            {status.event_count} event(s) imported
            {status.last_synced
              ? ` · synced ${new Date(status.last_synced).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}`
              : ""}
          </p>
          {status.last_error && (
            <p className="inline-flex items-center gap-1 text-xs text-danger">
              <AlertTriangle className="h-3 w-3" /> {status.last_error}
            </p>
          )}
          <div className="flex gap-2 pt-1">
            <button className="btn-outline btn-sm" disabled={busy} onClick={sync}>
              <RefreshCw className={`h-3.5 w-3.5 ${busy ? "animate-spin" : ""}`} /> Sync now
            </button>
            <button className="btn-danger btn-sm" disabled={busy} onClick={disconnect}>
              Disconnect
            </button>
          </div>
        </div>
      ) : (
        <div className="space-y-2">
          <p className="text-sm text-muted">
            Two-way sync: import your events and push bookings with Google Meet links.
          </p>
          <button className="btn-primary btn-sm" disabled={busy} onClick={connect}>
            {busy ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <CalendarDays className="h-3.5 w-3.5" />}
            Connect Google account
          </button>
        </div>
      )}
    </div>
  );
}

// ── Task modal ──

function TaskModal({
  initial,
  defaultDate,
  defaultStartIso,
  tz,
  onClose,
  onSaved,
}: {
  initial: Task | null;
  defaultDate?: string;
  defaultStartIso?: string;
  tz: string;
  onClose: () => void;
  onSaved: () => void;
}) {
  const localDate = (iso: string | null | undefined) => (iso ? dayKey(iso, tz) : "");
  const localTime = (iso: string | null | undefined) =>
    iso
      ? new Date(iso).toLocaleTimeString("en-GB", { timeZone: tz, hour: "2-digit", minute: "2-digit" })
      : "";

  const [title, setTitle] = useState(initial?.title ?? "");
  const [notes, setNotes] = useState(initial?.notes ?? "");
  const [allDay, setAllDay] = useState(initial?.all_day ?? false);
  const [date, setDate] = useState(localDate(initial?.start) || defaultDate || "");
  const [startTime, setStartTime] = useState(
    localTime(initial?.start) || (defaultStartIso ? localTime(defaultStartIso) : ""),
  );
  const [endTime, setEndTime] = useState(localTime(initial?.end));
  const [isDone, setIsDone] = useState(initial?.is_done ?? false);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const save = async () => {
    if (!title.trim()) {
      setErr("Title is required.");
      return;
    }
    let start: string | null = null;
    let end: string | null = null;
    if (date) {
      if (allDay) {
        start = `${date}T00:00:00`;
        end = `${date}T23:59:59`;
      } else {
        start = `${date}T${startTime || "09:00"}:00`;
        end = endTime ? `${date}T${endTime}:00` : null;
      }
    }
    const payload = { title: title.trim(), notes, all_day: allDay, is_done: isDone, start, end };
    setBusy(true);
    try {
      if (initial) await api.updateTask(initial.id, payload);
      else await api.createTask(payload);
      onSaved();
    } catch {
      setErr("Could not save the task.");
      setBusy(false);
    }
  };

  return (
    <ModalShell title={initial ? "Edit task" : "New task"} onClose={onClose}>
      <label className="label">Title</label>
      <input className="input" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Follow up with…" autoFocus />

      <div className="mt-3 grid grid-cols-2 gap-3">
        <div>
          <label className="label">Date</label>
          <input type="date" className="input" value={date} onChange={(e) => setDate(e.target.value)} />
        </div>
        <div className="flex items-end pb-2">
          <label className="flex items-center gap-2 text-sm text-muted">
            <input type="checkbox" checked={allDay} onChange={(e) => setAllDay(e.target.checked)} />
            All day
          </label>
        </div>
      </div>

      {date && !allDay && (
        <div className="mt-3 grid grid-cols-2 gap-3">
          <div>
            <label className="label">Start</label>
            <input type="time" className="input" value={startTime} onChange={(e) => setStartTime(e.target.value)} />
          </div>
          <div>
            <label className="label">End (optional)</label>
            <input type="time" className="input" value={endTime} onChange={(e) => setEndTime(e.target.value)} />
          </div>
        </div>
      )}

      <label className="label mt-3">Notes</label>
      <textarea className="input min-h-[70px]" value={notes} onChange={(e) => setNotes(e.target.value)} />

      {initial && (
        <label className="mt-3 flex items-center gap-2 text-sm text-muted">
          <input type="checkbox" checked={isDone} onChange={(e) => setIsDone(e.target.checked)} />
          Done
        </label>
      )}

      {err && <p className="field-error">{err}</p>}

      <div className="mt-4 flex justify-end gap-2">
        <button className="btn-outline" onClick={onClose}>Cancel</button>
        <button className="btn-primary" disabled={busy} onClick={save}>{busy ? "Saving…" : "Save"}</button>
      </div>
      {!date && <p className="mt-2 text-xs text-faint">Tip: leave the date empty to keep this as an undated backlog task.</p>}
    </ModalShell>
  );
}

// ── Day-off modal ──

function TimeOffModal({
  defaultDate,
  onClose,
  onSaved,
}: {
  defaultDate: string;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [reason, setReason] = useState("");
  const [startDate, setStartDate] = useState(defaultDate || "");
  const [endDate, setEndDate] = useState(defaultDate || "");
  const [allDay, setAllDay] = useState(true);
  const [startTime, setStartTime] = useState("09:00");
  const [endTime, setEndTime] = useState("17:00");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const save = async () => {
    if (!startDate || !endDate) {
      setErr("Pick a start and end date.");
      return;
    }
    if (endDate < startDate) {
      setErr("End date can’t be before the start date.");
      return;
    }
    let start: string;
    let end: string;
    if (allDay) {
      start = `${startDate}T00:00:00`;
      end = `${addDaysStr(endDate, 1)}T00:00:00`; // exclusive: covers the whole end day
    } else {
      start = `${startDate}T${startTime}:00`;
      end = `${endDate}T${endTime}:00`;
    }
    setBusy(true);
    try {
      await api.createTimeOff({ reason: reason.trim() || "Day off", start, end, all_day: allDay });
      onSaved();
    } catch {
      setErr("Could not save the day off.");
      setBusy(false);
    }
  };

  return (
    <ModalShell title="Add day off" onClose={onClose}>
      <p className="mb-3 text-xs text-muted">
        Blocks new bookings during this window — the AI agent won’t schedule appointments over it.
      </p>
      <label className="label">Reason</label>
      <input className="input" value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Vacation, trip, personal…" autoFocus />

      <div className="mt-3 grid grid-cols-2 gap-3">
        <div>
          <label className="label">From</label>
          <input type="date" className="input" value={startDate} onChange={(e) => setStartDate(e.target.value)} />
        </div>
        <div>
          <label className="label">To</label>
          <input type="date" className="input" value={endDate} onChange={(e) => setEndDate(e.target.value)} />
        </div>
      </div>

      <label className="mt-3 flex items-center gap-2 text-sm text-muted">
        <input type="checkbox" checked={allDay} onChange={(e) => setAllDay(e.target.checked)} />
        All day (full days off)
      </label>

      {!allDay && (
        <div className="mt-3 grid grid-cols-2 gap-3">
          <div>
            <label className="label">Start time</label>
            <input type="time" className="input" value={startTime} onChange={(e) => setStartTime(e.target.value)} />
          </div>
          <div>
            <label className="label">End time</label>
            <input type="time" className="input" value={endTime} onChange={(e) => setEndTime(e.target.value)} />
          </div>
        </div>
      )}

      {err && <p className="field-error">{err}</p>}

      <div className="mt-4 flex justify-end gap-2">
        <button className="btn-outline" onClick={onClose}>Cancel</button>
        <button className="btn-primary" disabled={busy} onClick={save}>{busy ? "Saving…" : "Save day off"}</button>
      </div>
    </ModalShell>
  );
}

function ModalShell({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-panel max-w-md p-5" onClick={(e) => e.stopPropagation()}>
        <div className="mb-4 flex items-center justify-between">
          <h2 className="text-base font-semibold text-ink">{title}</h2>
          <button className="text-faint transition hover:text-ink" onClick={onClose} aria-label="Close">
            <X className="h-4 w-4" />
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}
