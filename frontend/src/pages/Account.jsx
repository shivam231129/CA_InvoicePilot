import { useState } from "react";
import { Button, Card, Field, Notice } from "../components/ui.jsx";
import { useAuth } from "../hooks/useAuth.jsx";
import { api } from "../services/api.js";

export default function Account() {
  const { user } = useAuth();
  const [message, setMessage] = useState(null);
  async function submit(event) {
    event.preventDefault();
    const form = event.currentTarget;
    try {
      await api.post("/auth/password", Object.fromEntries(new FormData(form)));
      form.reset();
      setMessage({ tone: "success", text: "Password changed. Other browsers have been signed out." });
    } catch (e) { setMessage({ tone: "error", text: e.message }); }
  }
  return (
    <div className="max-w-md space-y-6">
      <h1 className="text-2xl font-semibold">{user.full_name}</h1>
      <p className="text-sm text-slate-600">{user.email}</p>
      <Card title="Change password">
        <form onSubmit={submit} className="space-y-4">
          <Notice tone={message?.tone}>{message?.text}</Notice>
          <Field label="Current password" name="current_password" type="password" required autoComplete="current-password" />
          <Field label="New password" name="new_password" type="password" required minLength={10}
            autoComplete="new-password" hint="At least 10 characters" />
          <Button type="submit">Change password</Button>
        </form>
      </Card>
    </div>
  );
}
