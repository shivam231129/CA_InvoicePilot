import { useEffect, useState } from "react";
import { useAuth } from "../hooks/useAuth.jsx";
import { api } from "../services/api.js";
import { Badge, Button, Cell, Notice, Table, inputClass } from "./ui.jsx";

const keyOf = (p) => p.gstin ?? `name:${p.party_name}`;

/** Which Tally ledger each supplier or customer uses. onRemove is given only on the client's own page. */
export default function TallyParties({ clientId, parties, onSaved, onRemove }) {
  const { canReview } = useAuth();
  const [edits, setEdits] = useState({});
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => setEdits({}), [parties]);

  const rows = parties.map((p) => ({ ...p, ...edits[keyOf(p)] }));
  const change = (p, values) => setEdits({ ...edits, [keyOf(p)]: { ...edits[keyOf(p)], ...values } });
  const changed = rows.filter((p) => edits[keyOf(p)] && p.in_tally !== null && p.ledger_name.trim());

  async function run(action) {
    setBusy(true);
    setError("");
    try {
      await action();
      await onSaved();
    } catch (e) { setError(e.message); }
    setBusy(false);
  }
  const save = () => run(() => api.put(`/clients/${clientId}/tally-parties`, changed.map(
    ({ party_name, gstin, ledger_name, parent_group, in_tally }) =>
      ({ party_name, gstin, ledger_name, parent_group, in_tally }))));

  return (
    <div>
      <Notice className="mb-3">{error}</Notice>
      <Table head={["Name on the invoice", "Exact ledger name in Tally", "Is it in Tally now?", ""]}
        empty={!rows.length && "No parties yet."}>
        {rows.map((p) => (
          <tr key={keyOf(p)}>
            <Cell>
              <span className="font-medium">{p.party_name}</span>
              <span className="block text-xs text-slate-500">
                {p.gstin ?? "No GSTIN"}{p.invoices ? ` · ${p.invoices} ${p.invoices === 1 ? "invoice" : "invoices"}` : ""}
              </span>
            </Cell>
            <Cell className="min-w-64">
              <input className={inputClass} maxLength={100} value={p.ledger_name} disabled={!canReview || busy}
                aria-label={`Tally ledger for ${p.party_name}`} onChange={(e) => change(p, { ledger_name: e.target.value })} />
              {p.similar_to && !p.mapped && (
                <span className="mt-1 block text-xs text-amber-800">Looks like the party that uses “{p.similar_to}”. Check before creating a new ledger.</span>
              )}
            </Cell>
            <Cell className="min-w-52">
              <select className={inputClass} value={p.in_tally === null ? "" : String(p.in_tally)} disabled={!canReview || busy}
                aria-label={`Is ${p.party_name} in Tally`} onChange={(e) => change(p, { in_tally: e.target.value === "true" })}>
                {p.in_tally === null && <option value="">Choose…</option>}
                <option value="true">Yes, already there</option>
                <option value="false">No, create it</option>
              </select>
            </Cell>
            <Cell>
              {onRemove ? canReview && (
                <button type="button" disabled={busy} className="text-sm text-red-700 hover:underline"
                  aria-label={`Remove ${p.party_name}`} onClick={() => run(() => onRemove(p))}>Remove</button>
              ) : !p.mapped && <Badge className="bg-amber-100 text-amber-900">Needs a ledger</Badge>}
            </Cell>
          </tr>
        ))}
      </Table>
      {canReview
        ? rows.length > 0 && <Button className="mt-3" disabled={busy || !changed.length} onClick={save}>Save ledger names</Button>
        : <p className="mt-3 text-sm text-slate-600">A manager or administrator can change these.</p>}
    </div>
  );
}
