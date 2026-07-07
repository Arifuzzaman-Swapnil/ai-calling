import { AlertTriangle, Bot, Loader2, Mic, Send, Sparkles, Square } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { api } from "../api/client";
import Spinner from "../components/Spinner";
import { useToast } from "../components/Toast";

interface Turn {
  role: "user" | "agent";
  text: string;
}

const SERVICES: [string, string][] = [
  ["buying", "Buying a home"],
  ["selling", "Selling a home"],
  ["rental", "Renting"],
  ["investor", "Investing"],
  ["mortgage", "Mortgage"],
  ["insurance", "Insurance"],
  ["foreclosure", "Foreclosure"],
  ["career", "Career"],
  ["general", "General inquiry"],
];

// Web Speech API is non-standard in TS libs — access via window with loose typing.
type SpeechRecognition = {
  lang: string;
  interimResults: boolean;
  continuous: boolean;
  onresult: (e: { results: { [i: number]: { [j: number]: { transcript: string } } } }) => void;
  onend: () => void;
  onerror: () => void;
  start: () => void;
  stop: () => void;
};
function getRecognizer(): SpeechRecognition | null {
  const w = window as unknown as { webkitSpeechRecognition?: new () => SpeechRecognition; SpeechRecognition?: new () => SpeechRecognition };
  const Ctor = w.SpeechRecognition || w.webkitSpeechRecognition;
  return Ctor ? new Ctor() : null;
}

