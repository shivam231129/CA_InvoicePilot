import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import TaxCard from "../components/TaxCard.jsx";
import DocumentPreview from "../components/DocumentPreview.jsx";
import { Badge, Button, Card, Notice, day, inputClass, money, time } from "../components/ui.jsx";
import { useAuth } from "../hooks/useAuth.jsx";
import { useLoad } from "../hooks/useLoad.js";
import { api } from "../services/api.js";

const FIELDS = [
  ["invoice_number", "Invoice number"], ["invoice_date", "Invoice date", "date"],
  ["supplier_name", "Supplier name"], ["supplier_gstin", "Supplier GSTIN"],
  ["supplier_pan", "Supplier PAN"], ["irn", "IRN (e-invoice)"],
  ["buyer_name", "Buyer name"], ["buyer_gstin", "Buyer GSTIN"],
  ["place_of_supply", "Place of supply"], ["currency", "Currency"],
  ["discount_amount", "Trade discount", "money"],
  ["taxable_amount", "Taxable value", "money"], ["cgst_amount", "CGST", "money"],
  ["sgst_amount", "SGST / UTGST", "money"], ["igst_amount", "IGST", "money"],
  ["cess_amount", "Cess", "money"], ["tcs_amount", "TCS", "money"],
  ["round_off_amount", "Round off (+ or −)", "money"],
  ["total_amount", "Invoice total", "money"], ["ledger_name", "Tally ledger (optional)"],
];
const CHOICES = [
  ["invoice_type", "Type", [["purchase", "Purchase"], ["sales", "Sales"]]],
  ["document_type", "Document", [["invoice", "Tax invoice"], ["bill_of_supply", "Bill of supply"],
    ["retail_receipt", "Retail receipt"], ["unregistered_bill", "Unregistered bill"], ["credit_note", "Credit note"], ["debit_note", "Debit note"]]],
  ["reverse_charge", "Reverse charge", [[false, "No"], [true, "Yes"]]],
  ["is_sez", "SEZ supply", [[false, "No"], [true, "Yes"]]],
];
// The three editable tables: columns are [field, label, width].
const LISTS = {
  items: { title: "Line items", empty: "No line items were read. They are optional.", columns: [
    ["description", "Description", "min-w-44"], ["hsn_sac", "HSN/SAC", "min-w-24"], ["quantity", "Qty", "min-w-24"], ["unit", "Unit", "min-w-20"],
    ["unit_price", "Rate", "min-w-32"], ["discount_amount", "Discount", "min-w-24"], ["tax_rate", "GST %", "min-w-20"],
    ["taxable_amount", "Taxable", "min-w-28"], ["cgst_amount", "CGST", "min-w-24"], ["sgst_amount", "SGST", "min-w-24"],
    ["igst_amount", "IGST", "min-w-24"], ["cess_amount", "Cess", "min-w-20"], ["total_amount", "Total", "min-w-28"]] },
  tax_lines: { title: "Tax by rate", empty: "No tax table was read.", columns: [
    ["hsn_sac", "HSN/SAC", "min-w-24"], ["tax_rate", "GST %", "min-w-20"], ["taxable_amount", "Taxable", "min-w-28"],
    ["cgst_amount", "CGST", "min-w-24"], ["sgst_amount", "SGST", "min-w-24"], ["igst_amount", "IGST", "min-w-24"],
    ["cess_amount", "Cess", "min-w-20"]] },
  charges: { title: "Freight and other charges", empty: "No separate charges.", columns: [
    ["label", "Charge", "min-w-40"], ["amount", "Amount before GST", "min-w-28"],
    ["is_taxable", "GST applies?", "min-w-28", [["", "Not clear"], [true, "Yes"], [false, "No, added after tax"]]],
    ["tax_rate", "GST %", "min-w-20"]] },
};
const OPEN = ["pending_review", "corrected", "returned"];
const DECIDED = ["approved", "rejected", "exported"];

