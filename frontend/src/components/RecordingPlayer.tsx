import { AlertTriangle, Clock, Download, Loader2, MicOff, Pause, Play, Trash2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import WaveSurfer from "wavesurfer.js";

import { api } from "../api/client";
import { useToast } from "./Toast";

export function fmtDur(seconds: number | null | undefined): string {
  if (seconds == null) return "";
  const m = Math.floor(seconds / 60);
  const s = Math.floor(seconds % 60);
  return `${m}:${s.toString().padStart(2, "0")}`;
}

export interface RecordableCall {
  id: number;
  has_recording: boolean;
  recording_status: string;
  recording_url: string;
  duration_seconds: number | null;
  /** Phase 3 (P3-07). Optional so existing callers (LeadDetail's CallItem) still compile;
   *  the fixed, safe label from CallLog.RecordingError — never exception text. */
  recording_error_message?: string;
}

const SPEEDS = [1, 1.5, 2];

type SeekRef = React.MutableRefObject<((t: number) => void) | null>;

export function RecordingPlayer({ callId, duration, seekRef }: { callId: number; duration?: number | null; seekRef?: SeekRef }) {
  const [loaded, setLoaded] = useState(false);
  const [loading, setLoading] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [rate, setRate] = useState(1);
  const [cur, setCur] = useState(0);
  const [dur, setDur] = useState<number | null>(duration ?? null);
  const containerRef = useRef<HTMLDivElement>(null);
  const wsRef = useRef<WaveSurfer | null>(null);
  const blobUrlRef = useRef<string | null>(null);
  const pendingSeekRef = useRef<number | null>(null);
  const toast = useToast();

  useEffect(() => {
    return () => {
      wsRef.current?.destroy();
      if (blobUrlRef.current) URL.revokeObjectURL(blobUrlRef.current);
    };
  }, []);

  // Expose a seek() so a transcript line can jump the audio (loads the recording first if needed).
  useEffect(() => {
    if (!seekRef) return;
    seekRef.current = (t: number) => {
      const ws = wsRef.current;
      if (ws) { ws.setTime(t); ws.play(); }
      else { pendingSeekRef.current = t; void load(); }
    };
    return () => { if (seekRef) seekRef.current = null; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [seekRef]);

  async function load() {
    if (loaded || loading || !containerRef.current) return;
    setLoading(true);
    try {
      const blob = await api.getCallRecording(callId);
      const url = URL.createObjectURL(blob);
      blobUrlRef.current = url;
      const ws = WaveSurfer.create({
        container: containerRef.current,
        url,
        height: 36,
        waveColor: "rgba(140,140,150,0.45)",
        progressColor: "#3b82f6",
        cursorColor: "#3b82f6",
        barWidth: 2,
        barGap: 1,
        barRadius: 2,
      });
      wsRef.current = ws;
      ws.on("ready", () => {
        setDur(ws.getDuration());
        setLoaded(true);
        if (pendingSeekRef.current != null) {
          ws.setTime(pendingSeekRef.current);
          pendingSeekRef.current = null;
        }
        ws.play();
      });
      ws.on("play", () => setPlaying(true));
      ws.on("pause", () => setPlaying(false));
      ws.on("finish", () => setPlaying(false));
      ws.on("timeupdate", (t: number) => setCur(t));
    } catch {
      toast.error("Couldn’t load the recording");
    } finally {
      setLoading(false);
    }
  }

  function setSpeed(r: number) {
    setRate(r);
    wsRef.current?.setPlaybackRate(r);
  }

  function onKey(e: React.KeyboardEvent) {
    const ws = wsRef.current;
    if (!ws) return;
    if (e.key === " ") { e.preventDefault(); ws.playPause(); }
    else if (e.key === "ArrowLeft") { e.preventDefault(); ws.setTime(Math.max(0, ws.getCurrentTime() - 5)); }
    else if (e.key === "ArrowRight") { e.preventDefault(); ws.setTime(Math.min(ws.getDuration(), ws.getCurrentTime() + 5)); }
  }

  async function download() {
    setDownloading(true);
    try {
      const blob = await api.getCallRecording(callId);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `call-${callId}.mp3`;
      a.click();
      URL.revokeObjectURL(url);
    } catch {
      toast.error("Couldn’t download the recording");
    } finally {
      setDownloading(false);
    }
  }

  return (
    <div
      tabIndex={loaded ? 0 : -1}
      onKeyDown={onKey}
      className="flex items-center gap-2 rounded-lg border border-line bg-raised/40 p-2 outline-none focus-within:ring-1 focus-within:ring-accent/40"
    >
      {loaded ? (
        <button onClick={() => wsRef.current?.playPause()} className="btn-ghost btn-sm shrink-0" title={playing ? "Pause" : "Play"}>
          {playing ? <Pause className="h-4 w-4" /> : <Play className="h-4 w-4" />}
        </button>
      ) : (
        <button onClick={load} disabled={loading} className="btn-primary btn-sm inline-flex shrink-0 items-center gap-1.5">
          {loading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
          {loading ? "Loading…" : "Play"}
        </button>
      )}

      {/* Waveform (click to seek) — always mounted so wavesurfer has a container; hidden until ready. */}
      <div ref={containerRef} className={`min-w-0 flex-1 ${loaded ? "" : "hidden"}`} />
      {!loaded && <span className="flex-1 truncate text-xs text-muted">Recording</span>}

      <span className="shrink-0 px-1 text-xs tabular-nums text-faint">
        {loaded ? `${fmtDur(cur)} / ${fmtDur(dur)}` : fmtDur(dur)}
      </span>

      {loaded && (
        <div className="flex shrink-0 items-center gap-0.5 rounded-md border border-line bg-surface p-0.5" title="Playback speed">
          {SPEEDS.map((r) => (
            <button
              key={r}
              onClick={() => setSpeed(r)}
              className={`rounded px-1.5 py-0.5 text-[11px] tabular-nums transition ${rate === r ? "bg-accent text-white" : "text-muted hover:text-ink"}`}
            >
              {r}×
            </button>
          ))}
        </div>
      )}

      <button
        onClick={download}
        disabled={downloading}
        title="Download recording"
        className="btn-ghost btn-sm inline-flex shrink-0 items-center gap-1.5"
      >
        {downloading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Download className="h-3.5 w-3.5" />}
      </button>
    </div>
  );
}

/** The recording area — ALWAYS renders an explicit state so no call ever looks blank.
 *
 *  Phase 3 (P3-07): expired and deleted used to collapse into the generic "No recording"
 *  ending, which reads as "there never was one". They are now distinct, and the failed state
 *  shows the specific safe reason when the API supplies one. */
export function RecordingBlock({ call, seekRef }: { call: RecordableCall; seekRef?: SeekRef }) {
  // FAILED is checked before has_recording (Phase 3 remediation S17). A row that failed
  // checksum verification, or whose object went missing, could still carry a file — so
  // testing has_recording first rendered a player for audio we had proven was wrong, and
  // the failure branch below was unreachable for exactly the calls it was written for.
  // The backend no longer leaves a file on a failed row; this ordering means the UI is
  // correct for the rows that predate that fix, and stays correct regardless.
  if (call.recording_status === "failed")
    return (
      <div className="flex items-center gap-2 rounded-lg border border-danger/30 bg-danger/5 px-3 py-2 text-xs text-danger">
        <AlertTriangle className="h-3.5 w-3.5" />
        {call.recording_error_message || "Recording failed for this call."}
      </div>
    );
  if (call.has_recording) return <RecordingPlayer callId={call.id} duration={call.duration_seconds} seekRef={seekRef} />;
  if (call.recording_status === "pending")
    return (
      <div className="flex items-center gap-2 rounded-lg border border-line bg-raised/30 px-3 py-2 text-xs text-muted">
        <Loader2 className="h-3.5 w-3.5 animate-spin" /> Recording is processing — it will appear here shortly.
      </div>
    );
  if (call.recording_status === "expired")
    return (
      <div className="flex items-center gap-2 rounded-lg border border-line bg-raised/30 px-3 py-2 text-xs text-muted">
        <Clock className="h-3.5 w-3.5" /> Recording was removed by the retention policy.
      </div>
    );
  if (call.recording_status === "deleted")
    return (
      <div className="flex items-center gap-2 rounded-lg border border-line bg-raised/30 px-3 py-2 text-xs text-muted">
        <Trash2 className="h-3.5 w-3.5" /> Recording was deleted by an operator.
      </div>
    );
  if (call.recording_url)
    return (
      <a href={call.recording_url} target="_blank" rel="noreferrer"
        className="inline-flex items-center gap-1.5 rounded-lg border border-line bg-raised/40 px-3 py-2 text-xs text-accent hover:text-accent-hover">
        <Play className="h-3.5 w-3.5" /> Open recording
      </a>
    );
  return (
    <div className="flex items-center gap-2 rounded-lg border border-dashed border-line px-3 py-2 text-xs text-faint">
      <MicOff className="h-3.5 w-3.5" /> No recording for this call.
    </div>
  );
}
