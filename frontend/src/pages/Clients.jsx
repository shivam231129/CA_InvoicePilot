import { useState } from "react";
import { Link } from "react-router-dom";
import TallyParties from "../components/TallyParties.jsx";
import { Badge, Button, Card, Cell, Field, Notice, Table } from "../components/ui.jsx";
import { useAuth } from "../hooks/useAuth.jsx";
import { useLoad } from "../hooks/useLoad.js";
import { api } from "../services/api.js";

const LEDGERS = {
  company: "Tally company name", purchase: "Purchase with GST", purchase_exempt: "Purchase without GST",
  sales: "Sales with GST", sales_exempt: "Sales without GST", input_cgst: "Input CGST", input_sgst: "Input SGST",
  input_igst: "Input IGST", input_cess: "Input cess", output_cgst: "Output CGST",
  output_sgst: "Output SGST", output_igst: "Output IGST", output_cess: "Output cess", round_off: "Round off",
  input_tcs: "TCS on purchases", output_tcs: "TCS on sales", other_charges: "Charges after tax",
};
// Only for ledgers whose name does not follow the pattern.
const RATES = ["3", "5", "12", "18", "28", "40"];
const RATE_LEDGERS = Object.fromEntries(["purchase", "sales"].flatMap((side) =>
  RATES.map((rate) => [`${side}_${rate}`, `${side === "purchase" ? "Purchase" : "Sales"} ${rate}%`])));
const ALL_LEDGERS = { ...LEDGERS, ...RATE_LEDGERS };

function SavedParties({ clientId }) {
  const { data, error, reload } = useLoad(`/clients/${clientId}/tally-parties`);
  return (
    <Card title="Suppliers and customers in Tally">
      <p className="mb-3 text-sm text-slate-600">New names are added on the Export page, when you choose Tally.</p>
      <Notice>{error}</Notice>
      {data && <TallyParties clientId={clientId} parties={data} onSaved={reload}
        onRemove={(p) => api.delete(`/clients/${clientId}/tally-parties/${p.id}`)} />}
    </Card>
  );
}

function ClientForm({ client, onDone }) {
  const [error, setError] = useState("");
  const defaults = useLoad("/clients/ledger-defaults").data ?? {};

  async function submit(event) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const body = Object.fromEntries(["name", "gstin", "pan", "email", "phone"].map((f) => [f, form.get(f)]));
    body.tally_ledgers = Object.fromEntries(Object.keys(ALL_LEDGERS).map((k) => [k, form.get(`ledger_${k}`)]));
    for (const f of ["deducts_tds", "turnover_over_10cr"]) body[f] = form.get(f);
    if (client) body.is_active = form.get("is_active") === "yes";
    try {
      await (client ? api.patch(`/clients/${client.id}`, body) : api.post("/clients", body));
      onDone();
    } catch (e) { setError(e.message); }
  }

  return (
    <Card title={client ? `Edit ${client.name}` : "New client"}>
      <form onSubmit={submit} className="space-y-4">
        <Notice>{error}</Notice>
        <div className="grid gap-4 sm:grid-cols-3">
          <Field label="Business name" name="name" required maxLength={200} defaultValue={client?.name} />
          <Field label="GSTIN" name="gstin" maxLength={20} defaultValue={client?.gstin ?? ""} />
          <Field label="PAN" name="pan" maxLength={12} defaultValue={client?.pan ?? ""} />
          <Field label="Email" name="email" type="email" defaultValue={client?.email ?? ""} />
          <Field label="Phone" name="phone" maxLength={20} defaultValue={client?.phone ?? ""} />
          <Field label="Must deduct TDS?" name="deducts_tds" defaultValue={String(client?.deducts_tds ?? "")}
            hint="Companies, firms and trusts: yes. Individuals and HUFs: only above ₹1 crore turnover, or ₹50 lakh for a profession">
            <option value="">Not decided</option><option value="true">Yes</option><option value="false">No</option>
          </Field>
          <Field label="Turnover above ₹10 crore last year?" name="turnover_over_10cr" defaultValue={String(client?.turnover_over_10cr ?? "")}
            hint="Decides TDS on purchases of goods">
            <option value="">Not decided</option><option value="true">Yes</option><option value="false">No</option>
          </Field>
          {client && (
            <Field label="Status" name="is_active" defaultValue={client.is_active ? "yes" : "no"}>
              <option value="yes">Active</option><option value="no">Inactive</option>
            </Field>
          )}
        </div>
        <details>
          <summary className="cursor-pointer text-sm font-medium text-indigo-700">Tally ledger names</summary>
          <p className="my-2 text-xs text-slate-500">
            Must match the ledgers in this client's Tally company exactly. Leave blank to use the name shown.
            {" {rate} "} becomes the GST rate: 18 in a purchase, sales or IGST name, 9 in a CGST or SGST name.
            Use a name without it to put every rate in one ledger.
          </p>
          <div className="grid gap-3 sm:grid-cols-4">
            {Object.entries(LEDGERS).map(([key, label]) => (
              <Field key={key} label={label} name={`ledger_${key}`} maxLength={100}
                placeholder={defaults[key]} defaultValue={client?.tally_ledgers[key] ?? ""} />
            ))}
          </div>
          <p className="mb-2 mt-4 text-xs text-slate-500">Different name for one rate? Fill in only those.</p>
          <div className="grid gap-3 sm:grid-cols-6">
            {Object.entries(RATE_LEDGERS).map(([key, label]) => (
              <Field key={key} label={label} name={`ledger_${key}`} maxLength={100}
                defaultValue={client?.tally_ledgers[key] ?? ""} />
            ))}
          </div>
        </details>
        <div className="flex gap-2">
          <Button type="submit">Save client</Button>
          <Button kind="secondary" onClick={onDone}>Cancel</Button>
        </div>
      </form>
    </Card>
  );
}

