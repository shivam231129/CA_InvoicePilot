import { Link } from "react-router-dom";
import { Card, Notice } from "../components/ui.jsx";
import { useAuth } from "../hooks/useAuth.jsx";
import { useLoad } from "../hooks/useLoad.js";

export default function Dashboard() {
  const { user } = useAuth();
  const { data, error } = useLoad("/dashboard");
  const count = (group, ...names) => names.reduce((sum, n) => sum + (data?.[group][n] ?? 0), 0);
  const tiles = data && [
    ["Waiting for review", count("invoices", "pending_review", "corrected", "returned"), "/review"],
    ["Possible duplicates", data.open_duplicates, "/review?status=&flag=duplicates"],
    ["Approved, not exported", count("invoices", "approved"), "/export"],
    ["Being read", count("documents", "uploaded", "processing"), "/upload"],
    ["Could not be read", count("documents", "failed"), "/upload?status=failed"],
  ];
  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-semibold">Dashboard</h1>
      <Notice>{error}</Notice>
      {user.engine === "local" && (
        <Notice tone="warning">
          AI reading is off. Only PDFs with real text are read, using simple patterns; scans and photos
          must be typed in. To turn AI on, add ANTHROPIC_API_KEY to the .env file and restart the backend.
        </Notice>
      )}
      {tiles && (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
          {tiles.map(([label, value, link]) => (
            <Link key={label} to={link} className="rounded-xl border border-slate-200 bg-white p-5 hover:border-indigo-400">
              <p className="text-3xl font-semibold">{value}</p>
              <p className="mt-1 text-sm text-slate-600">{label}</p>
            </Link>
          ))}
        </div>
      )}
      {data && (
        <Card title={data.total_invoices ? "So far" : "Get started"}>
          {data.total_invoices ? (
            <p className="text-sm text-slate-700">
              {data.total_invoices} invoices read, {data.corrected_invoices} needed a correction (
              {Math.round((100 * data.corrected_invoices) / data.total_invoices)}%).{" "}
              {count("invoices", "exported")} exported.
            </p>
          ) : (
            <ol className="list-decimal space-y-1 pl-5 text-sm text-slate-700">
              <li><Link className="text-indigo-700 underline" to="/clients">Add a client</Link></li>
              <li><Link className="text-indigo-700 underline" to="/upload">Upload their invoices</Link></li>
              <li><Link className="text-indigo-700 underline" to="/review">Check and approve</Link></li>
              <li><Link className="text-indigo-700 underline" to="/export">Export to Excel, CSV or Tally</Link></li>
            </ol>
          )}
        </Card>
      )}
    </div>
  );
}
