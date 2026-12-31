import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { ITC, MATCH, NATURES, TDS_EXCLUDED, monthName } from "../components/taxLabels.js";
import { Badge, Button, Card, Cell, Field, Notice, Table, day, money, time } from "../components/ui.jsx";
import { useAuth } from "../hooks/useAuth.jsx";
import { useLoad } from "../hooks/useLoad.js";
import { api } from "../services/api.js";

const TABS = { summary: "Summary", tax: "Tax decisions", matching: "GSTR-2B match", reverse: "Reverse charge", tds: "TDS", sales: "GSTR-1" };
const HEADS = ["igst", "cgst", "sgst", "cess"];
const Num = (props) => <Cell {...props} className="whitespace-nowrap text-right tabular-nums" />;
const Bill = ({ row }) => <Link className="text-indigo-700 hover:underline" to={`/review/${row.id}`}>{row.number ?? "No number"}</Link>;
const Yes = ({ ok }) => (
  <Badge className={ok ? "bg-emerald-100 text-emerald-800" : "bg-amber-100 text-amber-900"}>{ok ? "Confirmed" : "Not confirmed"}</Badge>
);

function lastMonth() {
  const now = new Date();
  const d = new Date(now.getFullYear(), now.getMonth() - 1, 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

function Summary({ data, open }) {
  const { credit, outward } = data;
  const reverse = data.reverse.filter((r) => r.confirmed);
  const total = (field) => reverse.reduce((sum, r) => sum + Number(r[field]), 0);
  const rows = [
    ["3.1(a)", "Taxable sales", outward.taxed.taxable, outward.taxed],
    ["3.1(b)", "Exports and SEZ", outward.zero_rated.taxable, outward.zero_rated],
    ["3.1(c)", "Nil-rated and exempt sales", outward.nil.taxable, null],
    ["3.1(d)", "Purchases on reverse charge, paid in cash", total("rcm_value"), Object.fromEntries(HEADS.map((h) => [h, total(h)]))],
    ["4(A)(3)", "Credit on reverse charge", null, credit.a3],
    ["4(A)(5)", "All other credit, from GSTR-2B", null, credit.a5],
    ["4(B)(1)", "Reversed for good (blocked)", null, credit.b1],
    ["4(B)(2)", "Held for now", null, credit.b2],
    ["4(C)", "Net credit", null, credit.net],
    ["4(D)(2)", "Not available as per GSTR-2B", null, credit.d2],
  ];
  return (
    <>
      <Card title="What needs attention">
        {data.attention.length === 0 && <p className="text-sm text-slate-600">Nothing is open for this month.</p>}
        <ul className="divide-y divide-slate-100 text-sm">
          {data.attention.map((a) => (
            <li key={a.text} className="flex items-start gap-3 py-2">
              <span className="min-w-8 rounded bg-amber-100 px-2 py-0.5 text-center font-medium text-amber-900">{a.count}</span>
              <span className="grow">{a.text}</span>
              {a.tab === "settings" ? <Link className="whitespace-nowrap text-indigo-700 hover:underline" to="/clients">Clients</Link>
                : a.tab === "review" ? <Link className="whitespace-nowrap text-indigo-700 hover:underline" to={`/review?status=open&client_id=${data.client.id}`}>Bills</Link>
                  : <button type="button" className="text-indigo-700 hover:underline" onClick={() => open(a.tab)}>Open</button>}
            </li>
          ))}
        </ul>
      </Card>
      <Card title="GSTR-3B working">
        <p className="mb-3 text-sm text-slate-600">
          Approved bills and confirmed tax only. Not included: credit held in an earlier month and claimed now, rules 37, 42 and 43, interest, and imports of goods.
        </p>
        <Table head={["Table", "Details", "Taxable value", "IGST", "CGST", "SGST", "Cess"]}>
          {rows.map(([code, label, value, tax]) => (
            <tr key={code} className={code === "4(C)" ? "bg-slate-50 font-semibold" : ""}>
              <Cell className="whitespace-nowrap">{code}</Cell><Cell className="min-w-52">{label}</Cell>
              <Num>{value == null ? "" : money(value)}</Num>
              {HEADS.map((h) => <Num key={h}>{tax ? money(tax[h]) : ""}</Num>)}
            </tr>
          ))}
        </Table>
      </Card>
    </>
  );
}

function Decisions({ data, reload }) {
  const { canReview } = useAuth();
  const [message, setMessage] = useState(null);
  const [busy, setBusy] = useState(false);
  const clear = data.reviews.filter((r) => !r.review && r.suggestion.sure && !Number(r.suggestion.tds_value));
  async function accept() {
    setBusy(true);
    try {
      const { confirmed } = await api.post("/tax/accept", {
        client_id: data.client.id, period: data.period.slice(0, 7), invoice_ids: clear.map((r) => r.id) });
      setMessage({ tone: "success", text: `Confirmed ${confirmed} ${confirmed === 1 ? "bill" : "bills"}.` });
      await reload();
    } catch (e) { setMessage({ tone: "error", text: e.message }); }
    setBusy(false);
  }
  return (
    <Card title="Tax decisions on purchases" actions={canReview && clear.length > 0 && (
      <Button disabled={busy} onClick={accept}>Confirm {clear.length} clear {clear.length === 1 ? "bill" : "bills"}</Button>)}>
      <p className="mb-3 text-sm text-slate-600">
        Clear bills are plain goods purchases with nothing to judge. Open the others to decide.
      </p>
      <Notice tone={message?.tone} className="mb-3">{message?.text}</Notice>
      <Table head={["Bill", "Supplier", "Date", "GST", "Credit", "Why", "Reverse charge", "Kind of payment", ""]}
        empty={data.reviews.length === 0 && "No purchases in this month."}>
        {data.reviews.map((r) => {
          const use = r.review ?? r.suggestion;
          return (
            <tr key={r.id}>
              <Cell><Bill row={r} /></Cell><Cell className="min-w-36">{r.party ?? "–"}</Cell><Cell className="whitespace-nowrap">{day(r.date)}</Cell>
              <Num>{money(r.tax, r.currency)}</Num>
              <Cell className="min-w-28">{ITC[use.itc]}{r.review && use.itc === "claim" && Number(use.claim_percent) < 100 && ` ${Number(use.claim_percent)}%`}</Cell>
              <Cell className="min-w-64 text-xs text-slate-600">{r.review?.note ?? r.suggestion.itc_reasons[0]}</Cell>
              <Cell>{use.rcm ? "Yes" : "No"}</Cell><Cell className="min-w-40">{r.suggestion.tds_excluded ? TDS_EXCLUDED : NATURES[use.tds_nature]}</Cell>
              <Cell><Yes ok={!!r.review} /></Cell>
            </tr>
          );
        })}
      </Table>
    </Card>
  );
}

function Matching({ data, reload }) {
  const { canReview } = useAuth();
  const [message, setMessage] = useState(null);
  const [busy, setBusy] = useState(false);
  const [show, setShow] = useState("");
  const { statement, matching } = data;
  const counts = Object.entries(MATCH).map(([k, [label]]) => [k, label, matching.filter((r) => r.status === k).length]).filter(([, , n]) => n);

  async function run(action, done) {
    setBusy(true);
    setMessage(null);
    try {
      const result = await action();
      setMessage({ tone: "success", text: done(result) });
      await reload();
    } catch (e) { setMessage({ tone: "error", text: e.message }); }
    setBusy(false);
  }
  const upload = (e) => {
    const [file] = e.target.files;
    e.target.value = "";
    if (!file) return;
    const body = new FormData();
    body.append("client_id", data.client.id);
    body.append("period", data.period.slice(0, 7));
    body.append("file", file);
    run(() => api.post("/tax/gstr2b", body), (r) => `Read ${r.rows} rows from ${file.name}.`);
  };
  const link = (row, invoice_id) => run(
    () => api.post("/tax/gstr2b/link", { entry_id: row.entry_id, invoice_id }), () => (invoice_id ? "Linked." : "Unlinked."));

  return (
    <Card title="GSTR-2B against the bills">
      <div className="mb-4 flex flex-wrap items-center gap-4 text-sm">
        <label className={`cursor-pointer rounded-lg bg-indigo-600 px-3.5 py-2 font-medium text-white hover:bg-indigo-700 has-focus-visible:outline-2 has-focus-visible:outline-indigo-400 ${busy || !data.client.gstin ? "pointer-events-none opacity-50" : ""}`}>
          {statement ? "Replace GSTR-2B" : "Upload GSTR-2B"}
          <input type="file" accept=".json,.xlsx" className="sr-only" disabled={busy || !data.client.gstin} onChange={upload} />
        </label>
        <span className="text-slate-600">
          {statement ? `${statement.filename}, ${statement.rows} rows, ${time(statement.uploaded_at)}`
            : `Download ${monthName(data.period)} from the GST portal (Returns, GSTR-2B), as JSON or Excel.`}
        </span>
      </div>
      <Notice tone={message?.tone} className="mb-4">{message?.text}</Notice>
      {counts.length > 0 && (
        <div className="mb-3 flex flex-wrap gap-2">
          {[["", "All", matching.length], ...counts].map(([k, label, n]) => (
            <button key={k} type="button" aria-pressed={show === k} onClick={() => setShow(k)}
              className={`rounded-full border px-3 py-1 text-xs ${show === k ? "border-indigo-600 bg-indigo-50 text-indigo-800" : "border-slate-300"}`}>
              {label} ({n})
            </button>
          ))}
        </div>
      )}
      <Table head={["Result", "Supplier", "Number", "Date", "Taxable value", "Tax", "Our bill", "Credit", ""]}
        empty={matching.length === 0 && (statement ? "This GSTR-2B has no rows." : "No GSTR-2B for this month yet.")}>
        {matching.filter((r) => !show || r.status === show).map((r) => (
          <tr key={r.entry_id ?? r.invoice.id}>
            <Cell><Badge className={MATCH[r.status][1]}>{MATCH[r.status][0]}</Badge></Cell>
            <Cell className="min-w-40">{r.party ?? "–"}<br /><span className="text-xs text-slate-500">{r.gstin}</span></Cell>
            <Cell>{r.number ?? "–"}{r.kind !== "invoice" && <><br /><span className="text-xs text-slate-500">{r.kind.replace("_", " ")}</span></>}</Cell>
            <Cell className="whitespace-nowrap">{day(r.date)}</Cell>
            <Num>{money(r.value)}</Num><Num>{money(r.tax)}</Num>
            <Cell>{r.invoice ? <Bill row={r.invoice} /> : "–"}</Cell>
            <Cell className="min-w-48 text-xs">{r.credit}{r.differences.map((d) => <p key={d} className="text-red-700">{d}</p>)}</Cell>
            <Cell>
              {canReview && r.status === "probable" && <Button kind="secondary" disabled={busy} onClick={() => link(r, r.invoice.id)}>Link</Button>}
              {canReview && r.linked && <Button kind="secondary" disabled={busy} onClick={() => link(r, null)}>Unlink</Button>}
            </Cell>
          </tr>
        ))}
      </Table>
    </Card>
  );
}

const Reverse = ({ data }) => (
  <Card title="Purchases on reverse charge">
    <p className="mb-3 text-sm text-slate-600">The client pays this GST in cash with GSTR-3B. A supplier without a GSTIN also needs a self-invoice within 30 days.</p>
    <Table head={["Bill", "Supplier", "Value", "Rate", "IGST", "CGST", "SGST", "Self-invoice", "Why", ""]}
      empty={data.reverse.length === 0 && "No reverse charge found in this month."}>
      {data.reverse.map((r) => (
        <tr key={r.id}>
          <Cell><Bill row={r} /></Cell><Cell className="min-w-36">{r.party ?? "–"}</Cell><Num>{money(r.rcm_value)}</Num>
          <Num>{r.rate == null ? "Choose" : `${Number(r.rate)}%`}</Num>
          {["igst", "cgst", "sgst"].map((h) => <Num key={h}>{money(r[h])}</Num>)}
          <Cell>{r.self_invoice ? "Needed" : "No"}</Cell><Cell className="min-w-56 text-xs text-slate-600">{r.reason}</Cell>
          <Cell><Yes ok={r.confirmed} /></Cell>
        </tr>
      ))}
    </Table>
  </Card>
);

const Tds = ({ data }) => (
  <Card title={`TDS to deduct: ${money(data.tds.filter((r) => r.confirmed).reduce((sum, r) => sum + Number(r.tds), 0))} confirmed`}>
    <p className="mb-3 text-sm text-slate-600">By bill date. If the client paid earlier, TDS was due earlier.</p>
    <Table head={["Bill", "Supplier", "PAN", "Kind and section", "So far", "Deduct on", "Rate", "TDS", ""]}
      empty={data.tds.length === 0 && "No TDS is due on this month's bills."}>
      {data.tds.map((r) => (
        <tr key={r.id}>
          <Cell><Bill row={r} /></Cell><Cell className="min-w-36">{r.party ?? "–"}</Cell><Cell>{r.pan ?? "Missing"}</Cell>
          <Cell className="min-w-52">{r.nature}<br /><span className="text-xs text-slate-500">{r.section}</span></Cell>
          <Num>{money(r.year_total)}</Num><Num>{money(r.tds_value)}</Num><Num>{Number(r.rate)}%</Num><Num>{money(r.tds)}</Num>
          <Cell><Yes ok={r.confirmed} /></Cell>
        </tr>
      ))}
    </Table>
  </Card>
);

const Sales = ({ data }) => (
  <>
    <Card title="GSTR-1 working">
      <Table head={["Section", "Bill", "Buyer", "Place of supply", "Rate", "Taxable value", "IGST", "CGST", "SGST"]}
        empty={data.gstr1.length === 0 && "No approved sales in this month."}>
        {data.gstr1.map((r) => (
          <tr key={`${r.section}-${r.id ?? r.place}-${r.rate}`}>
            <Cell className="whitespace-nowrap">{r.section}</Cell><Cell>{r.id ? <Bill row={r} /> : "Total"}</Cell>
            <Cell className="min-w-36">{r.party ?? "–"}</Cell><Cell>{r.place || "–"}</Cell><Num>{r.rate == null ? "Not clear" : `${Number(r.rate)}%`}</Num>
            <Num>{money(r.taxable)}</Num>{["igst", "cgst", "sgst"].map((h) => <Num key={h}>{money(r[h])}</Num>)}
          </tr>
        ))}
      </Table>
    </Card>
    <Card title="HSN summary">
      <Table head={["Buyers", "HSN/SAC", "Description", "Quantity", "Rate", "Taxable value", "IGST", "CGST", "SGST"]}
        empty={data.hsn.length === 0 && "Nothing to show."}>
        {data.hsn.map((r) => (
          <tr key={`${r.buyers}-${r.hsn}-${r.rate}-${r.unit}`}>
            <Cell>{r.buyers}</Cell><Cell>{r.hsn}</Cell><Cell className="min-w-40">{r.description ?? "–"}</Cell>
            <Num>{Number(r.quantity)} {r.unit}</Num><Num>{r.rate == null ? "–" : `${Number(r.rate)}%`}</Num>
            <Num>{money(r.taxable)}</Num>{["igst", "cgst", "sgst"].map((h) => <Num key={h}>{money(r[h])}</Num>)}
          </tr>
        ))}
      </Table>
    </Card>
  </>
);
const VIEWS = { summary: Summary, tax: Decisions, matching: Matching, reverse: Reverse, tds: Tds, sales: Sales };

function Month({ client, period, tab, open }) {
  const { data, error, loading, reload } = useLoad(`/tax/month?client_id=${client}&period=${period}`);
  const [message, setMessage] = useState(null);
  if (loading) return <p className="py-16 text-center text-slate-500">Loading…</p>;
  if (!data) return <Notice>{error}</Notice>;
  const View = VIEWS[tab] ?? Summary;
  async function download() {
    try {
      const name = await api.download("/tax/month/export", { client_id: client, period });
      setMessage({ tone: "success", text: `Downloaded ${name}.` });
    } catch (e) { setMessage({ tone: "error", text: e.message }); }
  }
  return (
    <>
      <Notice>{error}</Notice>
      <div className="flex flex-wrap items-center justify-between gap-3 text-sm text-slate-600">
        <span>{data.due.map((d) => `${d.what} due ${day(d.date)}`).join("  ·  ")}. GST dates are for monthly filers.</span>
        <Button kind="secondary" onClick={download}>Download working papers (Excel)</Button>
      </div>
      <Notice tone={message?.tone}>{message?.text}</Notice>
      <div className="flex gap-1 overflow-x-auto border-b border-slate-200" role="tablist">
        {Object.entries(TABS).map(([key, label]) => (
          <button key={key} type="button" role="tab" aria-selected={VIEWS[key] === View} onClick={() => open(key)}
            className={`whitespace-nowrap border-b-2 px-3 py-2 text-sm ${VIEWS[key] === View ? "border-indigo-600 font-medium text-indigo-700" : "border-transparent text-slate-600 hover:text-slate-900"}`}>
            {label}
          </button>
        ))}
      </div>
      <View data={data} reload={reload} open={open} />
    </>
  );
}

export default function TaxMonth() {
  const [params, setParams] = useSearchParams();
  const clients = useLoad("/clients");
  const client = params.get("client") ?? "";
  const period = params.get("period") ?? lastMonth();
  const tab = params.get("tab") ?? "summary";
  const go = (changes) => setParams({ client, period, tab, ...changes }, { replace: true });
  return (
    <div className="space-y-5">
      <h1 className="text-2xl font-semibold">GST and TDS</h1>
      <Notice>{clients.error}</Notice>
      <div className="grid gap-4 sm:max-w-xl sm:grid-cols-2">
        <Field label="Client" value={client} onChange={(e) => go({ client: e.target.value })}>
          <option value="">Choose a client</option>
          {clients.data?.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </Field>
        <Field label="Month" type="month" value={period} onChange={(e) => e.target.value && go({ period: e.target.value })} />
      </div>
      {client
        ? <Month key={`${client}-${period}`} client={client} period={period} tab={tab} open={(next) => go({ tab: next })} />
        : <p className="text-sm text-slate-600">Choose a client to see its credit, GSTR-2B match, reverse charge, TDS and return workings.</p>}
    </div>
  );
}