function DeleteClient({ client, onDone }) {
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await api.post(`/clients/${client.id}/delete`, { confirm_name: name });
      onDone();
    } catch (e) { setError(e.message); setBusy(false); }
  }

  return (
    <Card title="Delete this client">
      <form onSubmit={submit} className="space-y-3">
        <Notice>{error}</Notice>
        <p className="text-sm text-slate-600">
          Deletes {client.name} with all {client.document_count} uploaded documents, their invoices (approved ones too), GST and
          TDS work and Tally settings. This cannot be undone. To keep the records and only stop uploads, set the status to Inactive instead.
        </p>
        <Field label={`Type "${client.name}" to confirm`} value={name} autoComplete="off" className="max-w-sm"
          onChange={(e) => setName(e.target.value)} />
        <Button type="submit" kind="danger" disabled={busy || name.trim() !== client.name}>Delete client and all its data</Button>
      </form>
    </Card>
  );
}

export default function Clients() {
  const { canReview, isAdmin } = useAuth();
  const { data, error, reload } = useLoad("/clients");
  const [editing, setEditing] = useState(null); // null, "new" or a client
  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold">Clients</h1>
        {canReview && !editing && <Button onClick={() => setEditing("new")}>Add client</Button>}
      </div>
      <Notice>{error}</Notice>
      {editing && (
        <ClientForm key={editing.id ?? "new"} client={editing === "new" ? null : editing}
          onDone={() => { setEditing(null); reload(); }} />
      )}
      {editing?.id && <SavedParties key={`parties-${editing.id}`} clientId={editing.id} />}
      {editing?.id && isAdmin && (
        <DeleteClient key={`delete-${editing.id}`} client={editing} onDone={() => { setEditing(null); reload(); }} />
      )}
      <Card>
        <Table head={["Name", "GSTIN", "PAN", "Documents", "To review", ""]}
          empty={data?.length === 0 && "No clients yet."}>
          {data?.map((c) => (
            <tr key={c.id}>
              <Cell className="font-medium">
                {c.name} {!c.is_active && <Badge className="bg-slate-100 text-slate-600">Inactive</Badge>}
              </Cell>
              <Cell>{c.gstin ?? "–"}</Cell>
              <Cell>{c.pan ?? "–"}</Cell>
              <Cell>{c.document_count}</Cell>
              <Cell>{c.to_review}</Cell>
              <Cell className="space-x-4 whitespace-nowrap text-right text-indigo-700">
                {c.is_active && <Link to={`/upload?client=${c.id}`} className="hover:underline">Upload</Link>}
                <Link to={`/review?status=&client_id=${c.id}`} className="hover:underline">Invoices</Link>
                <Link to={`/tax?client=${c.id}`} className="hover:underline">GST and TDS</Link>
                {canReview && <button type="button" className="hover:underline" onClick={() => setEditing(c)}>Edit</button>}
              </Cell>
            </tr>
          ))}
        </Table>
      </Card>
    </div>
  );
}
