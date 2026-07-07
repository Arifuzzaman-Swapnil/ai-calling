import { Loader2 } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { useAuth } from "../auth/AuthContext";
import { AuthShell, Field } from "./Login";

export default function Signup() {
  const { signup } = useAuth();
  const nav = useNavigate();
  const [business, setBusiness] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setErr("");
    if (password.length < 8) {
      setErr("Password must be at least 8 characters.");
      return;
    }
    setBusy(true);
    try {
      await signup(email, password, business);
      nav("/");
    } catch (e: unknown) {
      const detail =
        (e as { response?: { data?: Record<string, string[]> } })?.response?.data;
      const first = detail && Object.values(detail)[0]?.[0];
      setErr(first || "Could not create the account.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthShell title="Create your workspace" subtitle="Spin up your own AI voice agent in minutes.">
      <form onSubmit={submit} className="space-y-4">
        <Field label="Business name" value={business} onChange={setBusiness} />
        <Field label="Work email" type="email" value={email} onChange={setEmail} />
        <div>
          <Field label="Password" type="password" value={password} onChange={setPassword} />
          <p className="field-hint">At least 8 characters.</p>
        </div>
        {err && <p className="field-error">{err}</p>}
        <button className="btn-primary w-full" disabled={busy}>
          {busy ? (
            <>
              <Loader2 className="h-4 w-4 animate-spin" />
              Creating…
            </>
          ) : (
            "Create workspace"
          )}
        </button>
      </form>
      <p className="mt-5 text-center text-sm text-muted">
        Already have an account?{" "}
        <Link to="/login" className="link">
          Sign in
        </Link>
      </p>
    </AuthShell>
  );
}
