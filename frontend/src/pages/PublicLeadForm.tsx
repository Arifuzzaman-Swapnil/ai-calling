import { useMutation } from "@tanstack/react-query";
import { Check as CheckIcon, CheckCircle2, Loader2, Mic } from "lucide-react";
import { useState } from "react";

import { api } from "../api/client";

const SERVICES = [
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

const initial = {
  first_name: "",
  last_name: "",
  phone: "",
  email: "",
  service_interest: "buying",
  message: "",
  voice_consent: true,
  sms_consent: true,
  call_now: true,
};

export default function PublicLeadForm() {
  const [form, setForm] = useState(initial);
  const mut = useMutation({
    mutationFn: () => api.submitLead({ ...form, lead_source: "website_form" }),
  });

  const upd = (patch: Partial<typeof form>) => setForm((f) => ({ ...f, ...patch }));

  if (mut.isSuccess) {
    return (
      <Shell>
        <div className="text-center">
          <div className="mx-auto grid h-14 w-14 place-items-center rounded-full border border-success/30 bg-success/10 text-success">
            <CheckCircle2 className="h-7 w-7" />
          </div>
          <h2 className="mt-4 text-xl font-bold text-ink">Thank you!</h2>
          <p className="mt-2 text-muted">
            Your inquiry was received. Jahid’s team will reach out shortly
            {form.call_now && form.voice_consent ? " — you may get a call within minutes." : "."}
          </p>
          <button className="btn-outline mt-6" onClick={() => mut.reset()}>
            Submit another
          </button>
        </div>
      </Shell>
    );
  }

  return (
    <Shell>
      <h2 className="text-xl font-bold text-ink">Get in touch</h2>
      <p className="mt-1 text-sm text-muted">
        Tell us what you’re looking for and we’ll help with your next step.
      </p>

      <form
        className="mt-6 space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          mut.mutate();
        }}
      >
        <div className="grid grid-cols-2 gap-4">
          <div>
            <label className="label">First name</label>
            <input
              className="input"
              required
              value={form.first_name}
              onChange={(e) => upd({ first_name: e.target.value })}
            />
          </div>
          <div>
            <label className="label">Last name</label>
            <input
              className="input"
              value={form.last_name}
              onChange={(e) => upd({ last_name: e.target.value })}
            />
          </div>
        </div>

        <div className="grid grid-cols-2 gap-4">
          <div>
            <label className="label">Phone *</label>
            <input
              className="input"
              required
              placeholder="(718) 206-1340"
              value={form.phone}
              onChange={(e) => upd({ phone: e.target.value })}
            />
          </div>
          <div>
            <label className="label">Email</label>
            <input
              className="input"
              type="email"
              value={form.email}
              onChange={(e) => upd({ email: e.target.value })}
            />
          </div>
        </div>

        <div>
          <label className="label">Service of interest</label>
          <select
            className="select"
            value={form.service_interest}
            onChange={(e) => upd({ service_interest: e.target.value })}
          >
            {SERVICES.map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label className="label">Message</label>
          <textarea
            className="textarea min-h-[80px]"
            placeholder="e.g. Looking for a 2-bed condo in Queens under $600k"
            value={form.message}
            onChange={(e) => upd({ message: e.target.value })}
          />
        </div>

        <div className="space-y-3 rounded-lg border border-line bg-raised p-3 text-sm">
          <Consent
            checked={form.voice_consent}
            onChange={(v) => upd({ voice_consent: v })}
            label="I agree to be contacted by phone about my inquiry."
          />
          <Consent
            checked={form.sms_consent}
            onChange={(v) => upd({ sms_consent: v })}
            label="I agree to receive SMS confirmations/reminders. Reply STOP to opt out."
          />
        </div>

        {mut.isError && (
          <p className="field-error">
            Something went wrong. Check the phone number and try again.
          </p>
        )}

        <button className="btn-primary w-full" disabled={mut.isPending}>
          {mut.isPending ? (
            <>
              <Loader2 className="h-4 w-4 animate-spin" />
              Submitting…
            </>
          ) : (
            "Submit inquiry"
          )}
        </button>
      </form>
    </Shell>
  );
}

function Shell({ children }: { children: React.ReactNode }) {
  return (
    <div className="min-h-screen bg-base py-10">
      <div className="mx-auto max-w-lg px-4">
        <div className="mb-5 flex flex-col items-center text-center">
          <div className="grid h-12 w-12 place-items-center rounded-xl bg-accent-grad text-white shadow-glow">
            <Mic className="h-5 w-5" />
          </div>
          <p className="mt-3 text-lg font-bold text-ink">Jahid Khan</p>
          <p className="text-xs text-faint">Licensed Real Estate Salesperson · Coldwell Banker American Homes</p>
        </div>
        <div className="card p-6 sm:p-8">{children}</div>
        <p className="mt-4 text-center text-xs text-faint">
          Serving Queens, Long Island & the greater New York area.
        </p>
      </div>
    </div>
  );
}

function Consent({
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
        <CheckIcon className="h-3.5 w-3.5" />
      </button>
      <span>{label}</span>
    </label>
  );
}
