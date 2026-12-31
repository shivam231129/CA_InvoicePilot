import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { Badge, Button, Card, Cell, Field, Notice, Pager, Table, time } from "../components/ui.jsx";
import { useAuth } from "../hooks/useAuth.jsx";
import { useLoad } from "../hooks/useLoad.js";
import { api, query } from "../services/api.js";

const LIMIT = 25;
const BATCH = 5; // small requests, so progress shows and one slow file does not hold up the rest

export default function Upload() {
  const { user, canReview } = useAuth();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const status = params.get("status") ?? "";
  const [clientId, setClientId] = useState(params.get("client") ?? "");
  const [type, setType] = useState("purchase");
  const [progress, setProgress] = useState(null);
  const [results, setResults] = useState([]);
  const [error, setError] = useState("");
  const [deleteError, setDeleteError] = useState("");
  const [offset, setOffset] = useState(0);
  const [dragging, setDragging] = useState(false);
  const picker = useRef(null);
  const clients = useLoad("/clients");
  const { data, error: listError, reload } = useLoad(`/documents${query({ status, limit: LIMIT, offset })}`);

  const working = data?.documents.some((d) => ["uploaded", "processing"].includes(d.status));
  useEffect(() => {
    if (!working) return;
    const timer = setInterval(reload, 2500);
    return () => clearInterval(timer);
  }, [working, reload]);

  async function send(list) {
    const files = [...list];
    if (!files.length || progress) return;
    if (!clientId) { setError("Choose a client first."); return; }
    setError("");
    setResults([]);
    setOffset(0);
    for (let i = 0; i < files.length; i += BATCH) {
      setProgress(`Uploading ${Math.min(i + BATCH, files.length)} of ${files.length}…`);
      const batch = files.slice(i, i + BATCH);
      const form = new FormData();
      form.append("client_id", clientId);
      form.append("invoice_type", type);
      batch.forEach((f) => form.append("files", f));
      try {
        const reply = await api.post("/documents", form);
        setResults((r) => [...r, ...reply]);
        reload();
      } catch (e) {
        setError(`${e.message} ${files.length - i} of ${files.length} files were not uploaded.`);
        break;
      }
    }
    setProgress(null);
    if (picker.current) picker.current.value = "";
  }

  async function act(path, open) {
    try {
      const document = await api.post(path);
      if (open) navigate(`/review/${document.invoice_ids[0]}`);
      else reload();
    } catch (e) { setError(e.message); }
  }

  async function remove(d) {
    const read = d.invoice_ids.length > 1 ? ` and the ${d.invoice_ids.length} invoices read from it` : " and everything read from it";
    if (!window.confirm(`Delete ${d.original_filename}${read}?\n\nThis cannot be undone.`)) return;
    setDeleteError("");
    try {
      await api.delete(`/documents/${d.id}`);
      if (data.documents.length === 1 && offset) setOffset(offset - LIMIT); // that was the last row of the page
      else reload();
    } catch (e) { setDeleteError(`${d.original_filename}: ${e.message}`); }
  }

  const saved = results.filter((r) => r.document).length;
  const problems = results.filter((r) => r.error || r.note);
  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-semibold">Upload invoices</h1>
      <Card>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Client" value={clientId} onChange={(e) => setClientId(e.target.value)}>
            <option value="">Choose a client</option>
            {clients.data?.filter((c) => c.is_active).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </Field>
          <Field label="Invoice type" value={type} onChange={(e) => setType(e.target.value)}>
            <option value="purchase">Purchase invoices</option>
            <option value="sales">Sales invoices</option>
          </Field>
        </div>
        <div onDragOver={(e) => { e.preventDefault(); setDragging(true); }} onDragLeave={() => setDragging(false)}
          onDrop={(e) => { e.preventDefault(); setDragging(false); send(e.dataTransfer.files); }}
          className={`mt-4 rounded-xl border-2 border-dashed p-8 text-center ${dragging ? "border-indigo-500 bg-indigo-50" : "border-slate-300"}`}>
          <input ref={picker} type="file" multiple hidden accept=".pdf,.jpg,.jpeg,.png"
            onChange={(e) => send(e.target.files)} />
          <Button disabled={!!progress} onClick={() => (clientId ? picker.current.click() : setError("Choose a client first."))}>
            {progress ?? "Choose files"}
          </Button>
          <p className="mt-3 text-sm text-slate-600">or drop them here. PDF (up to 100 MB and 100 pages), JPG or PNG (up to 20 MB).</p>
          <p className="mt-1 text-sm text-slate-600">One PDF may hold many bills. Each bill is found and read on its own.</p>
          <p className="mt-1 text-xs text-slate-500">
            {user.engine === "claude"
              ? "Files are sent to Anthropic's Claude AI service to be read."
              : "Files are read on this server. Nothing is sent to an AI service."}
          </p>
        </div>
        <div className="mt-4 space-y-2">
          <Notice>{error}</Notice>
          {saved > 0 && <Notice tone="success">{saved} {saved === 1 ? "file" : "files"} uploaded.</Notice>}
          {problems.map((r, i) => (
            <Notice key={i} tone={r.error ? "error" : "warning"}><b>{r.filename}</b>: {r.error ?? r.note}</Notice>
          ))}
        </div>
      </Card>
      <Card title="Documents" actions={
        <Field label="Show" value={status} className="flex items-center gap-2"
          onChange={(e) => { setOffset(0); setParams(e.target.value ? { status: e.target.value } : {}); }}>
          <option value="">All</option><option value="failed">Failed</option>
          <option value="uploaded">Waiting</option><option value="extracted">Read</option>
        </Field>}>
        <Notice>{listError || deleteError}</Notice>
        <Table head={["File", "Client", "Type", "Uploaded", "Status", ""]}
          empty={data?.total === 0 && "No documents here."}>
          {data?.documents.map((d) => (
            <tr key={d.id}>
              <Cell className="max-w-64 break-words font-medium">{d.original_filename}</Cell>
              <Cell>{d.client_name}</Cell>
              <Cell className="capitalize">{d.invoice_type}</Cell>
              <Cell className="whitespace-nowrap">{time(d.created_at)}</Cell>
              <Cell>
                <Badge status={d.status} />
                {d.status === "processing" && d.pages_read != null && (
                  <p className="mt-1 text-xs text-slate-600">
                    {d.pages_read < d.page_count ? `Page ${d.pages_read + 1} of ${d.page_count}` : `${d.invoice_ids.length} bills read so far`}</p>)}
                {d.error_message && <p className={`mt-1 text-xs ${d.status === "failed" ? "text-red-700" : "text-amber-800"}`}>{d.error_message}</p>}
              </Cell>
              <Cell className="space-x-3 whitespace-nowrap text-right text-indigo-700">
                {d.pages_read != null && (
                  <Link to={`/upload/${d.id}`} className="hover:underline">
                    {d.invoice_ids.length > 1 ? `Pages and ${d.invoice_ids.length} bills` : "Pages"}</Link>)}
                {(d.pages_read != null && d.invoice_ids.length > 1 ? [] : d.invoice_ids).map((id, i) => (
                  <Link key={id} to={`/review/${id}`} className="hover:underline">
                    Review{d.invoice_ids.length > 1 ? ` ${i + 1}` : ""}
                  </Link>
                ))}
                {d.status === "failed" && <>
                  <button type="button" className="hover:underline" onClick={() => act(`/documents/${d.id}/retry`)}>Try again</button>
                  {d.pages_read == null && (
                    <button type="button" className="hover:underline" onClick={() => act(`/documents/${d.id}/manual`, true)}>Type it in</button>)}
                </>}
                {canReview && d.status !== "processing" && (
                  <button type="button" aria-label={`Delete ${d.original_filename}`} className="text-red-700 hover:underline"
                    onClick={() => remove(d)}>Delete</button>)}
              </Cell>
            </tr>
          ))}
        </Table>
        <Pager offset={offset} limit={LIMIT} total={data?.total ?? 0} onChange={setOffset} />
      </Card>
    </div>
  );
}
