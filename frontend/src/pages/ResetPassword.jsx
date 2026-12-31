import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button, Field, Notice } from "../components/ui.jsx";
import { useAuth } from "../hooks/useAuth.jsx";
import { api } from "../services/api.js";

/** Opened from the link in the email. The token is after the #, so it is never sent in a web address. */
export default function ResetPassword() {
  const { setUser } = useAuth();
  const navigate = useNavigate();
  const [token] = useState(() => new URLSearchParams(window.location.hash.slice(1)).get("token") ?? "");
  const [error, setError] = useState(token ? "" : "This link is not complete. Open it again from the email.");
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);

  async function submit(event) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    if (form.get("new_password") !== form.get("repeat")) { setError("The two passwords are not the same."); return; }
    setBusy(true);
    setError("");
    try {
      await api.post("/auth/reset", { token, new_password: form.get("new_password") });
      setUser(null); // every browser was signed out, this one too
      setDone(true);
    } catch (e) { setError(e.message); }
    setBusy(false);
  }

  const signIn = () => navigate("/", { replace: true });
  return (
    <main className="flex min-h-screen items-center justify-center bg-slate-100 p-4 text-slate-900">
      <form onSubmit={submit} className="w-full max-w-sm space-y-4 rounded-xl border border-slate-200 bg-white p-7">
        <h1 className="text-xl font-semibold">Choose a new password</h1>
        <Notice>{error}</Notice>
        {done ? <>
          <Notice tone="success">Password changed. Sign in with the new one.</Notice>
          <Button className="w-full" onClick={signIn}>Sign in</Button>
        </> : <>
          <Field label="New password" name="new_password" type="password" required minLength={10} maxLength={128}
            autoComplete="new-password" hint="At least 10 characters" />
          <Field label="Type it again" name="repeat" type="password" required autoComplete="new-password" />
          <Button type="submit" disabled={busy || !token} className="w-full">Save new password</Button>
          <button type="button" className="w-full text-sm text-indigo-700 hover:underline" onClick={signIn}>Back to sign in</button>
        </>}
      </form>
    </main>
  );
}
