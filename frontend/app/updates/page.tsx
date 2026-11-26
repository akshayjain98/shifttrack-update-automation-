"use client";

import Link from "next/link";
import { useState } from "react";

import { Alert, Button, Card, PageHeader, StatusBadge, formatDateTime } from "@/components/common/ui";
import { useAsync } from "@/hooks/useAsync";
import { api } from "@/services/api";
import type { UpdateStatus } from "@/types";

const FILTERS: (UpdateStatus | "")[] = ["", "draft", "pending_approval", "approved", "submitted", "failed", "needs_verification"];
const PAGE = 20;

export default function UpdatesPage() {
  const [filter, setFilter] = useState<UpdateStatus | "">("");
  const [offset, setOffset] = useState(0);
  const { data, error, loading } = useAsync(
    () => api.listUpdates(`?limit=${PAGE}&offset=${offset}${filter ? `&status=${filter}` : ""}`),
    [filter, offset],
  );

  return (
    <>
      <PageHeader title="Daily updates" subtitle="Notes, generated content and submission status"
        actions={<Link href="/updates/new"><Button>New update</Button></Link>} />
      <Card>
        <div className="mb-4 flex flex-wrap gap-2">
          {FILTERS.map((f) => (
            <button key={f || "all"} onClick={() => { setFilter(f); setOffset(0); }}
              className={`rounded-full px-3 py-1 text-xs ${filter === f ? "bg-brand-600 text-white" : "bg-slate-100 text-slate-600 hover:bg-slate-200"}`}>
              {f ? f.replace(/_/g, " ") : "all"}
            </button>
          ))}
        </div>
        {error && <Alert kind="error">{error}</Alert>}
        {loading && !data ? (
          <p className="text-sm text-slate-500">Loading…</p>
        ) : data && data.items.length === 0 ? (
          <p className="text-sm text-slate-500">No updates yet. <Link href="/updates/new" className="underline">Write today&apos;s notes</Link>.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[640px] text-left text-sm">
              <thead className="text-xs uppercase text-slate-500">
                <tr><th className="py-2">Date</th><th>Summary</th><th>Status</th><th>Submitted</th></tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data?.items.map((u) => (
                  <tr key={u.id} className="hover:bg-slate-50">
                    <td className="py-2.5 font-medium"><Link href={`/updates/${u.id}`} className="hover:underline">{u.update_date}</Link></td>
                    <td className="max-w-md truncate pr-4 text-slate-600">
                      <Link href={`/updates/${u.id}`}>{(u.final_content || u.today_plan || "—").replace(/\s+/g, " ").slice(0, 110)}</Link>
                    </td>
                    <td><StatusBadge status={u.status} /></td>
                    <td className="text-slate-500">{formatDateTime(u.submitted_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {data && data.total > PAGE && (
          <div className="mt-4 flex items-center justify-between text-sm">
            <Button variant="secondary" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>Previous</Button>
            <span className="text-slate-500">{offset + 1}–{Math.min(offset + PAGE, data.total)} of {data.total}</span>
            <Button variant="secondary" disabled={offset + PAGE >= data.total} onClick={() => setOffset(offset + PAGE)}>Next</Button>
          </div>
        )}
      </Card>
    </>
  );
}
