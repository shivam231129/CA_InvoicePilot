import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Badge, Button, Card, Notice, inputClass, money } from "../components/ui.jsx";
import { useLoad } from "../hooks/useLoad.js";
import { api } from "../services/api.js";

const NOT_A_BILL = "not_a_bill";
const REVIEW = "review";
const OCR = { little_text: "Little text", unclear: "Unclear", blank: "Blank", failed: "OCR failed" };
const place = (page) => page.group_id ?? page.assignment;

export default function Pages() {
  const { id } = useParams();
  const { data, error: loadError, loading, reload, setData } = useLoad(`/documents/${id}/pages`);
  const [moved, setMoved] = useState({}); // page number -> where staff want it
  const [added, setAdded] = useState([]); // new bills that do not exist on the server yet
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [large, setLarge] = useState(null);

  const working = data && ["uploaded", "processing"].includes(data.document.status);
  useEffect(() => {
    if (!working) return;
    const timer = setInterval(reload, 2500);
    return () => clearInterval(timer);
  }, [working, reload]);

  if (loading && !data) return <p className="py-16 text-center text-slate-500">Loading…</p>;
  if (!data) return <Notice>{loadError}</Notice>;

  const { document, summary, bills, pages } = data;
  const where = (page) => moved[page.page_number] ?? place(page);
  const within = (key) => pages.filter((p) => where(p) === key).map((p) => p.page_number);
  const dirty = Object.keys(moved).length > 0;
  const boxes = [...bills.map((b) => ({ ...b, key: b.id })), ...added.map((key) => ({ key, isNew: true }))];

  function move(page, key) {
    let target = key;
    if (key === "new") {
      target = `new-${Date.now()}`;
      setAdded((a) => [...a, target]);
    }
    setMoved(({ [page.page_number]: _, ...rest }) => (target === place(page) ? rest : { ...rest, [page.page_number]: target }));
  }
  const reset = () => { setMoved({}); setAdded([]); };

  async function run(task) {
    setBusy(true);
    setError("");
    try { setData(await task()); return true; } catch (e) { setError(e.message); return false; } finally { setBusy(false); }
  }

  async function save() {
    const wanted = boxes.map((b) => within(b.key)).filter((numbers) => numbers.length);
    const same = (a, b) => a.length === b.length && a.every((n, i) => n === b[i]);
    const replaced = bills.filter((b) => !wanted.some((w) => same(w, b.pages)));
    const read = wanted.filter((w) => !bills.some((b) => same(w, b.pages))).length;
    const lost = replaced.flatMap((b) => b.invoices).filter((i) => i.worked_on);
    const question = [
      read ? `${read} ${read === 1 ? "bill" : "bills"} will be read again. This can use AI credit.` : "No bill needs to be read again.",
      lost.length ? `Corrections already made to ${lost.map((i) => i.invoice_number ?? "(no number)").join(", ")} will be lost.` : ""];
    if (!window.confirm(`Save these pages?\n\n${question.filter(Boolean).join("\n\n")}`)) return;
    if (await run(() => api.put(`/documents/${id}/pages`, {
      version: data.version, bills: wanted, not_a_bill: within(NOT_A_BILL), discard_changes: lost.length > 0 }))) reset();
  }

  const act = (bill, action) => run(() => api.post(`/documents/${id}/bills/${bill.id}/${action}`));
  const review = pages.filter((p) => where(p) === REVIEW);
  const blanks = review.filter((p) => p.ocr_status === "blank");
  const tile = (page) => (
    <PageTile key={page.page_number} page={page} documentId={id} value={where(page)} boxes={boxes} changed={page.page_number in moved}
      disabled={busy || working} onMove={(key) => move(page, key)} onOpen={() => setLarge(page.page_number)} />);

  return (
    <div className="space-y-6 pb-20">
      <div>
        <Link to="/upload" className="text-sm text-indigo-700 hover:underline">← All documents</Link>
        <h1 className="mt-1 break-words text-2xl font-semibold">{document.original_filename}</h1>
        <p className="text-sm text-slate-600">{document.client_name}</p>
        {!working && bills.some((b) => b.invoices.length > 0) && (
          <Link to={`/review/${bills.find((b) => b.invoices.length > 0).invoices[0].id}`}
            className="mt-3 inline-block rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700">Review bills one by one</Link>)}
      </div>
      <Notice>{error || loadError}</Notice>
      <Summary summary={summary} working={working} reading={pages.length < summary.total_pages} />
      {pages.length === 0 && !working && (
        <Notice tone="info">This file was not split into pages. That is done for PDFs of more than one page.</Notice>)}

      {review.length > 0 && !working && (
        <Card title={`Pages in no bill (${review.length})`} actions={blanks.length > 0 && (
          <Button kind="secondary" disabled={busy} onClick={() => setMoved((m) => ({
            ...m, ...Object.fromEntries(blanks.map((p) => [p.page_number, NOT_A_BILL])) }))}>
            Mark {blanks.length} blank as not a bill</Button>)}>
          <p className="mb-3 text-sm text-slate-600">Choose the bill each page belongs to, or “Not a bill”.</p>
          <Tiles>{review.map(tile)}</Tiles>
        </Card>
      )}
      {boxes.map((bill, i) => (
        <Card key={bill.key} title={<span id={bill.key}>{bill.isNew ? `Bill ${i + 1} (new)` : `Bill ${bill.position}`}</span>}
          actions={!bill.isNew && <Badge status={bill.status === "waiting" ? "uploaded" : bill.status} />}>
          {bill.certainty === "check" && (
            <Notice tone="warning" className="mb-3">
              <p><b>Check these pages.</b> {bill.reason}</p>
              <Button kind="secondary" className="mt-2" disabled={busy || dirty} onClick={() => act(bill, "confirm")}>These pages are right</Button>
            </Notice>)}
          {bill.status === "failed" && (
            <Notice className="mb-3">
              <p>{bill.error_message}</p>
              <span className="mt-2 flex gap-2">
                <Button kind="secondary" disabled={busy || dirty} onClick={() => act(bill, "reread")}>Try again</Button>
                <Button kind="secondary" disabled={busy || dirty} onClick={() => act(bill, "manual")}>Type it in</Button>
              </span>
            </Notice>)}
          {bill.invoices?.map((invoice) => (
            <p key={invoice.id} className="mb-3 flex flex-wrap items-center gap-3 text-sm">
              <Link to={`/review/${invoice.id}`} className="font-medium text-indigo-700 hover:underline">
                {invoice.invoice_number ?? "Invoice with no number"}</Link>
              <span>{invoice.supplier_name}</span><span>{money(invoice.total_amount)}</span><Badge status={invoice.status} />
            </p>))}
          <Tiles>{pages.filter((p) => where(p) === bill.key).map(tile)}</Tiles>
          {within(bill.key).length === 0 && <p className="text-sm text-slate-500">No pages. This bill is removed when you save.</p>}
        </Card>
      ))}
      {within(NOT_A_BILL).length > 0 && (
        <Card title="Not a bill"><Tiles>{pages.filter((p) => where(p) === NOT_A_BILL).map(tile)}</Tiles></Card>)}

      {dirty && (
        <div className="fixed inset-x-0 bottom-0 z-10 flex flex-wrap items-center justify-center gap-3 border-t border-slate-200 bg-white p-3 text-sm shadow-lg">
          {Object.keys(moved).length} {Object.keys(moved).length === 1 ? "page" : "pages"} changed
          <Button disabled={busy} onClick={save}>{busy ? "Saving…" : "Save pages"}</Button>
          <Button kind="secondary" disabled={busy} onClick={reset}>Undo</Button>
        </div>)}
      {large && (
        <div role="dialog" aria-label={`Page ${large}`} className="fixed inset-0 z-20 overflow-auto bg-slate-900/80 p-4">
          <div className="mx-auto max-w-4xl">
            <Button kind="secondary" autoFocus onClick={() => setLarge(null)} onKeyDown={(e) => e.key === "Escape" && setLarge(null)}>Close page {large}</Button>
            <img src={`/api/v1/documents/${id}/pages/${large}`} alt={`Page ${large}`} className="mt-3 w-full bg-white" />
          </div>
        </div>)}
    </div>
  );
}

