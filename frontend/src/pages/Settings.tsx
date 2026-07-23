import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Bot,
  BookOpen,
  CalendarDays,
  Check,
  Link2,
  Loader2,
  Mic,
  Phone,
  Play,
  Plus,
  RefreshCw,
  Table2,
  Trash2,
  Upload,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { api, type AgentSettings, type TelephonyInput, type VoiceOption } from "../api/client";
import Spinner from "../components/Spinner";
import { useToast } from "../components/Toast";
import { timeAgo } from "../lib/format";

export default function Settings() {
  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <AgentCard />
      <KnowledgeCard />
      <GoogleCalendarCard />
      <GoogleSheetsCard />
      <TelephonyCard />
    </div>
  );
}

/* ── Knowledge base: website URLs + PDF/DOCX uploads ── */
function KnowledgeCard() {
  const qc = useQueryClient();
  const toast = useToast();
  const { data, isLoading } = useQuery({ queryKey: ["knowledge"], queryFn: api.getKnowledge });
  const [url, setUrl] = useState("");
  const [text, setText] = useState("");
  const fileRef = useRef<HTMLInputElement>(null);
  const refresh = () => qc.invalidateQueries({ queryKey: ["knowledge"] });

  const addUrl = useMutation({
    mutationFn: () => api.addKnowledgeUrl(url),
    onSuccess: () => { setUrl(""); refresh(); toast.success("Source added"); },
    onError: () => toast.error("Couldn’t add URL"),
  });
  const addText = useMutation({
    mutationFn: () => api.addKnowledgeText(text),
    onSuccess: () => { setText(""); refresh(); toast.success("Text added — rebuild to index it"); },
    onError: () => toast.error("Couldn’t add text"),
  });
  const addFile = useMutation({
    mutationFn: (f: File) => api.addKnowledgeFile(f),
    onSuccess: () => { refresh(); toast.success("File uploaded"); },
    onError: () => toast.error("Couldn’t upload file"),
  });
  const del = useMutation({
    mutationFn: (id: number) => api.deleteKnowledge(id),
    onSuccess: () => { refresh(); toast.success("Source removed"); },
    onError: () => toast.error("Couldn’t remove source"),
  });
  const rebuild = useMutation({
    mutationFn: () => api.rebuildKnowledge(),
    // The rebuild response IS the fresh payload — write it straight into the cache so the
    // chunk count + source statuses update immediately (don't wait on a background refetch).
    onSuccess: (data) => {
      qc.setQueryData(["knowledge"], {
        sources: data.sources,
        chunk_count: data.chunk_count,
        last_ingested: data.last_ingested,
      });
      toast.success(`Built ${data.created} chunks`);
    },
    onError: (error) => {
      const msg = (error as { response?: { data?: { error?: string } } })?.response?.data?.error ?? "Rebuild failed";
      toast.error(msg);
    },
  });

  if (isLoading || !data) return <Card title="Knowledge base" icon={<BookOpen className="h-5 w-5" />}><Spinner /></Card>;

  return (
    <Card
      title="Knowledge base"
      subtitle="Your agent answers only from these sources (website + PDF/DOCX)."
      icon={<BookOpen className="h-5 w-5" />}
    >
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <span className="chip">{data.chunk_count} chunks indexed</span>
        {data.last_ingested && (
          <span className="text-faint">last built {new Date(data.last_ingested).toLocaleString()}</span>
        )}
      </div>

      <div className="flex gap-2">
        <div className="relative flex-1">
          <Link2 className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-faint" />
          <input className="input pl-9" placeholder="https://yoursite.com" value={url}
            onChange={(e) => setUrl(e.target.value)} />
        </div>
        <button className="btn-outline shrink-0" disabled={!url || addUrl.isPending} onClick={() => addUrl.mutate()}>
          <Plus className="h-4 w-4" /> Add URL
        </button>
      </div>
      <div>
        <input ref={fileRef} type="file" accept=".pdf,.docx,.md,.txt" className="hidden"
          onChange={(e) => { const f = e.target.files?.[0]; if (f) addFile.mutate(f); e.target.value = ""; }} />
        <button className="btn-outline" disabled={addFile.isPending} onClick={() => fileRef.current?.click()}>
          <Upload className="h-4 w-4" /> {addFile.isPending ? "Uploading…" : "Upload PDF / DOCX"}
        </button>
      </div>
      <div className="space-y-2">
        <textarea className="textarea min-h-[80px] text-sm" placeholder="Or paste text — services, hours, FAQ…"
          value={text} onChange={(e) => setText(e.target.value)} />
        <button className="btn-outline" disabled={!text.trim() || addText.isPending} onClick={() => addText.mutate()}>
          <Plus className="h-4 w-4" /> Add pasted text
        </button>
      </div>

      {data.sources.length > 0 && (
        <ul className="divide-y divide-line rounded-lg border border-line">
          {data.sources.map((s) => (
            <li key={s.id} className="flex items-center justify-between gap-3 px-3 py-2 text-sm">
              <div className="min-w-0">
                <p className="truncate font-medium text-ink">{s.title || s.url}</p>
                <p className="text-xs text-faint">
                  {s.kind} · {s.status}{s.chunks ? ` · ${s.chunks} chunks` : ""}
                </p>
              </div>
              <button className="btn-ghost btn-sm text-danger hover:text-danger" onClick={() => del.mutate(s.id)}>
                <Trash2 className="h-3.5 w-3.5" /> Remove
              </button>
            </li>
          ))}
        </ul>
      )}

      <div className="flex items-center gap-3 pt-1">
        <button className="btn-primary" disabled={rebuild.isPending} onClick={() => rebuild.mutate()}>
          <RefreshCw className={`h-4 w-4 ${rebuild.isPending ? "animate-spin" : ""}`} />
          {rebuild.isPending ? "Building…" : "Rebuild knowledge base"}
        </button>
      </div>
    </Card>
  );
}

