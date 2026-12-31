import { useState } from "react";
import { Link } from "react-router-dom";
import { Button, Card, Cell, Field, Notice, Table, time } from "../components/ui.jsx";
import { useLoad } from "../hooks/useLoad.js";
import { query } from "../services/api.js";

const LIMIT = 50;

export default function Activity() {
  const [q, setQ] = useState("");
  const [offset, setOffset] = useState(0);
  const { data, error } = useLoad(`/activity${query({ q, limit: LIMIT, offset })}`);
  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-semibold">Activity</h1>
      <Card>
        <Field label="Search" type="search" value={q} className="mb-4 max-w-sm"
          onChange={(e) => { setQ(e.target.value); setOffset(0); }} />
        <Notice>{error}</Notice>
        <Table head={["When", "Who", "What"]} empty={data?.length === 0 && "Nothing found."}>
          {data?.map((a) => (
            <tr key={a.id}>
              <Cell className="whitespace-nowrap">{time(a.created_at)}</Cell>
              <Cell>{a.user_name ?? "System"}</Cell>
              <Cell>{a.has_invoice
                ? <Link to={`/review/${a.entity_id}`} className="text-indigo-700 hover:underline">{a.summary}</Link> : a.summary}</Cell>
            </tr>
          ))}
        </Table>
        <div className="mt-4 flex justify-end gap-2">
          <Button kind="secondary" disabled={!offset} onClick={() => setOffset(offset - LIMIT)}>Newer</Button>
          <Button kind="secondary" disabled={(data?.length ?? 0) < LIMIT} onClick={() => setOffset(offset + LIMIT)}>Older</Button>
        </div>
      </Card>
    </div>
  );
}
