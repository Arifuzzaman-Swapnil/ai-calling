import { AlertTriangle, Download, Loader2, MicOff, Play } from "lucide-react";
import { useEffect, useRef, useState } from "react";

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
}

const SPEEDS = [1, 1.5, 2];

export function RecordingPlayer({ callId, duration }: { callId: number; duration?: number | null }) {
  const [src, setSrc] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [rate, setRate] = useState(1);
  const audioRef = useRef<HTMLAudioElement>(null);
  const toast = useToast();

  useEffect(() => {
    return () => { if (src) URL.revokeObjectURL(src); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [src]);

  function setSpeed(r: number) {
    setRate(r);
    if (audioRef.current) audioRef.current.playbackRate = r;
  }

  // Keyboard review shortcuts (when focused): space = play/pause, ←/→ = seek ±5s.
  function onKey(e: React.KeyboardEvent) {
    const a = audioRef.current;
    if (!a) return;
    if (e.key === " ") { e.preventDefault(); a.paused ? a.play() : a.pause(); }
    else if (e.key === "ArrowLeft") { e.preventDefault(); a.currentTime = Math.max(0, a.currentTime - 5); }
    else if (e.key === "ArrowRight") { e.preventDefault(); a.currentTime = Math.min(a.duration || 1e9, a.currentTime + 5); }
  }

  async function load() {
    if (src) return;
    setLoading(true);
    try {
      const blob = await api.getCallRecording(callId);
      setSrc(URL.createObjectURL(blob));
    } catch {
      toast.error("Couldn’t load the recording");
    } finally {
      setLoading(false);
    }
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
      tabIndex={src ? 0 : -1}
      onKeyDown={onKey}
      className="flex flex-wrap items-center gap-2 rounded-lg border border-line bg-raised/40 p-2 outline-none focus-within:ring-1 focus-within:ring-accent/40"
    >
      {src ? (
        <audio ref={audioRef} className="h-9 min-w-0 flex-1" controls autoPlay src={src} />
      ) : (
        <button onClick={load} disabled={loading} className="btn-primary btn-sm inline-flex items-center gap-1.5">
          {loading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
          {loading ? "Loading…" : "Play recording"}
        </button>
      )}
      {src && (
        <div className="flex items-center gap-0.5 rounded-md border border-line bg-surface p-0.5" title="Playback speed">
          {SPEEDS.map((r) => (
            <button
              key={r}
              onClick={() => setSpeed(r)}
              className={`rounded px-1.5 py-0.5 text-[11px] tabular-nums transition ${
                rate === r ? "bg-accent text-white" : "text-muted hover:text-ink"}`}
            >
              {r}×
            </button>
          ))}
        </div>
      )}
      {duration != null && <span className="px-1 text-xs tabular-nums text-faint">{fmtDur(duration)}</span>}
      <button
        onClick={download}
        disabled={downloading}
        title="Download recording"
        className="btn-ghost btn-sm inline-flex items-center gap-1.5"
      >
        {downloading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Download className="h-3.5 w-3.5" />}
        <span className="hidden sm:inline">Download</span>
      </button>
    </div>
  );
}

/** The recording area — ALWAYS renders an explicit state so no call ever looks blank. */
export function RecordingBlock({ call }: { call: RecordableCall }) {
  if (call.has_recording) return <RecordingPlayer callId={call.id} duration={call.duration_seconds} />;
  if (call.recording_status === "pending")
    return (
      <div className="flex items-center gap-2 rounded-lg border border-line bg-raised/30 px-3 py-2 text-xs text-muted">
        <Loader2 className="h-3.5 w-3.5 animate-spin" /> Recording is processing — it will appear here shortly.
      </div>
    );
  if (call.recording_status === "failed")
    return (
      <div className="flex items-center gap-2 rounded-lg border border-danger/30 bg-danger/5 px-3 py-2 text-xs text-danger">
        <AlertTriangle className="h-3.5 w-3.5" /> Recording failed for this call.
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