/* ── Google Calendar: per-tenant OAuth credentials (two-way sync + Meet links) ── */
function GoogleCalendarCard() {
  const qc = useQueryClient();
  const toast = useToast();
  const { data, isLoading } = useQuery({ queryKey: ["google-settings"], queryFn: api.getGoogleSettings });
  const [clientId, setClientId] = useState("");
  const [clientSecret, setClientSecret] = useState("");

  const mut = useMutation({
    mutationFn: () => {
      const p: { google_client_id?: string; google_client_secret?: string } = {};
      if (clientId.trim()) p.google_client_id = clientId.trim();
      // Secret is write-only: only send it when the user typed a new one.
      if (clientSecret.trim()) p.google_client_secret = clientSecret.trim();
      return api.saveGoogleSettings(p);
    },
    onSuccess: () => {
      setClientId("");
      setClientSecret("");
      qc.invalidateQueries({ queryKey: ["google-settings"] });
      toast.success("Google credentials saved");
    },
    onError: () => toast.error("Couldn’t save Google credentials"),
  });

  if (isLoading || !data) {
    return <Card title="Google Calendar" icon={<CalendarDays className="h-5 w-5" />}><Spinner /></Card>;
  }

  return (
    <Card
      title="Google Calendar"
      subtitle="Two-way sync with your Google Calendar — bookings are pushed with Google Meet links."
      icon={<CalendarDays className="h-5 w-5" />}
    >
      <div className="space-y-3 rounded-lg border border-line bg-raised/40 p-4">
        <div className="flex items-center gap-2 text-sm">
          <StatusDot ok={data.configured} valid={null} />
          <span className="text-muted">
            OAuth client —{" "}
            {data.configured ? `configured · ${data.client_id_masked}` : "not configured"}
            {data.configured && !data.has_secret && " · secret missing"}
          </span>
        </div>
        <div className="flex items-center gap-2 text-sm">
          <span className={`dot ${data.connected ? "bg-success" : "bg-faint"}`} />
          <span className="text-muted">
            {data.connected ? (
              <>
                Connected as{" "}
                <span className="font-medium text-ink">{data.connected_email || "Google account"}</span>
              </>
            ) : (
              "Not connected"
            )}
          </span>
        </div>
        {data.connected && (
          <p className="text-xs text-faint">Manage the connection on the Calendar page.</p>
        )}
      </div>

      <Labeled label="Redirect URI" hint="Add this redirect URI in Google Cloud Console.">
        <code className="block w-full select-all overflow-x-auto whitespace-nowrap rounded-lg border border-line bg-base px-3 py-2 font-mono text-xs text-muted">
          {data.redirect_uri}
        </code>
      </Labeled>

      <div className="grid gap-4 sm:grid-cols-2">
        <Labeled label="Client ID">
          <input
            className="input"
            placeholder={data.client_id_masked || "….apps.googleusercontent.com"}
            value={clientId}
            onChange={(e) => setClientId(e.target.value)}
          />
        </Labeled>
        <Labeled label="Client secret" hint="Stored encrypted; never shown again.">
          <input
            className="input"
            type="password"
            placeholder="••• write-only"
            value={clientSecret}
            onChange={(e) => setClientSecret(e.target.value)}
          />
        </Labeled>
      </div>
      <SaveRow pending={mut.isPending} onSave={() => mut.mutate()} />
    </Card>
  );
}

