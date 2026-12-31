import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Badge, Card, Cell, Field, Notice, Pager, Table, day, money, statusLabel } from "../components/ui.jsx";
import { useLoad } from "../hooks/useLoad.js";
import { query } from "../services/api.js";

const LIMIT = 25;
const STATUSES = ["pending_review", "corrected", "returned", "approved", "rejected", "exported"];

export default function Review() {
  const [params, setParams] = useSearchParams();
  const clients = useLoad("/clients");
  const filters = {
    status: params.get("status") ?? "open", client_id: params.get("client_id") ?? "",
    invoice_type: params.get("invoice_type") ?? "", flag: params.get("flag") ?? "", q: params.get("q") ?? "",
  };
  const offset = Number(params.get("offset")) || 0;
  const { data, error } = useLoad(`/invoices${query({ ...filters, limit: LIMIT, offset })}`);
  const update = (changes) => setParams({ ...filters, ...changes }, { replace: true });

  const [search, setSearch] = useState(filters.q);
  useEffect(() => {
    if (search === filters.q) return;
    const timer = setTimeout(() => update({ q: search }), 300);
    return () => clearTimeout(timer);
  });

  const filter = (name, label, options) => (
    <Field label={label} value={filters[name]} onChange={(e) => update({ [name]: e.target.value })}>
      {options.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
    </Field>
  );
  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-semibold">Review invoices</h1>
      <Card>
        <div className="mb-4 grid gap-3 sm:grid-cols-3 lg:grid-cols-5">
          {filter("status", "Status", [["open", "Waiting for a decision"], ["", "All"], ...STATUSES.map((s) => [s, statusLabel(s)])])}
          {filter("client_id", "Client", [["", "All clients"], ...(clients.data ?? []).map((c) => [c.id, c.name])])}
          {filter("invoice_type", "Type", [["", "All"], ["purchase", "Purchase"], ["sales", "Sales"]])}
          {filter("flag", "Flags", [["", "Any"], ["errors", "Has errors"], ["duplicates", "Possible duplicate"], ["clean", "No flags"]])}
          <Field label="Search" type="search" value={search} placeholder="Number, party or GSTIN"
            onChange={(e) => setSearch(e.target.value)} />
        </div>
        <Notice>{error}</Notice>
        <Table head={["Invoice", "Party", "Client", "Date", "Total", "Flags", "Status"]}
          empty={data?.total === 0 && "No invoices match these filters."}>
          {data?.invoices.map((i) => (
            <tr key={i.id} className="hover:bg-slate-50">
              <Cell className="font-medium">
                <Link to={`/review/${i.id}`} state={{ ids: data.invoices.map((other) => other.id) }} className="text-indigo-700 hover:underline">{i.invoice_number ?? "No number"}</Link>
                <span className="block text-xs font-normal capitalize text-slate-500">{i.invoice_type}</span>
              </Cell>
              <Cell>{(i.invoice_type === "purchase" ? i.supplier_name : i.buyer_name) ?? "–"}</Cell>
              <Cell>{i.client_name}</Cell>
              <Cell className="whitespace-nowrap">{day(i.invoice_date)}</Cell>
              <Cell className="whitespace-nowrap tabular-nums">{money(i.total_amount, i.currency)}</Cell>
              <Cell className="space-x-1">
                {i.errors > 0 && <Badge className="bg-red-100 text-red-800">{i.errors} {i.errors === 1 ? "error" : "errors"}</Badge>}
                {i.duplicates > 0 && <Badge className="bg-orange-100 text-orange-900">Duplicate?</Badge>}
                {i.warnings > 0 && <Badge className="bg-amber-100 text-amber-900">{i.warnings} to check</Badge>}
              </Cell>
              <Cell><Badge status={i.status} /></Cell>
            </tr>
          ))}
        </Table>
        <Pager offset={offset} limit={LIMIT} total={data?.total ?? 0} onChange={(o) => update({ offset: o })} />
      </Card>
    </div>
  );
}