const toForm = (invoice) => ({
  ...Object.fromEntries(CHOICES.map(([f]) => [f, invoice[f]])),
  ...Object.fromEntries(FIELDS.map(([f]) => [f, invoice[f] ?? ""])),
  ...Object.fromEntries(Object.entries(LISTS).map(([name, { columns }]) =>
    [name, invoice[name].map((row) => Object.fromEntries(columns.map(([f]) => [f, row[f] ?? ""])))])),
});
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

/** A select whose options may be true, false or text. */
function Select({ options, value, onChange, ...props }) {
  return (
    <select {...props} className={inputClass} value={String(value)}
      onChange={(e) => onChange(options.find(([v]) => String(v) === e.target.value)[0])}>
      {options.map(([v, text]) => <option key={String(v)} value={String(v)}>{text}</option>)}
    </select>
  );
}

function RowsCard({ name, rows, editable, busy, onChange }) {
  const { title, empty, columns } = LISTS[name];
  const setCell = (row, field, value) => onChange(rows.map((r, i) => (i === row ? { ...r, [field]: value } : r)));
  return (
    <Card title={title} actions={editable && (
      <Button kind="secondary" disabled={busy} aria-label={`Add to ${title}`}
        onClick={() => onChange([...rows, Object.fromEntries(columns.map(([f]) => [f, ""]))])}>Add line</Button>)}>
      {rows.length ? (
        <fieldset disabled={!editable || busy} className="min-w-0">
          <div className="overflow-x-auto"><table className="w-full text-left text-xs">
            <thead><tr>{columns.map(([f, label]) => <th key={f} className="p-1 font-medium text-slate-500">{label}</th>)}<th /></tr></thead>
            <tbody>
              {rows.map((row, n) => (
                <tr key={n}>
                  {columns.map(([f, label, width, options]) => {
                    const props = { "aria-label": `${title}: ${label}, line ${n + 1}`, value: row[f] };
                    return (
                      <td key={f} className={`p-1 ${width}`}>
                        {options ? <Select {...props} options={options} onChange={(v) => setCell(n, f, v)} />
                          : <input {...props} className={inputClass} onChange={(e) => setCell(n, f, e.target.value)} />}
                      </td>
                    );
                  })}
                  <td>{editable && (
                    <button type="button" aria-label={`${title}: remove line ${n + 1}`} className="px-2 text-red-700"
                      onClick={() => onChange(rows.filter((_, i) => i !== n))}>✕</button>)}</td>
                </tr>
              ))}
            </tbody>
          </table></div>
        </fieldset>
      ) : <p className="text-sm text-slate-500">{empty}</p>}
    </Card>
  );
}

/** Table corrections become one entry per changed cell. */
function cellChanges(c) {
  if (!LISTS[c.field]) return [c];
  const before = c.from ?? [], after = c.to ?? [];
  return Array.from({ length: Math.max(before.length, after.length) }).flatMap((_, n) =>
    LISTS[c.field].columns
      .map(([f, label]) => ({ label: `${c.label}, line ${n + 1}, ${label}`, from: before[n]?.[f] ?? null, to: after[n]?.[f] ?? null }))
      .filter((cell) => cell.from !== cell.to));
}

