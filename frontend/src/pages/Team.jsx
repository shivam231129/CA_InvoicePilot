import { useState } from "react";
import { Badge, Button, Card, Cell, Field, Notice, Table } from "../components/ui.jsx";
import { useAuth } from "../hooks/useAuth.jsx";
import { useLoad } from "../hooks/useLoad.js";
import { api } from "../services/api.js";

const ROLES = { staff: "Staff: upload and correct", manager: "Manager: also approve and manage clients", admin: "Administrator: also manage the team" };
const options = Object.entries(ROLES).map(([v, l]) => <option key={v} value={v}>{l}</option>);

function PersonForm({ person, isSelf, onDone }) {
  const [error, setError] = useState("");
  async function submit(event) {
    event.preventDefault();
    const body = Object.fromEntries(new FormData(event.currentTarget));
    if (person && !body.password) delete body.password;
    if (body.is_active) body.is_active = body.is_active === "yes";
    try {
      await (person ? api.patch(`/users/${person.id}`, body) : api.post("/users", body));
      onDone();
    } catch (e) { setError(e.message); }
  }
  return (
    <Card title={person ? `Edit ${person.full_name}` : "Add a person"}>
      <form onSubmit={submit} className="space-y-4">
        <Notice>{error}</Notice>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Name" name="full_name" required maxLength={200} defaultValue={person?.full_name} />
          {!person && <Field label="Email" name="email" type="email" required autoComplete="off" />}
          {!isSelf && <>
            <Field label="Role" name="role" defaultValue={person?.role ?? "staff"}>{options}</Field>
            <Field label={person ? "New password (optional)" : "Temporary password"} name="password" type="password"
              required={!person} minLength={10} autoComplete="new-password"
              hint="At least 10 characters. Share it privately; they can change it under their name." />
            {person && (
              <Field label="Status" name="is_active" defaultValue={person.is_active ? "yes" : "no"}>
                <option value="yes">Active</option><option value="no">Cannot sign in</option>
              </Field>
            )}
          </>}
        </div>
        <div className="flex gap-2">
          <Button type="submit">Save</Button><Button kind="secondary" onClick={onDone}>Cancel</Button>
        </div>
      </form>
    </Card>
  );
}

export default function Team() {
  const { user } = useAuth();
  const { data, error, reload } = useLoad("/users");
  const [editing, setEditing] = useState(null);
  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold">Team</h1>
        {!editing && <Button onClick={() => setEditing("new")}>Add person</Button>}
      </div>
      <Notice>{error}</Notice>
      {editing && <PersonForm key={editing.id ?? "new"} person={editing === "new" ? null : editing}
        isSelf={editing.id === user.id} onDone={() => { setEditing(null); reload(); }} />}
      <Card>
        <Table head={["Name", "Email", "Role", "Status", ""]}>
          {data?.map((p) => (
            <tr key={p.id}>
              <Cell className="font-medium">{p.full_name}</Cell><Cell>{p.email}</Cell>
              <Cell className="capitalize">{p.role}</Cell>
              <Cell>{p.is_active ? "Active" : <Badge className="bg-slate-100 text-slate-600">Cannot sign in</Badge>}</Cell>
              <Cell className="text-right">
                <button type="button" className="text-indigo-700 hover:underline" onClick={() => setEditing(p)}>Edit</button>
              </Cell>
            </tr>
          ))}
        </Table>
      </Card>
    </div>
  );
}