const Tiles = (props) => <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 xl:grid-cols-5" {...props} />;

function Summary({ summary, working, reading }) {
  const failures = summary.failures + summary.ocr_failed.length;
  const tiles = [
    ["Pages uploaded", summary.total_pages], ["Pages read by OCR", summary.pages_read], ["Bills found", summary.invoices_detected],
    ["Pages in bills", summary.pages_in_invoices], ["Pages in no bill", summary.unidentified.length, true], ["Failures", failures, true]];
  return (
    <div className="space-y-3">
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
        {tiles.map(([label, value, bad]) => (
          <div key={label} className={`rounded-xl border p-4 ${bad && value && !reading ? "border-amber-300 bg-amber-50" : "border-slate-200 bg-white"}`}>
            <p className="text-2xl font-semibold">{value}</p>
            <p className="text-sm text-slate-600">{label}</p>
          </div>))}
      </div>
      {working
        ? <Notice tone="info">{reading ? `Reading page ${Math.min(summary.pages_read + summary.ocr_failed.length + 1, summary.total_pages)} of ${summary.total_pages}…`
          : `Reading the bills: ${summary.waiting} left…`} You can leave this page; the work goes on.</Notice>
        : summary.problems.length > 0
          ? <Notice tone="warning">{summary.problems.map((p) => <p key={p}>{p}.</p>)}</Notice>
          : summary.invoices_detected > 0 && <Notice tone="success">
              Every page is accounted for{summary.not_a_bill.length > 0 && ` (${summary.not_a_bill.length} marked as not a bill)`}.</Notice>}
    </div>
  );
}

function PageTile({ page, documentId, value, boxes, changed, disabled, onMove, onOpen }) {
  return (
    <div className={`rounded-lg border p-2 ${changed ? "border-indigo-400 bg-indigo-50" : page.certainty === "check" ? "border-amber-300" : "border-slate-200"}`}>
      <button type="button" className="block h-44 w-full overflow-hidden bg-slate-100" onClick={onOpen} aria-label={`Open page ${page.page_number}`}>
        <img src={`/api/v1/documents/${documentId}/pages/${page.page_number}?small=true`} alt="" loading="lazy" className="w-full" />
      </button>
      <p className="mt-2 flex items-center justify-between text-sm font-medium">
        Page {page.page_number}
        {OCR[page.ocr_status] && <Badge className="bg-amber-100 text-amber-900">{OCR[page.ocr_status]}</Badge>}
      </p>
      <select aria-label={`Where page ${page.page_number} belongs`} className={`mt-1 ${inputClass}`} value={value} disabled={disabled}
        onChange={(e) => onMove(e.target.value)}>
        {boxes.map((b, i) => <option key={b.key} value={b.key}>Bill {b.isNew ? `${i + 1} (new)` : b.position}</option>)}
        <option value="new">New bill…</option>
        <option value={NOT_A_BILL}>Not a bill</option>
        <option value={REVIEW}>Needs checking</option>
      </select>
      {page.reason && !changed && <p className="mt-1 text-xs text-amber-900">{page.reason}</p>}
    </div>
  );
}
