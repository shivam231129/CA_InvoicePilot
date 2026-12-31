import { useState } from "react";
import { Button, Field, Notice } from "../components/ui.jsx";
import { useAuth } from "../hooks/useAuth.jsx";
import { api } from "../services/api.js";
import ForgotPassword from "./ForgotPassword.jsx";

export default function SignIn() {
  const { setUser, problem } = useAuth();
  const [registering, setRegistering] = useState(false);
  const [forgot, setForgot] = useState(false);
  const [error, setError] = useState(problem);
  const [busy, setBusy] = useState(false);

  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const body = Object.fromEntries(new FormData(event.currentTarget));
      setUser(await api.post(registering ? "/auth/register" : "/auth/login", body));
    } catch (e) {
      setError(e.message);
      setBusy(false);
    }
  }

  if (forgot) return <ForgotPassword onBack={() => { setForgot(false); setError(""); }} />;
  return (
    <main className="flex min-h-screen items-center justify-center bg-slate-100 p-4 text-slate-900">
      <form onSubmit={submit} className="w-full max-w-sm space-y-4 rounded-xl border border-slate-200 bg-white p-7">
        <div>
          <h1 className="text-xl font-semibold">InvoicePilot AI</h1>
          <p className="mt-1 text-sm text-slate-600">
            {registering ? "Create an account for your firm" : "Sign in to your firm"}
          </p>
        </div>
        <Notice>{error}</Notice>
        {registering && <>
          <Field label="Firm name" name="firm_name" required maxLength={200} />
          <Field label="Your name" name="full_name" required maxLength={200} autoComplete="name" />
        </>}
        <Field label="Email" name="email" type="email" required autoComplete="username" />
        <Field label="Password" name="password" type="password" required
          minLength={registering ? 10 : undefined} hint={registering ? "At least 10 characters" : undefined}
          autoComplete={registering ? "new-password" : "current-password"} />
        <Button type="submit" disabled={busy} className="w-full">
          {registering ? "Create firm" : "Sign in"}
        </Button>
        {!registering && (
          <button type="button" className="w-full text-sm text-indigo-700 hover:underline" onClick={() => setForgot(true)}>
            Forgot password?
          </button>
        )}
        <button type="button" className="w-full text-sm text-indigo-700 hover:underline"
          onClick={() => { setRegistering(!registering); setError(""); }}>
          {registering ? "I already have an account" : "Register a new firm"}
        </button>
      </form>
    </main>
  );
}
