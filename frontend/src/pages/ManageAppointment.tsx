import { Calendar, CheckCircle2, Loader2, Mic } from "lucide-react";
import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";

import { api } from "../api/client";
import { formatInTz } from "../lib/format";

interface Detail {
  event_type_display: string;
  start_time: string | null;
  timezone: string;
  status: string;
  first_name: string;
  email_masked: string;
  phone_masked: string;
}

export default function ManageAppointment() {
  const { token = "" } = useParams();
  const [detail, setDetail] = useState<Detail | null>(null);
  const [loading, setLoading] = useState(true);
  const [verified, setVerified] = useState(false);
  const [email, setEmail] = useState("");
  const [phone, setPhone] = useState("");
  const [slots, setSlots] = useState<string[]>([]);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api
      .manageDetail(token)
      .then(setDetail)
      .catch(() => setDetail(null))
      .finally(() => setLoading(false));
  }, [token]);

  const id = () => ({ email: email || undefined, phone: phone || undefined });

  async function verify(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setMsg(null);
    try {
      const r = await api.manageVerify(token, id());
      if (r.verified) {
        setVerified(true);
        const s = await api.manageSlots(token);
        setSlots(s.slots);
      } else {
        setMsg("That didn't match our records. Try the email or phone on the booking.");
      }
    } finally {
      setBusy(false);
    }
  }

  async function reschedule(slot: string) {
    setBusy(true);
    setMsg(null);
    try {
      await api.manageReschedule(token, { ...id(), start_time: slot });
      const d = await api.manageDetail(token);
      setDetail(d);
      setMsg("Your appointment has been rescheduled. A confirmation is on its way.");
    } catch {
      setMsg("That slot just got taken — please pick another.");
      const s = await api.manageSlots(token);
      setSlots(s.slots);
    } finally {
      setBusy(false);
    }
  }

  async function cancel() {
    if (!confirm("Cancel this appointment?")) return;
    setBusy(true);
    try {
      await api.manageCancel(token, id());
      setDetail((d) => (d ? { ...d, status: "cancelled" } : d));
      setMsg("Your appointment has been cancelled.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="min-h-screen bg-base py-10">
      <div className="mx-auto max-w-lg px-4">
        <div className="mb-5 flex flex-col items-center text-center">
          <div className="grid h-12 w-12 place-items-center rounded-xl bg-accent-grad text-white shadow-glow">
            <Mic className="h-5 w-5" />
          </div>
          <p className="mt-3 text-lg font-bold text-ink">Jahid Khan</p>
          <p className="text-xs text-faint">Coldwell Banker American Homes</p>
        </div>

        <div className="card p-6 sm:p-8">
          {loading ? (
            <div className="flex items-center justify-center gap-2 py-6 text-muted">
              <Loader2 className="h-4 w-4 animate-spin text-accent" />
              <span className="text-sm">Loading…</span>
            </div>
          ) : !detail ? (
            <p className="field-error text-center">Appointment not found.</p>
          ) : (
            <>
              <h2 className="text-xl font-bold text-ink">Manage your appointment</h2>
              <div className="mt-4 rounded-lg border border-line bg-raised p-4 text-sm">
                <Row label="Type" value={detail.event_type_display} />
                <Row label="When" value={formatInTz(detail.start_time, detail.timezone)} />
                <Row label="Status" value={detail.status} />
              </div>

              {msg && (
                <div className="mt-4 flex items-start gap-2 rounded-lg border border-info/30 bg-info/10 px-4 py-2 text-sm text-info">
                  <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
                  <span>{msg}</span>
                </div>
              )}

              {detail.status === "cancelled" ? null : !verified ? (
                <form className="mt-5 space-y-3" onSubmit={verify}>
                  <p className="text-sm text-muted">
                    Confirm it's you — enter the email ({detail.email_masked || "—"}) or phone
                    ({detail.phone_masked || "—"}) on the booking.
                  </p>
                  <input
                    className="input"
                    placeholder="Email"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                  />
                  <input
                    className="input"
                    placeholder="Phone"
                    value={phone}
                    onChange={(e) => setPhone(e.target.value)}
                  />
                  <button className="btn-primary w-full" disabled={busy}>
                    {busy ? (
                      <>
                        <Loader2 className="h-4 w-4 animate-spin" />
                        Checking…
                      </>
                    ) : (
                      "Continue"
                    )}
                  </button>
                </form>
              ) : (
                <div className="mt-5">
                  <p className="mb-2 text-sm font-medium text-ink">Pick a new time:</p>
                  {slots.length ? (
                    <div className="grid grid-cols-2 gap-2">
                      {slots.map((s) => (
                        <button
                          key={s}
                          className="btn-outline justify-start gap-2 text-left"
                          disabled={busy}
                          onClick={() => reschedule(s)}
                        >
                          <Calendar className="h-4 w-4 shrink-0 text-accent" />
                          {formatInTz(s, detail.timezone)}
                        </button>
                      ))}
                    </div>
                  ) : (
                    <p className="text-sm text-faint">No open slots right now.</p>
                  )}
                  <button className="btn-danger mt-4 w-full" disabled={busy} onClick={cancel}>
                    Cancel appointment
                  </button>
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex justify-between border-b border-line py-1.5 last:border-0">
      <span className="text-faint">{label}</span>
      <span className="font-medium text-ink">{value}</span>
    </div>
  );
}