// Read from the bill but not used by the app's checks or exports. Fields shown elsewhere are left out.
const MORE = {
  invoice_details: ["due_date", "supply_type", "purchase_order_number", "e_invoice_number", "acknowledgement_number", "acknowledgement_date"],
  seller: ["trade_name", "address", "state", "phone", "email"],
  buyer: ["trade_name", "address", "state", "pan", "phone", "email"],
  payment_details: ["subtotal", "amount_paid", "balance_due", "payment_mode", "bank_name", "account_number", "ifsc_code", "upi_id"],
  tds_information: ["tds_section_mentioned", "tds_rate", "tds_amount", "tds_description"],
};
function MoreDetails({ details }) {
  const rows = Object.entries(MORE).flatMap(([section, names]) => names.map((name) => {
    const label = `${["seller", "buyer"].includes(section) ? `${section} ` : ""}${name.replace("_mentioned", "").replaceAll("_", " ")}`
      .replace(/\b(tds|ifsc|upi|pan)\b/g, (word) => word.toUpperCase());
    return [label[0].toUpperCase() + label.slice(1), details[section]?.[name]];
  })).filter(([, value]) => ["string", "number"].includes(typeof value) && value !== "");
  if (!rows.length) return null;
  return (
    <Card title="Other details on the bill">
      <dl className="grid gap-x-4 gap-y-2 text-sm sm:grid-cols-2">
        {rows.map(([label, value]) => (
          <div key={label} className="min-w-0"><dt className="text-slate-500">{label}</dt><dd className="break-words">{value}</dd></div>
        ))}
      </dl>
    </Card>
  );
}

function HistoryEntry({ entry }) {
  const show = (value) => (value === null || value === "" ? "blank" : value === true ? "Yes" : value === false ? "No" : value);
  return (
    <li className="border-l-2 border-slate-200 pl-3">
      <p>{entry.summary}</p>
      <p className="text-xs text-slate-500">{entry.user_name ?? "System"}, {time(entry.created_at)}</p>
      {entry.details.model && <p className="text-xs text-slate-500">Read by {entry.details.model}</p>}
      {entry.details.corrections?.flatMap(cellChanges).map((c) => (
        <p key={c.label} className="mt-1 text-xs text-slate-600">
          {c.label}: <s>{show(c.from)}</s> → <b>{show(c.to)}</b>
        </p>
      ))}
      {entry.details.accepted_errors?.map((e) => <p key={e} className="mt-1 text-xs text-red-700">Accepted: {e}</p>)}
    </li>
  );
}

