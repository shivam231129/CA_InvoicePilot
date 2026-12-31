import { useState } from "react";
import { Button, Field, Notice } from "../components/ui.jsx";
import { api } from "../services/api.js";

export default function ForgotPassword({ onBack }) {
  const [sentTo, setSentTo] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event) {
    event.preventDefault();
    const email = new FormData(event.currentTarget).get("email");
    setBusy(true);
    setError("");
    try {
      await api.post("/auth/forgot", { email });
      setSentTo(email);
    } catch (e) { setError(e.message); }
    setBusy(false);
  }

  return (
    <main className="flex min-h-screen items-center justify-center bg-slate-100 p-4 text-slate-900">
      <form onSubmit={submit} className="w-full max-w-sm space-y-4 rounded-xl border border-slate-200 bg-white p-7">
        <div>
          <h1 className="text-xl font-semibold">Forgot your password?</h1>
          {!sentTo && <p className="mt-1 text-sm text-slate-600">Type your email and we will send you a link to choose a new one.</p>}
        </div>
        <Notice>{error}</Notice>
        {sentTo ? <>
          <Notice tone="success">
            If {sentTo} has an account, a link is on its way. It works once, for 30 minutes. Look in the spam folder too.
          </Notice>
          <a href="https://mail.google.com/" target="_blank" rel="noreferrer"
            className="block rounded-lg bg-indigo-600 px-3.5 py-2 text-center text-sm font-medium text-white hover:bg-indigo-700">Open Gmail</a>
        </> : <>
          <Field label="Email" name="email" type="email" required maxLength={254} autoComplete="username" />
          <Button type="submit" disabled={busy} className="w-full">Send the link</Button>
        </>}
        <button type="button" className="w-full text-sm text-indigo-700 hover:underline" onClick={onBack}>Back to sign in</button>
      </form>
    </main>
  );
}