/* ── Google Sheets: connect spreadsheets that feed new rows in as leads ── */
function GoogleSheetsCard() {
  const qc = useQueryClient();
  const toast = useToast();
  const { data, isLoading } = useQuery({ queryKey: ["sheets"], queryFn: api.getSheets });

  const [name, setName] = useState("");
  const [spreadsheetId, setSpreadsheetId] = useState("");
  const [worksheet, setWorksheet] = useState("Sheet1");
  const [saJson, setSaJson] = useState("");
  const [autoCall, setAutoCall] = useState(true);
  const [voiceConsent, setVoiceConsent] = useState(true);

  const add = useMutation({
    mutationFn: () =>
      api.addSheet({
        ...(name.trim() ? { name: name.trim() } : {}),
        spreadsheet_id: spreadsheetId.trim(),
        worksheet: worksheet.trim() || "Sheet1",
        service_account_json: saJson.trim(),
        auto_call: autoCall,
        voice_consent: voiceConsent,
      }),
    onSuccess: (res) => {
      qc.setQueryData(["sheets"], { sources: res.sources });
      setName("");
      setSpreadsheetId("");
      setWorksheet("Sheet1");
      setSaJson("");
      setAutoCall(true);
      setVoiceConsent(true);
      toast.success("Sheet connected");
      if (res.hint) toast.info(res.hint);
    },
    onError: (error) => {
      const msg =
        (error as { response?: { data?: { error?: string } } })?.response?.data?.error ??
        "Couldn’t connect the sheet";
      toast.error(msg);
    },
  });

  const sync = useMutation({
    mutationFn: (id: number) => api.syncSheet(id),
    onSuccess: (res) => {
      qc.setQueryData(["sheets"], { sources: res.sources });
      toast.success(`Imported ${res.created} leads, called ${res.called}`);
    },
    onError: () => toast.error("Sync failed — check the sheet is shared with the service account"),
  });

  const del = useMutation({
    mutationFn: (id: number) => api.deleteSheet(id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["sheets"] });
      toast.success("Sheet removed");
    },
    onError: () => toast.error("Couldn’t remove the sheet"),
  });

  if (isLoading || !data) {
    return <Card title="Google Sheets leads" icon={<Table2 className="h-5 w-5" />}><Spinner /></Card>;
  }

  const canSubmit = !!spreadsheetId.trim() && !!saJson.trim() && !add.isPending;

  return (
    <Card
      title="Google Sheets leads"
      subtitle="New rows become leads automatically (checked every ~5 minutes); auto-call dials them."
      icon={<Table2 className="h-5 w-5" />}
    >
      {data.sources.length > 0 && (
        <ul className="divide-y divide-line rounded-lg border border-line">
          {data.sources.map((s) => {
            const syncing = sync.isPending && sync.variables === s.id;
            return (
              <li key={s.id} className="flex flex-wrap items-center justify-between gap-3 px-3 py-2.5 text-sm">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <p className="truncate font-medium text-ink">{s.name || truncateMiddle(s.spreadsheet_id)}</p>
                    {s.auto_call && (
                      <span className="badge bg-accent/15 text-accent">
                        <span className="dot bg-accent" />
                        auto-call
                      </span>
                    )}
                    {!s.enabled && (
                      <span className="badge bg-raised text-faint">
                        <span className="dot bg-faint" />
                        disabled
                      </span>
                    )}
                  </div>
                  <p className="text-xs text-faint">
                    {truncateMiddle(s.spreadsheet_id)} · {s.worksheet}
                    {s.last_synced ? ` · synced ${timeAgo(s.last_synced)}` : " · never synced"}
                  </p>
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  <button
                    className="btn-outline btn-sm"
                    disabled={sync.isPending}
                    onClick={() => sync.mutate(s.id)}
                  >
                    <RefreshCw className={`h-3.5 w-3.5 ${syncing ? "animate-spin" : ""}`} />
                    {syncing ? "Syncing…" : "Sync now"}
                  </button>
                  <button
                    className="btn-ghost btn-sm text-danger hover:text-danger"
                    disabled={del.isPending}
                    onClick={() => {
                      if (window.confirm("Remove this sheet source? Existing leads are kept.")) {
                        del.mutate(s.id);
                      }
                    }}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    Delete
                  </button>
                </div>
              </li>
            );
          })}
        </ul>
      )}

      <h3 className="section-title pt-1">Connect a sheet</h3>
      <div className="grid gap-4 sm:grid-cols-2">
        <Labeled label="Name (optional)">
          <input
            className="input"
            placeholder="Website leads"
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
        </Labeled>
        <Labeled label="Worksheet">
          <input
            className="input"
            placeholder="Sheet1"
            value={worksheet}
            onChange={(e) => setWorksheet(e.target.value)}
          />
        </Labeled>
      </div>
      <Labeled label="Spreadsheet ID" hint="The long ID in the sheet URL, between /d/ and /edit.">
        <input
          className="input"
          placeholder="1AbC…"
          value={spreadsheetId}
          onChange={(e) => setSpreadsheetId(e.target.value)}
        />
      </Labeled>
      <Labeled
        label="Service account JSON"
        hint="Paste the full JSON key file, then share the sheet with the service account email inside it."
      >
        <textarea
          className="textarea min-h-[120px] font-mono text-xs"
          placeholder='Paste the JSON key file from Google Cloud (starts with {"type": "service_account", …)'
          value={saJson}
          onChange={(e) => setSaJson(e.target.value)}
        />
      </Labeled>

      <div className="space-y-3 rounded-lg border border-line bg-raised p-3 text-sm">
        <Toggle
          checked={autoCall}
          onChange={setAutoCall}
          label="Auto-call new leads as soon as they're imported."
        />
        <Toggle
          checked={voiceConsent}
          onChange={setVoiceConsent}
          label="These leads consented to be contacted by phone."
        />
      </div>

      <div className="flex items-center gap-3 pt-1">
        <button className="btn-primary" disabled={!canSubmit} onClick={() => add.mutate()}>
          {add.isPending ? <RefreshCw className="h-4 w-4 animate-spin" /> : <Plus className="h-4 w-4" />}
          {add.isPending ? "Connecting…" : "Connect sheet"}
        </button>
      </div>
    </Card>
  );
}

