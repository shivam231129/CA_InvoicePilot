import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import TallyParties from "../components/TallyParties.jsx";
import { Button, Card, Cell, Field, Notice, Table, time } from "../components/ui.jsx";
import { useAuth } from "../hooks/useAuth.jsx";
import { useLoad } from "../hooks/useLoad.js";
import { api } from "../services/api.js";

const FORMATS = { xlsx: "Excel (.xlsx)", csv: "CSV", tally_xml: "TallyPrime XML" };

function TallySteps({ check, clientId, busy, onMasters, reload }) {
  const { canReview } = useAuth();
  const [accounts, setAccounts] = useState(false);
  return (
    <>
      {check.skipped.length > 0 && (
        <Notice tone="warning">
          <p className="font-medium">Left out of the Tally file, and kept as approved:</p>
          <ul className="mt-1 list-disc pl-5">
            {check.skipped.map((s) => (
              <li key={s.id}><Link className="underline" to={`/review/${s.id}`}>{s.invoice_number ?? "No number"}</Link>: {s.reason}</li>
            ))}
          </ul>
        </Notice>
      )}
      <Card title="Step 1. Match suppliers and customers to Tally ledgers">
        <TallyParties clientId={clientId} parties={check.parties} onSaved={reload} />
      </Card>
      <Card title="Step 2. Create missing ledgers in Tally">
        <p className="text-sm text-slate-600">
          {check.new_parties
            ? `${check.new_parties} new ${check.new_parties === 1 ? "party" : "parties"} to create. Import this file in Tally first, under Masters.`
            : "No new parties to create. Skip this step if the ledgers below are in Tally."}
        </p>
        {check.ledgers.length > 0 && (
          <p className="mt-2 text-sm text-slate-600">
            These ledgers must also be in Tally: <b>{check.ledgers.join(", ")}</b>. If a name is different in Tally, change it under Clients, Edit, Tally ledger names.
          </p>
        )}
        <label className="mt-3 flex items-center gap-2 text-sm">
          <input type="checkbox" checked={accounts} onChange={(e) => setAccounts(e.target.checked)} />
          Also create the purchase, sales, tax and round off ledgers (only for a new Tally company)
        </label>
        <Button kind="secondary" className="mt-3" disabled={busy || !canReview || (!check.new_parties && !accounts)}
          onClick={() => onMasters(accounts)}>Download new ledgers</Button>
      </Card>
    </>
  );
}

export default function Export() {
  const clients = useLoad("/clients");
  const log = useLoad("/exports");
  const [form, setForm] = useState({
    format: "xlsx", client_id: "", invoice_type: "", date_from: "", date_to: "", include_exported: false });
  const [count, setCount] = useState(null);
  const [message, setMessage] = useState(null);
  const [busy, setBusy] = useState(false);
  const [check, setCheck] = useState(null);
  const [turn, setTurn] = useState(0); // goes up to check again
  const set = (field) => (e) =>
    setForm({ ...form, [field]: e.target.type === "checkbox" ? e.target.checked : e.target.value });
  const body = Object.fromEntries(Object.entries(form).map(([k, v]) => [k, v === "" ? null : v]));
  const key = JSON.stringify(body);

  useEffect(() => {
    let current = true;
    setCount(null);
    api.post("/exports/preview", JSON.parse(key)).then(
      (r) => current && setCount(r.count),
      (e) => current && setMessage({ tone: "error", text: e.message }));
    return () => { current = false; };
  }, [key, log.data]);

  const tally = form.format === "tally_xml" && form.client_id !== "";
  useEffect(() => {
    let current = true;
    setCheck(null);
    if (tally) {
      api.post("/exports/tally/check", JSON.parse(key)).then(
        (r) => current && setCheck(r),
        (e) => current && setMessage({ tone: "error", text: e.message }));
    }
    return () => { current = false; };
  }, [key, tally, turn, log.data]);

  async function download(path, content, note) {
    setBusy(true);
    setMessage(null);
    try {
      const name = await api.download(path, content);
      setMessage({ tone: "success", text: `Downloaded ${name}. ${note}` });
      log.reload();
      setTurn((n) => n + 1);
    } catch (e) {
      setMessage({ tone: "error", text: e.message });
    }
    setBusy(false);
  }

  const needsClient = form.format === "tally_xml" && !form.client_id;
  const unmapped = check?.parties.filter((p) => !p.mapped).length ?? 0;
  const blocked = needsClient || (tally && (!check?.ready || unmapped > 0));
  const status = needsClient ? "Choose a client for Tally."
    : count === null || (tally && !check) ? "Counting…"
      : unmapped ? `Match ${unmapped} ${unmapped === 1 ? "party" : "parties"} in step 1 first.`
        : tally ? `${check.ready} ${check.ready === 1 ? "voucher" : "vouchers"} ready.`
          : `${count} ${count === 1 ? "invoice matches" : "invoices match"}.`;
  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-semibold">Export approved invoices</h1>
      <Card>
        <div className="grid gap-4 sm:grid-cols-3">
          <Field label="Format" value={form.format} onChange={set("format")}>
            {Object.entries(FORMATS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </Field>
          <Field label="Client" value={form.client_id} onChange={set("client_id")}>
            <option value="">All clients</option>
            {clients.data?.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </Field>
          <Field label="Type" value={form.invoice_type} onChange={set("invoice_type")}>
            <option value="">Purchase and sales</option><option value="purchase">Purchase</option><option value="sales">Sales</option>
          </Field>
          <Field label="Invoice date from" type="date" value={form.date_from} onChange={set("date_from")} />
          <Field label="Invoice date to" type="date" value={form.date_to} onChange={set("date_to")} />
          <label className="flex items-center gap-2 self-end py-2 text-sm">
            <input type="checkbox" checked={form.include_exported} onChange={set("include_exported")} />
            Include invoices already exported
          </label>
        </div>
        {form.format === "tally_xml" && (
          <Notice tone="warning" className="mt-4">
            Back up the Tally company first. For the first time, try the files in a test company.
          </Notice>
        )}
        <div className="mt-4 flex flex-wrap items-center gap-4">
          <Button disabled={busy || !count || blocked}
            onClick={() => download("/exports", body, "These invoices are now marked as exported.")}>
            {tally ? "Step 3. Export vouchers" : "Export"}
          </Button>
          <span className="text-sm text-slate-600">
            {status}
          </span>
        </div>
        <Notice tone={message?.tone} className="mt-4">{message?.text}</Notice>
      </Card>
      {tally && check && count > 0 && (
        <TallySteps check={check} clientId={form.client_id} busy={busy} reload={() => setTurn((n) => n + 1)}
          onMasters={(accounting_ledgers) => download("/exports/tally/masters",
            { client_id: form.client_id, accounting_ledgers }, "Import it in Tally under Masters, before the vouchers.")} />
      )}
      <Card title="Recent exports">
        <Notice>{log.error}</Notice>
        <Table head={["When", "By", "Format", "Invoices"]} empty={log.data?.length === 0 && "Nothing exported yet."}>
          {log.data?.map((e) => (
            <tr key={e.id}>
              <Cell>{time(e.created_at)}</Cell><Cell>{e.user_name}</Cell>
              <Cell>{FORMATS[e.export_format]}</Cell><Cell>{e.invoice_count}</Cell>
            </tr>
          ))}
        </Table>
      </Card>
    </div>
  );
}