export default function TestAgent() {
  const toast = useToast();
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [name, setName] = useState("");
  const [service, setService] = useState("buying");
  const [phone, setPhone] = useState("");
  const [email, setEmail] = useState("");
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [voiceOn, setVoiceOn] = useState(false);
  const [listening, setListening] = useState(false);
  const recRef = useRef<SpeechRecognition | null>(null);
  const voiceOnRef = useRef(false);
  const voiceSupported = !!getRecognizer() && "speechSynthesis" in window;

  // Keep a ref in sync so async callbacks (TTS onend, recognizer) read the latest value.
  useEffect(() => { voiceOnRef.current = voiceOn; }, [voiceOn]);

  // Chrome loads TTS voices asynchronously — warm them up so the first utterance speaks.
  useEffect(() => {
    if (!("speechSynthesis" in window)) return;
    const warm = () => window.speechSynthesis.getVoices();
    warm();
    window.speechSynthesis.addEventListener?.("voiceschanged", warm);
    return () => window.speechSynthesis.removeEventListener?.("voiceschanged", warm);
  }, []);

  function speak(text: string, onDone?: () => void) {
    if (!voiceOnRef.current || !("speechSynthesis" in window)) {
      onDone?.();
      return;
    }
    const synth = window.speechSynthesis;
    synth.cancel(); // clear any stuck/queued utterance (a known Chrome bug)
    const u = new SpeechSynthesisUtterance(text);
    const v = synth.getVoices().find((vc) => vc.lang?.toLowerCase().startsWith("en"));
    if (v) u.voice = v;
    u.rate = 1;
    u.onend = () => onDone?.();
    u.onerror = () => onDone?.();
    synth.speak(u);
    // Chrome sometimes starts in a paused state — nudge it.
    setTimeout(() => { if (synth.paused) synth.resume(); }, 120);
  }

  function listen() {
    const rec = getRecognizer();
    if (!rec) return;
    rec.lang = "en-US";
    rec.interimResults = false;
    rec.continuous = false;
    rec.onresult = (e) => { send(e.results[0][0].transcript); };
    rec.onend = () => setListening(false);
    rec.onerror = () => setListening(false);
    recRef.current = rec;
    setListening(true);
    try { rec.start(); } catch { /* already running */ }
  }
  function stopListening() {
    try { recRef.current?.stop(); } catch { /* noop */ }
    setListening(false);
  }
  // Hands-free loop: once the agent finishes speaking, listen again (voice-to-voice).
  const afterAgentSpoke = () => { if (voiceOnRef.current) listen(); };

  async function start() {
    setBusy(true);
    try {
      const r = await api.testStart({ name, service_interest: service, phone, email });
      setSessionId(r.session_id);
      setTurns([{ role: "agent", text: r.greeting }]);
      speak(r.greeting, afterAgentSpoke);
    } catch (e: unknown) {
      const msg = (e as { response?: { data?: { error?: string } } })?.response?.data?.error ?? "Couldn’t start the session";
      toast.error(msg);
    } finally {
      setBusy(false);
    }
  }

  async function send(text: string) {
    if (!sessionId || !text.trim()) return;
    setTurns((t) => [...t, { role: "user", text }]);
    setDraft("");
    setBusy(true);
    try {
      const r = await api.testTurn(sessionId, text);
      setTurns((t) => [...t, { role: "agent", text: r.reply }]);
      speak(r.reply, afterAgentSpoke);
    } catch (e: unknown) {
      const msg = (e as { response?: { data?: { error?: string } } })?.response?.data?.error ?? "Agent error";
      setTurns((t) => [...t, { role: "agent", text: `__error__${msg}` }]);
    } finally {
      setBusy(false);
    }
  }

  async function end() {
    if (sessionId) await api.testEnd(sessionId);
    if ("speechSynthesis" in window) window.speechSynthesis.cancel();
    setSessionId(null);
    setTurns([]);
    stopListening();
    toast.info("Session ended");
  }

  return (
    <div className="mx-auto max-w-2xl">
      <div className="card flex h-[70vh] flex-col p-0">
        <div className="flex items-center justify-between border-b border-line px-5 py-3">
          <div className="flex items-center gap-3">
            <span className="grid h-9 w-9 place-items-center rounded-lg border border-line bg-raised text-accent">
              <Sparkles className="h-4.5 w-4.5" />
            </span>
            <div>
              <h2 className="section-title">Test your agent</h2>
              <p className="text-xs text-faint">Talk or type — no real phone call; test data is tagged.</p>
            </div>
          </div>
          {sessionId && (
            <button className="btn-ghost btn-sm" onClick={end}>
              End session
            </button>
          )}
        </div>

        {!sessionId ? (
          <div className="flex flex-1 flex-col items-center justify-center gap-4 px-6">
            <p className="max-w-sm text-center text-sm text-muted">
              Simulate a caller, then start a conversation with your agent. A test lead/booking
              may be created (tagged <span className="kbd">test</span>) — no real texts or emails are sent.
            </p>
            <div className="grid w-full max-w-sm gap-3">
              <div>
                <label className="label" htmlFor="ta-name">Caller name</label>
                <input id="ta-name" className="input" placeholder="Jane Doe" value={name} onChange={(e) => setName(e.target.value)} />
              </div>
              <div>
                <label className="label" htmlFor="ta-service">Service interest</label>
                <select id="ta-service" className="select" value={service} onChange={(e) => setService(e.target.value)}>
                  {SERVICES.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
                </select>
              </div>
              <div>
                <label className="label" htmlFor="ta-phone">Caller phone (optional)</label>
                <input id="ta-phone" className="input" placeholder="+1 555 0100" value={phone} onChange={(e) => setPhone(e.target.value)} />
              </div>
              <div>
                <label className="label" htmlFor="ta-email">Caller email (optional)</label>
                <input id="ta-email" className="input" placeholder="jane@example.com" value={email} onChange={(e) => setEmail(e.target.value)} />
              </div>
              <label className="flex items-center gap-2 text-sm text-muted">
                <input type="checkbox" checked={voiceOn} disabled={!voiceSupported} onChange={(e) => setVoiceOn(e.target.checked)} />
                Voice-to-voice (hands-free: agent speaks, then listens){!voiceSupported && " — needs Chrome"}
              </label>
              <button className="btn-primary" disabled={busy} onClick={start}>
                {busy ? <><Loader2 className="h-4 w-4 animate-spin" /> Starting…</> : "Start conversation"}
              </button>
            </div>
          </div>
        ) : (
          <>
            <div className="flex-1 space-y-3 overflow-y-auto px-5 py-4">
              {turns.map((t, i) => {
                const isError = t.role === "agent" && t.text.startsWith("__error__");
                const body = isError ? t.text.slice("__error__".length) : t.text;
                return (
                  <div key={i} className={`flex ${t.role === "user" ? "justify-end" : "justify-start"}`}>
                    <div className="flex max-w-[80%] items-start gap-2">
                      {t.role === "agent" && (
                        <span className="mt-0.5 grid h-7 w-7 shrink-0 place-items-center rounded-full border border-line bg-raised text-accent">
                          <Bot className="h-4 w-4" />
                        </span>
                      )}
                      <div
                        className={`rounded-2xl px-4 py-2 text-sm ${
                          t.role === "user"
                            ? "border border-accent/30 bg-accent/15 text-ink"
                            : isError
                              ? "border border-danger/30 bg-danger/10 text-ink"
                              : "border border-line bg-raised text-ink"
                        }`}
                      >
                        {isError ? (
                          <span className="flex items-center gap-1.5">
                            <AlertTriangle className="h-4 w-4 shrink-0 text-danger" />
                            {body}
                          </span>
                        ) : (
                          body
                        )}
                      </div>
                    </div>
                  </div>
                );
              })}
              {busy && (
                <div className="flex items-center gap-2 text-xs text-faint">
                  <Spinner label="agent is thinking…" />
                </div>
              )}
            </div>
            <div className="flex items-center gap-2 border-t border-line px-4 py-3">
              {voiceOn && voiceSupported && (
                <button
                  className={`btn-outline btn-sm shrink-0 ${listening ? "animate-pulse text-accent ring-2 ring-accent" : ""}`}
                  onClick={listening ? stopListening : listen}
                  aria-label={listening ? "Stop listening" : "Speak"}
                >
                  {listening ? <Square className="h-4 w-4" /> : <Mic className="h-4 w-4" />}
                  {listening ? "Listening…" : "Speak"}
                </button>
              )}
              <input
                className="input"
                placeholder="Type a message…"
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && send(draft)}
              />
              <button className="btn-primary shrink-0" disabled={busy || !draft.trim()} onClick={() => send(draft)}>
                <Send className="h-4 w-4" /> Send
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