function Editor({ invoice, onChange, reload, unsaved }) {
  const { user, canReview } = useAuth();
  const navigate = useNavigate();
  const [form, setForm] = useState(() => toForm(invoice));
  const [comment, setComment] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const saved = toForm(invoice);
  const dirty = !same(form, saved);
  const editable = OPEN.includes(invoice.status);

  useEffect(() => {
    unsaved.current = dirty;
    return () => { unsaved.current = false; };
  }, [dirty, unsaved]);

  useEffect(() => {
    if (!dirty) return;
    const warn = (event) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  const set = (field, value) => setForm((f) => ({ ...f, [field]: value }));

  async function run(action) {
    setBusy(true);
    setError("");
    try { await action(); } catch (e) { setError(e.message); } finally { setBusy(false); }
  }

  const save = () => run(async () => {
    const body = { version: invoice.version };
    for (const field of Object.keys(form)) if (!same(form[field], saved[field])) body[field] = form[field];
    onChange(await api.patch(`/invoices/${invoice.id}`, body));
  });
  const decide = (decision) => run(async () =>
    onChange(await api.post(`/invoices/${invoice.id}/decision`, { version: invoice.version, decision, comment })));
  const decideDuplicate = (id, status) => run(async () => {
    await api.post(`/duplicates/${id}`, { status });
    await reload();
  });

  // Reads the document again and opens the new result. Only offered before anyone has made changes.
  const readAgain = () => run(async () => {
    const id = invoice.document.id;
    if (invoice.page_group_id) { // one bill of a longer file: the other bills are left alone
      const find = (data) => data.bills.find((b) => b.id === invoice.page_group_id);
      await api.post(`/documents/${id}/bills/${invoice.page_group_id}/reread`);
      for (let tries = 0; tries < 120; tries += 1) {
        await new Promise((done) => setTimeout(done, 1500));
        const bill = find(await api.get(`/documents/${id}/pages`));
        if (bill?.status === "extracted") {
          navigate(`/review/${bill.invoices[0].id}`, { replace: true });
          return;
        }
        if (bill?.status !== "waiting" && bill?.status !== "processing") break;
      }
      navigate(`/upload/${id}`);
      return;
    }
    await api.post(`/documents/${id}/reread`);
    for (let tries = 0; tries < 120; tries += 1) {
      await new Promise((done) => setTimeout(done, 1500));
      const { documents } = await api.get(`/documents?client_id=${invoice.client_id}&limit=200`);
      const document = documents.find((d) => d.id === id);
      if (!document || document.status === "failed") break;
      if (document.status === "extracted") {
        navigate(`/review/${document.invoice_ids[0]}`, { replace: true });
        return;
      }
    }
    navigate("/upload"); // shows the reason and a "Try again" link
  });

  const remove = () => {
    const count = invoice.document.invoice_ids.length;
    if (window.confirm(`Delete ${invoice.document.original_filename} and ${count > 1 ? `ALL ${count} bills` : "everything"} read from it?\n\nThis cannot be undone.`)) {
      run(async () => {
        await api.delete(`/documents/${invoice.document.id}`);
        navigate("/review", { replace: true });
      });
    }
  };

  const issuesFor = (field) => invoice.issues.filter((i) => i.field_name === field);
  const general = invoice.issues.filter((i) => !FIELDS.some(([f]) => f === i.field_name));
  const generalTone = (issue) => (issue.severity === "error" ? "error" : "warning");
  const original = invoice.extracted_data?.fields ?? {};
  const confidence = invoice.extracted_data?.confidence ?? {};

  return (
    <div className="space-y-5">
      <Notice>{error}</Notice>
      {invoice.version === 1 && invoice.status === "pending_review" && (
        <div className="flex flex-wrap items-center gap-3 text-sm text-slate-600">
          <Button kind="secondary" disabled={busy || dirty} onClick={readAgain}>
            {busy ? "Please wait…" : user.engine === "claude" ? "Read again with AI" : "Read again"}
          </Button>
          {user.engine === "claude" ? "Replaces the details below. Uses AI credit." : "AI reading is off."}
        </div>
      )}
      {invoice.duplicate_matches.map((d) => (
        <Notice key={d.id} tone={d.status === "open" ? "warning" : "info"}>
          <p>
            <b>{{ open: "Possible duplicate", confirmed: "Confirmed duplicate", dismissed: "Not a duplicate" }[d.status]}</b>{" "}
            of <Link to={`/review/${d.other_id}`} className="underline">{d.other_number ?? "an invoice with no number"}</Link>{" "}
            ({day(d.other_date)}, {money(d.other_total)}, {d.other_status.replace("_", " ")}). {d.reason}.
          </p>
          {editable && (
            <div className="mt-2 flex gap-2">
              {d.status === "open" ? <>
                <Button kind="secondary" disabled={busy || dirty} onClick={() => decideDuplicate(d.id, "confirmed")}>It is a duplicate</Button>
                <Button kind="secondary" disabled={busy || dirty} onClick={() => decideDuplicate(d.id, "dismissed")}>Not a duplicate</Button>
              </> : <Button kind="secondary" disabled={busy || dirty} onClick={() => decideDuplicate(d.id, "open")}>Change</Button>}
            </div>
          )}
        </Notice>
      ))}

      <Card title="Invoice details" actions={<Badge status={invoice.status} />}>
        <fieldset disabled={!editable || busy} className="grid gap-x-4 gap-y-3 sm:grid-cols-2">
          {CHOICES.map(([field, label, options]) => (
            <label key={field} className="text-sm">
              <span className="mb-1 block font-medium text-slate-700">{label}</span>
              <Select options={options} value={form[field]} onChange={(v) => set(field, v)} />
            </label>
          ))}
          {FIELDS.map(([field, label, kind]) => {
            const issues = issuesFor(field);
            const worst = issues.some((i) => i.severity === "error") ? "error" : issues.length ? "warning" : "";
            const changed = field in original && (original[field] ?? "") !== (invoice[field] ?? "");
            return (
              <div key={field} className="text-sm">
                <label htmlFor={field} className="mb-1 flex justify-between gap-2 font-medium text-slate-700">
                  {label}
                  {!changed && ["high", "medium", "low"].includes(confidence[field]) && (
                    <span className="text-xs font-normal text-slate-500" title="The reader's own estimate, not a measured accuracy">
                      {confidence[field]} confidence
                    </span>
                  )}
                </label>
                <input id={field} value={form[field]} type={kind === "date" ? "date" : "text"}
                  inputMode={kind === "money" ? "decimal" : undefined}
                  aria-describedby={issues.length ? `${field}-issues` : undefined}
                  onChange={(e) => set(field, e.target.value)}
                  className={`${inputClass} ${kind === "money" ? "tabular-nums" : ""} ${worst === "error" ? "border-red-500! bg-red-50" : worst ? "border-amber-500! bg-amber-50" : ""}`} />
                <div id={`${field}-issues`}>
                  {issues.map((i) => (
                    <p key={i.code} className={`mt-1 text-xs ${i.severity === "error" ? "text-red-700" : "text-amber-800"}`}>{i.message}</p>
                  ))}
                </div>
                {changed && <p className="mt-1 text-xs text-slate-500">Originally read as: {original[field] ?? "blank"}</p>}
              </div>
            );
          })}
        </fieldset>
        {general.map((i) => <Notice key={i.message} tone={generalTone(i)} className="mt-3">{i.message}</Notice>)}
      </Card>

      {Object.keys(LISTS).map((name) => (
        <RowsCard key={name} name={name} rows={form[name]} editable={editable} busy={busy}
          onChange={(rows) => set(name, rows)} />
      ))}

      {invoice.extracted_data?.details && <MoreDetails details={invoice.extracted_data.details} />}

      {invoice.invoice_type === "purchase" && invoice.status !== "rejected" && (
        <TaxCard key={invoice.duplicate_matches.map((d) => d.status).join()} invoice={invoice} dirty={dirty} onSaved={reload} />
      )}

      <Card title="Decision">
        {dirty ? (
          <div className="flex flex-wrap items-center gap-2">
            <Button disabled={busy} onClick={save}>Save corrections</Button>
            <Button kind="secondary" disabled={busy} onClick={() => setForm(saved)}>Undo changes</Button>
            <span className="text-sm text-slate-600">Save before you decide.</span>
          </div>
        ) : !canReview ? (
          <p className="text-sm text-slate-600">A manager or administrator approves this invoice.</p>
        ) : (
          <div className="space-y-3">
            <label className="block text-sm">
              <span className="mb-1 block font-medium text-slate-700">Comment</span>
              <textarea rows={2} maxLength={1000} value={comment} onChange={(e) => setComment(e.target.value)} className={inputClass} />
              <span className="text-xs text-slate-500">
                {DECIDED.includes(invoice.status) ? "Needed to reopen."
                  : invoice.errors ? "Needed for every decision, because this invoice still has errors."
                    : "Needed to return or reject."}
              </span>
            </label>
            <div className="flex flex-wrap gap-2">
              {editable ? <>
                <Button kind="success" disabled={busy || invoice.duplicates > 0 || (invoice.errors > 0 && !comment.trim())}
                  onClick={() => decide("approved")}>Approve</Button>
                <Button kind="secondary" disabled={busy || !comment.trim()} onClick={() => decide("returned")}>Return for correction</Button>
                <Button kind="danger" disabled={busy || !comment.trim()} onClick={() => decide("rejected")}>Reject</Button>
              </> : <Button kind="secondary" disabled={busy || !comment.trim()} onClick={() => decide("reopened")}>Reopen</Button>}
            </div>
            {editable && invoice.duplicates > 0 && (
              <p className="text-sm text-amber-800">Decide on the possible duplicates above before approving.</p>
            )}
          </div>
        )}
      </Card>

      {canReview && (
        <Card title="Delete this bill">
          <p className="mb-3 text-sm text-slate-600">
            {["approved", "exported"].includes(invoice.status)
              ? "This bill is approved or exported. Reopen it above first, then you can delete it."
              : "Removes the uploaded file and everything read from it, including any other invoice in the same file. This cannot be undone."}
          </p>
          <Button kind="danger" disabled={busy || ["approved", "exported"].includes(invoice.status)} onClick={remove}>Delete bill</Button>
        </Card>
      )}

      <Card title="History">
        <ul className="space-y-3 text-sm">{invoice.history.map((h) => <HistoryEntry key={h.id} entry={h} />)}</ul>
      </Card>
    </div>
  );
}

/** Goes through the bills one by one: those of the same file, else those of the list it was opened from. */
function BillSteps({ ids, id, sameFile, unsaved, state }) {
  const navigate = useNavigate();
  const index = ids.indexOf(id);
  const open = (to) => {
    if (unsaved.current && !window.confirm("Your corrections to this bill are not saved. Leave it anyway?")) return;
    navigate(`/review/${ids[to]}`, { replace: true, state });
    window.scrollTo(0, 0);
  };
  return (
    <nav aria-label="Bills" className="sticky top-0 z-10 flex items-center gap-3 rounded-xl border border-slate-200 bg-white p-2 text-sm shadow-sm">
      <Button kind="secondary" disabled={index === 0} onClick={() => open(index - 1)}>← Previous</Button>
      <span className="whitespace-nowrap font-medium">Bill {index + 1} of {ids.length}</span>
      {sameFile && (
        <span className="hidden min-w-0 flex-1 gap-1 overflow-x-auto sm:flex">
          {ids.map((other, n) => (
            <button key={other} type="button" aria-label={`Open bill ${n + 1}`} aria-current={n === index ? "page" : undefined}
              onClick={() => n !== index && open(n)}
              className={`h-8 min-w-8 shrink-0 rounded-md px-2 ${n === index ? "bg-indigo-600 text-white" : "text-slate-600 hover:bg-slate-100"}`}>{n + 1}</button>
          ))}
        </span>)}
      <span className="ml-auto"><Button disabled={index === ids.length - 1} onClick={() => open(index + 1)}>Next →</Button></span>
    </nav>
  );
}

export default function InvoiceDetail() {
  const { id } = useParams();
  const { state } = useLocation();
  const unsaved = useRef(false);
  const { data, error, loading, reload, setData } = useLoad(`/invoices/${id}`);
  if (loading && data?.id !== id) return <p className="py-16 text-center text-slate-500">Loading…</p>;
  if (!data) return <Notice>{error}</Notice>;
  const sameFile = data.document.invoice_ids.length > 1;
  const ids = sameFile ? data.document.invoice_ids : state?.ids ?? [];
  const steps = ids.length > 1 && ids.includes(data.id);
  return (
    <div className="space-y-4">
      {steps && <BillSteps ids={ids} id={data.id} sameFile={sameFile} unsaved={unsaved} state={state} />}
      <div>
        <Link to="/review" className="text-sm text-indigo-700 hover:underline">← All invoices</Link>
        <h1 className="mt-1 text-2xl font-semibold">{data.invoice_number ?? "Invoice with no number"}</h1>
        <p className="text-sm text-slate-600">{data.client_name}</p>
        {data.page_group_id && (
          <p className="text-sm text-slate-600">
            Page {data.page_numbers.join(", ")} of {data.document.original_filename}.{" "}
            <Link to={`/upload/${data.document.id}`} className="text-indigo-700 hover:underline">Check or change its pages</Link>
          </p>)}
      </div>
      <Notice>{error}</Notice>
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <div className={`lg:sticky ${steps ? "lg:top-18 lg:h-[calc(100vh-5.5rem)]" : "lg:top-4 lg:h-[calc(100vh-2rem)]"}`}><DocumentPreview key={data.id} document={data.document} pages={data.page_numbers} /></div>
        <Editor key={`${data.id}-${data.version}`} invoice={data} onChange={setData} reload={reload} unsaved={unsaved} />
      </div>
    </div>
  );
}