// Shorten long IDs like spreadsheet IDs for display: "1AbCdEf…XyZ9".
function truncateMiddle(s: string, max = 24): string {
  if (s.length <= max) return s;
  return `${s.slice(0, max - 8)}…${s.slice(-6)}`;
}

// Checkbox-style toggle (same look as the public lead form consent rows).
function Toggle({
  checked,
  onChange,
  label,
}: {
  checked: boolean;
  onChange: (v: boolean) => void;
  label: string;
}) {
  return (
    <label className="flex cursor-pointer items-start gap-2.5 text-muted">
      <button
        type="button"
        role="checkbox"
        aria-checked={checked}
        onClick={() => onChange(!checked)}
        className={`mt-0.5 grid h-5 w-5 shrink-0 place-items-center rounded-md border transition ${
          checked
            ? "border-accent bg-accent text-accent-fg"
            : "border-line-strong bg-base text-transparent"
        }`}
      >
        <Check className="h-3.5 w-3.5" />
      </button>
      <span>{label}</span>
    </label>
  );
}

/* ── Agent: prompt, name, greeting, voice ── */
function AgentCard() {
  const qc = useQueryClient();
  const toast = useToast();
  const { data, isLoading } = useQuery({ queryKey: ["agent-settings"], queryFn: api.getAgentSettings });
  const { data: voices } = useQuery({ queryKey: ["voices"], queryFn: api.getVoices });
  const [form, setForm] = useState<AgentSettings | null>(null);

  useEffect(() => {
    if (data) setForm(data);
  }, [data]);

  const mut = useMutation({
    mutationFn: (p: Partial<AgentSettings>) => api.saveAgentSettings(p),
    onSuccess: (saved) => {
      setForm(saved);
      qc.invalidateQueries({ queryKey: ["agent-settings"] });
      toast.success("Agent settings saved");
    },
    onError: () => toast.error("Couldn’t save agent settings"),
  });

  if (isLoading || !form) return <Card title="Agent" icon={<Bot className="h-5 w-5" />}><Spinner /></Card>;
  const upd = (p: Partial<AgentSettings>) => setForm((f) => ({ ...(f as AgentSettings), ...p }));

  const provider = voices?.active_provider ?? "twilio";
  const voiceList = provider === "telnyx" ? (voices?.telnyx ?? []) : (voices?.twilio ?? []);
  const voiceField = provider === "telnyx" ? "telnyx_tts_voice" : "tts_voice";
  const selectedVoice = provider === "telnyx" ? form.telnyx_tts_voice : form.tts_voice;

  return (
    <Card title="Agent" subtitle="How your AI voice agent introduces itself and answers." icon={<Bot className="h-5 w-5" />}>
      <div className="grid gap-4 sm:grid-cols-2">
        <Labeled label="Agent name">
          <input className="input" value={form.agent_name} onChange={(e) => upd({ agent_name: e.target.value })} />
        </Labeled>
        <Labeled label="Business name">
          <input className="input" value={form.business_name} onChange={(e) => upd({ business_name: e.target.value })} />
        </Labeled>
      </div>
      <Labeled label="Voice" hint={`Active provider: ${provider === "telnyx" ? "Telnyx" : "Twilio"}. Click ▶ to hear the real call voice.`}>
        <VoicePicker
          provider={provider}
          voices={voiceList}
          value={selectedVoice}
          onChange={(id) => upd({ [voiceField]: id } as Partial<AgentSettings>)}
        />
      </Labeled>
      <Labeled label="Welcome greeting" hint="Spoken first. Use {name} to insert the caller's name.">
        <input className="input" value={form.welcome_greeting} onChange={(e) => upd({ welcome_greeting: e.target.value })} />
      </Labeled>
      <Labeled label="Agent prompt" hint="The full instructions that drive the conversation.">
        <textarea
          className="textarea min-h-[220px] font-mono text-xs"
          value={form.agent_prompt}
          onChange={(e) => upd({ agent_prompt: e.target.value })}
        />
      </Labeled>

      <h3 className="section-title pt-1">Business & compliance</h3>
      <Labeled label="Business facts" hint="Authoritative facts (services, hours, policies) the agent must know and never contradict.">
        <textarea
          className="textarea min-h-[100px] text-sm"
          value={form.business_facts}
          onChange={(e) => upd({ business_facts: e.target.value })}
        />
      </Labeled>
      <Labeled label="Recording disclosure (optional)" hint="Spoken before the greeting when set, e.g. 'This call may be recorded.'">
        <input className="input" value={form.recording_disclosure} onChange={(e) => upd({ recording_disclosure: e.target.value })} />
      </Labeled>
      <label className="flex items-center gap-2 py-1 text-sm text-muted">
        <input type="checkbox" className="accent-accent" checked={form.enable_ai_scoring}
          onChange={(e) => upd({ enable_ai_scoring: e.target.checked })} />
        Run post-call AI quality scoring + deep lead extraction
      </label>
      <Labeled label="Reasoning brain" hint="Which AI reasons through your calls. 'System default' follows the platform setting; you can still override per call.">
        <select className="input" value={form.brain_provider || ""} onChange={(e) => upd({ brain_provider: e.target.value })}>
          <option value="">System default</option>
          <option value="openai">OpenAI</option>
          <option value="gemini">Gemini</option>
        </select>
      </Labeled>

      <h3 className="section-title pt-1">Branding</h3>
      <div className="grid gap-4 sm:grid-cols-2">
        <Labeled label="Logo URL">
          <input className="input" placeholder="https://…/logo.png" value={form.logo_url} onChange={(e) => upd({ logo_url: e.target.value })} />
        </Labeled>
        <Labeled label="Primary color">
          <input className="input" type="text" placeholder="#2563eb" value={form.primary_color} onChange={(e) => upd({ primary_color: e.target.value })} />
        </Labeled>
      </div>
      <Labeled label="Email footer (optional)">
        <textarea className="textarea min-h-[70px] text-sm" value={form.email_footer} onChange={(e) => upd({ email_footer: e.target.value })} />
      </Labeled>

      <SaveRow
        pending={mut.isPending}
        onSave={() => mut.mutate(form)}
      />
    </Card>
  );
}

