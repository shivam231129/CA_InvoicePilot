import { useId } from "react";

const BUTTONS = {
  primary: "bg-indigo-600 text-white hover:bg-indigo-700",
  secondary: "border border-slate-300 bg-white text-slate-800 hover:bg-slate-50",
  danger: "border border-red-300 bg-white text-red-700 hover:bg-red-50",
  success: "bg-emerald-700 text-white hover:bg-emerald-800",
};

export function Button({ kind = "primary", className = "", type = "button", ...props }) {
  return (
    <button type={type} {...props}
      className={`rounded-lg px-3.5 py-2 text-sm font-medium disabled:cursor-not-allowed disabled:opacity-50 ${BUTTONS[kind]} ${className}`} />
  );
}

export const inputClass =
  "w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-indigo-500 focus:outline-2 focus:outline-indigo-200 disabled:bg-slate-100 disabled:text-slate-600";

export function Field({ label, hint, className = "", children, ...props }) {
  const id = useId();
  return (
    <div className={className}>
      <label htmlFor={id} className="mb-1 block text-sm font-medium text-slate-700">{label}</label>
      {children
        ? <select id={id} {...props} className={inputClass}>{children}</select>
        : <input id={id} {...props} className={inputClass} />}
      {hint && <p className="mt-1 text-xs text-slate-500">{hint}</p>}
    </div>
  );
}

const TONES = {
  error: "border-red-200 bg-red-50 text-red-800",
  warning: "border-amber-200 bg-amber-50 text-amber-900",
  success: "border-emerald-200 bg-emerald-50 text-emerald-800",
  info: "border-sky-200 bg-sky-50 text-sky-900",
};

export function Notice({ tone = "error", children, className = "" }) {
  if (!children) return null;
  return (
    <div role={tone === "error" ? "alert" : "status"}
      className={`rounded-lg border px-4 py-3 text-sm ${TONES[tone]} ${className}`}>{children}</div>
  );
}

export function Card({ title, actions, className = "", children }) {
  return (
    <section className={`rounded-xl border border-slate-200 bg-white p-5 ${className}`}>
      {(title || actions) && (
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <h2 className="font-semibold">{title}</h2>
          {actions}
        </div>
      )}
      {children}
    </section>
  );
}

const STATUS = {
  uploaded: ["Waiting", "bg-slate-100 text-slate-700"],
  processing: ["Processing", "bg-sky-100 text-sky-800"],
  extracted: ["Read", "bg-emerald-100 text-emerald-800"],
  failed: ["Failed", "bg-red-100 text-red-800"],
  pending_review: ["Needs review", "bg-amber-100 text-amber-900"],
  corrected: ["Corrected", "bg-sky-100 text-sky-800"],
  returned: ["Returned", "bg-orange-100 text-orange-900"],
  approved: ["Approved", "bg-emerald-100 text-emerald-800"],
  rejected: ["Rejected", "bg-red-100 text-red-800"],
  exported: ["Exported", "bg-indigo-100 text-indigo-800"],
};
export const statusLabel = (status) => STATUS[status]?.[0] ?? status;

export function Badge({ status, children, className }) {
  return (
    <span className={`inline-block whitespace-nowrap rounded-full px-2.5 py-0.5 text-xs font-medium ${className ?? STATUS[status]?.[1]}`}>
      {children ?? statusLabel(status)}
    </span>
  );
}

export function Table({ head, children, empty }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm">
        <thead className="border-b border-slate-200 text-xs text-slate-500">
          <tr>{head.map((h, i) => <th key={i} className="whitespace-nowrap px-3 py-2 font-medium">{h}</th>)}</tr>
        </thead>
        <tbody className="divide-y divide-slate-100">{children}</tbody>
      </table>
      {empty && <p className="py-10 text-center text-sm text-slate-500">{empty}</p>}
    </div>
  );
}
export const Cell = ({ className = "", ...props }) => <td {...props} className={`px-3 py-2.5 ${className}`} />;

export function Pager({ offset, limit, total, onChange }) {
  if (total <= limit) return null;
  return (
    <div className="mt-4 flex items-center justify-between text-sm text-slate-600">
      <span>{offset + 1}–{Math.min(offset + limit, total)} of {total}</span>
      <span className="flex gap-2">
        <Button kind="secondary" disabled={!offset} onClick={() => onChange(offset - limit)}>Previous</Button>
        <Button kind="secondary" disabled={offset + limit >= total} onClick={() => onChange(offset + limit)}>Next</Button>
      </span>
    </div>
  );
}

const rupees = new Intl.NumberFormat("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
export const money = (value, currency = "INR") =>
  value == null ? "–" : `${currency === "INR" ? "₹" : `${currency} `}${rupees.format(value)}`;
export const day = (value) => (value ? value.split("-").reverse().join("-") : "–");
export const time = (value) =>
  new Date(value).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" });
