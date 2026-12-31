import { useState } from "react";
import { useAuth } from "../hooks/useAuth.jsx";
import { useLoad } from "../hooks/useLoad.js";
import { api } from "../services/api.js";
import { MATCH, NATURES, TDS_EXCLUDED, itcChoices, monthName } from "./taxLabels.js";
import { Badge, Button, Card, Field, Notice, money } from "./ui.jsx";

const plain = (value) => (value == null ? "" : String(Number(value)));

function Why({ reasons }) {
  if (!reasons.length) return null;
  return <ul className="mt-2 list-disc space-y-1 pl-5 text-xs text-slate-600">{reasons.map((r) => <li key={r}>{r}</li>)}</ul>;
}

const Part = ({ title, children }) => (
  <div className="border-t border-slate-200 pt-4 first:border-0 first:pt-0">
    <h3 className="mb-2 text-sm font-semibold">{title}</h3>
    {children}
  </div>
);

function TaxForm({ invoice, tax, disabled, onSaved }) {
  const { canReview } = useAuth();
  const { suggestion: s, review } = tax;
  const start = review ?? { ...s, claim_percent: 100, rcm_value: null, note: "" };
  const [form, setForm] = useState({
    itc: start.itc, claim_percent: plain(start.claim_percent), rcm: start.rcm, rcm_rate: plain(start.rcm_rate),
    rcm_value: start.rcm_value ?? tax.value, rcm_interstate: start.rcm_interstate, tds_nature: start.tds_nature,
    tds_rate: plain(start.tds_rate), tds_value: start.tds_value ?? "", note: start.note ?? "",
  });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const set = (field) => (e) => setForm({ ...form, [field]: e.target.value });
  const flag = (field) => (e) => setForm({ ...form, [field]: e.target.value === "yes" });
  const tds = (Number(String(form.tds_value).replaceAll(",", "")) * Number(form.tds_rate)) / 100;
  const cash = (Number(String(form.rcm_value).replaceAll(",", "")) * Number(form.rcm_rate)) / 100;

  async function save() {
    setBusy(true);
    setError("");
    try {
      await api.put(`/tax/invoices/${invoice.id}`, { ...form, version: invoice.version });
      onSaved();
    } catch (e) {
      setError(e.message);
      setBusy(false);
    }
  }

  return (
    <fieldset disabled={disabled || busy || !canReview} className="space-y-4">
      <Notice>{error}</Notice>
      <Part title="Input tax credit">
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label={`Credit of ${money(tax.tax)} on this bill`} value={form.itc} onChange={set("itc")}>
            {itcChoices(invoice.document_type).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </Field>
          {form.itc === "claim" && (
            <Field label="Part to claim, %" inputMode="decimal" value={form.claim_percent} onChange={set("claim_percent")}
              hint="Less than 100 for part private or part blocked use" />
          )}
        </div>
        <Why reasons={s.itc_reasons} />
      </Part>
      <Part title="Reverse charge">
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Client pays the GST?" value={form.rcm ? "yes" : "no"} onChange={flag("rcm")}>
            <option value="no">No</option><option value="yes">Yes</option>
          </Field>
          {form.rcm && <>
            <Field label="GST rate, %" inputMode="decimal" value={form.rcm_rate} onChange={set("rcm_rate")} />
            <Field label="Value in rupees" inputMode="decimal" value={form.rcm_value} onChange={set("rcm_value")} />
            <Field label="Type of GST" value={form.rcm_interstate ? "yes" : "no"} onChange={flag("rcm_interstate")}
              hint={cash > 0 ? `${money(cash)} to pay in cash` : undefined}>
              <option value="no">CGST and SGST</option><option value="yes">IGST</option>
            </Field>
          </>}
        </div>
        <Why reasons={s.rcm_reasons} />
      </Part>
      <Part title="TDS">
        {s.tds_excluded && <Badge className="mb-2 bg-amber-100 text-amber-900">{TDS_EXCLUDED}</Badge>}
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Kind of payment" value={form.tds_nature} onChange={set("tds_nature")}>
            {Object.entries(NATURES).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </Field>
          {form.tds_nature !== "none" && <>
            <Field label="Deduct on (blank if below the limit)" inputMode="decimal" value={form.tds_value} onChange={set("tds_value")} />
            <Field label="TDS rate, %" inputMode="decimal" value={form.tds_rate} onChange={set("tds_rate")}
              hint={tds > 0 ? `${money(tds)} to deduct` : undefined} />
          </>}
        </div>
        <Why reasons={s.tds_reasons} />
      </Part>
      <Field label="Note (needed when you change a suggestion)" maxLength={1000} value={form.note} onChange={set("note")} />
      {canReview
        ? <Button disabled={disabled || busy} onClick={save}>{review ? "Save tax decision" : "Confirm tax"}</Button>
        : <p className="text-sm text-slate-600">A manager or administrator confirms the tax.</p>}
    </fieldset>
  );
}

/** The CA's decisions on one purchase. `dirty` means the bill has unsaved corrections. */
export default function TaxCard({ invoice, dirty, onSaved }) {
  const { data, error, reload } = useLoad(`/tax/invoices/${invoice.id}`);
  const [turn, setTurn] = useState(0);
  if (!data) return error ? <Card title="Tax decision"><Notice>{error}</Notice></Card> : null;
  const filed = data.gstr2b;
  const saved = async () => { await reload(); setTurn((n) => n + 1); onSaved(); };
  return (
    <Card title="Tax decision" actions={
      <Badge className={data.review ? "bg-emerald-100 text-emerald-800" : "bg-amber-100 text-amber-900"}>
        {data.review ? "Confirmed" : "Suggested, not confirmed"}
      </Badge>}>
      <div className="space-y-4">
        {data.outdated && <Notice tone="warning">The bill was corrected after the tax was confirmed. Check and confirm again.</Notice>}
        {dirty && <Notice tone="info">Save the corrections above first. The suggestions use the saved figures.</Notice>}
        <div className="text-sm">
          <span className="mr-2 text-slate-600">GSTR-2B{filed.period ? `, ${monthName(filed.period)}` : ""}:</span>
          <Badge className={MATCH[filed.status][1]}>{MATCH[filed.status][0]}</Badge>
          <Why reasons={filed.differences ?? []} />
        </div>
        <TaxForm key={turn} invoice={invoice} tax={data} disabled={dirty} onSaved={saved} />
        <p className="text-xs text-slate-500">Suggestions come from fixed rules and the words on the bill. The reviewer is responsible for the decision.</p>
      </div>
    </Card>
  );
}