/* Voice picker: a listbox where each row can be previewed (▶ plays a pre-recorded real-carrier
   sample, see tenants.VoiceSample / generate_voice_samples) before selecting it. */
function VoicePicker({
  provider,
  voices,
  value,
  onChange,
}: {
  provider: string;
  voices: VoiceOption[];
  value: string;
  onChange: (id: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const selected = voices.find((v) => v.id === value);

  return (
    <div className="relative">
      <button
        type="button"
        className="select flex items-center gap-2 pl-9 text-left"
        onClick={() => setOpen((o) => !o)}
      >
        <Mic className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-faint" />
        <span className="flex-1 truncate">{selected?.label ?? value ?? "Select a voice…"}</span>
      </button>
      {open && (
        <>
          {/* Click-outside backdrop */}
          <div className="fixed inset-0 z-10" onClick={() => setOpen(false)} />
          <ul className="absolute z-20 mt-1 max-h-72 w-full overflow-y-auto rounded-lg border border-line bg-base p-1 shadow-lg">
            {voices.map((v) => (
              <li key={v.id} className="flex items-center gap-1 rounded-md hover:bg-raised">
                <button
                  type="button"
                  className={`flex-1 truncate px-3 py-2 text-left text-sm ${v.id === value ? "font-medium text-accent" : "text-ink"}`}
                  onClick={() => { onChange(v.id); setOpen(false); }}
                >
                  {v.label}
                </button>
                <VoicePreviewButton provider={provider} voiceId={v.id} />
              </li>
            ))}
            {voices.length === 0 && (
              <li className="px-3 py-2 text-sm text-faint">No curated voices for this provider yet.</li>
            )}
          </ul>
        </>
      )}
    </div>
  );
}

// Fetches the pre-recorded real-carrier sample for one voice and plays it — same
// authenticated-blob pattern as the call-recording player (LeadDetail.tsx's RecordingPlayer).
function VoicePreviewButton({ provider, voiceId }: { provider: string; voiceId: string }) {
  const [state, setState] = useState<"idle" | "loading" | "missing">("idle");
  const audioRef = useRef<HTMLAudioElement | null>(null);

  async function play(e: React.MouseEvent) {
    e.stopPropagation();
    if (state === "loading") return;
    setState("loading");
    try {
      const blob = await api.getVoiceSample(provider, voiceId);
      const url = URL.createObjectURL(blob);
      const audio = audioRef.current ?? new Audio();
      audioRef.current = audio;
      audio.src = url;
      audio.onended = () => URL.revokeObjectURL(url);
      await audio.play();
      setState("idle");
    } catch {
      setState("missing");
    }
  }

  return (
    <button
      type="button"
      title={state === "missing" ? "Preview not generated yet" : "Play a real sample of this voice"}
      className="mr-1 grid h-7 w-7 shrink-0 place-items-center rounded-md text-muted transition hover:bg-accent/15 hover:text-accent disabled:opacity-40"
      disabled={state === "missing"}
      onClick={play}
    >
      {state === "loading" ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
    </button>
  );
}

/* ── Telephony: provider summary + per-tenant Twilio (secrets write-only) ── */
function TelephonyCard() {
  const toast = useToast();
  const { data, isLoading, refetch } = useQuery({
    queryKey: ["telephony"],
    queryFn: () => api.getTelephony(false),
  });
  const [input, setInput] = useState<TelephonyInput>({});
  const mut = useMutation({
    mutationFn: (p: TelephonyInput) => api.saveTelephony(p),
    onSuccess: () => {
      setInput({});
      refetch();
      toast.success("Telephony saved");
    },
    onError: () => toast.error("Couldn’t save telephony settings"),
  });

  if (isLoading || !data) return <Card title="Telephony" icon={<Phone className="h-5 w-5" />}><Spinner /></Card>;

  const providerLabel: Record<string, string> = {
    twilio: "Twilio",
    telnyx: "Telnyx",
    retell: "Retell",
  };
  const activeProvider = providerLabel[data.provider] ?? data.provider;

  return (
    <Card
      title="Telephony"
      subtitle="Calls are placed from your own voice provider account."
      icon={<Phone className="h-5 w-5" />}
    >
      {/* Voice provider summary */}
      <div className="space-y-3 rounded-lg border border-line bg-raised/40 p-4">
        <div className="flex items-center justify-between gap-3">
          <span className="text-sm font-medium text-ink">Voice provider</span>
          <span className="badge bg-accent/15 text-accent">
            <span className="dot bg-accent" />
            Active: {activeProvider}
          </span>
        </div>

        {/* Twilio readiness */}
        <div className="flex items-center gap-2 text-sm">
          <StatusDot ok={data.configured} valid={data.valid} />
          <span className="text-muted">
            Twilio —{" "}
            {data.configured
              ? `from ${data.from_number || "(no number)"} · SID ${data.account_sid_masked}`
              : "not configured"}
            {data.valid === true && " · credentials valid"}
            {data.valid === false && " · credentials invalid"}
          </span>
        </div>

        {/* Telnyx readiness */}
        <div className="flex items-center gap-2 text-sm">
          <span className={`dot ${data.telnyx_configured ? "bg-success" : "bg-faint"}`} />
          <span className="text-muted">
            Telnyx —{" "}
            {data.telnyx_configured
              ? `from ${data.telnyx_from_number || "(no number)"}`
              : "not configured"}
          </span>
        </div>

        {!data.public_base_configured && (
          <span className="chip border-warning/30 bg-warning/10 text-warning">
            <AlertTriangle className="h-3.5 w-3.5" />
            VOICE_PUBLIC_BASE not set — calls can’t connect
          </span>
        )}
      </div>

      <h3 className="section-title pt-1">Twilio credentials</h3>
      <div className="grid gap-4 sm:grid-cols-2">
        <Labeled label="Account SID">
          <input className="input" placeholder="AC…" value={input.twilio_account_sid ?? ""}
            onChange={(e) => setInput((i) => ({ ...i, twilio_account_sid: e.target.value }))} />
        </Labeled>
        <Labeled label="Auth token" hint="Stored encrypted; never shown again.">
          <input className="input" type="password" placeholder="••••••••" value={input.twilio_auth_token ?? ""}
            onChange={(e) => setInput((i) => ({ ...i, twilio_auth_token: e.target.value }))} />
        </Labeled>
        <Labeled label="From number">
          <input className="input" placeholder="+1…" value={input.twilio_from_number ?? ""}
            onChange={(e) => setInput((i) => ({ ...i, twilio_from_number: e.target.value }))} />
        </Labeled>
        <Labeled label="Transfer number (optional)">
          <input className="input" placeholder="+1…" value={input.transfer_number ?? ""}
            onChange={(e) => setInput((i) => ({ ...i, transfer_number: e.target.value }))} />
        </Labeled>
      </div>

      <h3 className="section-title pt-1">Telnyx credentials</h3>
      <p className="-mt-2 mb-1 text-xs text-muted">
        Set these to place calls via Telnyx (the active provider is <b>{activeProvider}</b>). Blank fields fall back to the platform default.
      </p>
      <div className="grid gap-4 sm:grid-cols-2">
        <Labeled label="API key" hint="Stored encrypted; never shown again.">
          <input className="input" type="password" placeholder={data.telnyx_api_key_masked || "KEY…"} value={input.telnyx_api_key ?? ""}
            onChange={(e) => setInput((i) => ({ ...i, telnyx_api_key: e.target.value }))} />
        </Labeled>
        <Labeled label="From number">
          <input className="input" placeholder={data.telnyx_from_number || "+1…"} value={input.telnyx_from_number ?? ""}
            onChange={(e) => setInput((i) => ({ ...i, telnyx_from_number: e.target.value }))} />
        </Labeled>
        <Labeled label="TeXML App ID">
          <input className="input" placeholder={data.telnyx_texml_app_id || "e.g. 2417…"} value={input.telnyx_texml_app_id ?? ""}
            onChange={(e) => setInput((i) => ({ ...i, telnyx_texml_app_id: e.target.value }))} />
        </Labeled>
        <Labeled label="Account SID (optional)" hint="Enables call recording.">
          <input className="input" placeholder={data.telnyx_account_sid || "e.g. v2…"} value={input.telnyx_account_sid ?? ""}
            onChange={(e) => setInput((i) => ({ ...i, telnyx_account_sid: e.target.value }))} />
        </Labeled>
      </div>
      <SaveRow pending={mut.isPending} onSave={() => mut.mutate(input)} label="Save & validate" />
    </Card>
  );
}

/* ── small UI helpers ── */
function Card({ title, subtitle, icon, children }: { title: string; subtitle?: string; icon?: React.ReactNode; children: React.ReactNode }) {
  return (
    <div className="card p-6">
      <div className="flex items-center gap-3">
        {icon && (
          <span className="grid h-9 w-9 place-items-center rounded-lg border border-line bg-raised text-accent">
            {icon}
          </span>
        )}
        <div>
          <h2 className="text-lg font-semibold text-ink">{title}</h2>
          {subtitle && <p className="mt-0.5 text-sm text-muted">{subtitle}</p>}
        </div>
      </div>
      <div className="mt-5 space-y-4">{children}</div>
    </div>
  );
}

function Labeled({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <div>
      <label className="label">{label}</label>
      {children}
      {hint && <p className="field-hint">{hint}</p>}
    </div>
  );
}

function SaveRow({ pending, onSave, label = "Save changes" }: { pending: boolean; onSave: () => void; label?: string }) {
  return (
    <div className="flex items-center gap-3 pt-2">
      <button className="btn-primary" disabled={pending} onClick={onSave}>
        {pending ? <RefreshCw className="h-4 w-4 animate-spin" /> : <Check className="h-4 w-4" />}
        {pending ? "Saving…" : label}
      </button>
    </div>
  );
}

function StatusDot({ ok, valid }: { ok: boolean; valid: boolean | null }) {
  const color = !ok ? "bg-faint" : valid === false ? "bg-danger" : "bg-success";
  return <span className={`dot ${color}`} />;
}
