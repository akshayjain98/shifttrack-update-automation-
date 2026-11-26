"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

import { ExecutionView } from "@/components/automation/ExecutionView";
import { Alert, Button, Card, Modal, PageHeader, StatusBadge, formatDateTime } from "@/components/common/ui";
import { useAsync } from "@/hooks/useAsync";
import { api } from "@/services/api";
import type { Execution, ExecutionType } from "@/types";

const TYPES: (ExecutionType | "")[] = ["", "submit", "scheduled", "run", "fill", "inspect", "login"];
const PAGE = 25;

function HistoryInner() {
  const router = useRouter();
  const params = useSearchParams();
  const selectedId = params.get("execution");
  const [type, setType] = useState<ExecutionType | "">("");
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState<Execution | null>(null);
  const { data, error, loading } = useAsync(
    () => api.history(`?limit=${PAGE}&offset=${offset}${type ? `&execution_type=${type}` : ""}`),
    [type, offset],
  );

  useEffect(() => {
    if (!selectedId) return setSelected(null);
    api.execution(selectedId).then(setSelected).catch(() => setSelected(null));
  }, [selectedId]);

  const open = (id: string) => router.push(`/history?execution=${id}`, { scroll: false });
  const close = () => router.push("/history", { scroll: false });

  return (
    <>
      <PageHeader title="History" subtitle="Every automation run, with steps, screenshots and errors" />
      <Card>
        <div className="mb-4 flex flex-wrap gap-2">
          {TYPES.map((t) => (
            <button key={t || "all"} onClick={() => { setType(t); setOffset(0); }}
              className={`rounded-full px-3 py-1 text-xs ${type === t ? "bg-brand-600 text-white" : "bg-slate-100 text-slate-600 hover:bg-slate-200"}`}>
              {t || "all"}
            </button>
          ))}
        </div>
        {error && <Alert kind="error">{error}</Alert>}
        {loading && !data ? <p className="text-sm text-slate-500">Loading…</p> : data?.items.length === 0 ? (
          <p className="text-sm text-slate-500">No executions yet.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[760px] text-left text-sm">
              <thead className="text-xs uppercase text-slate-500">
                <tr><th className="py-2">Started</th><th>Type</th><th>Update</th><th>Summary</th><th>Status</th><th>Error</th></tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data?.items.map((e) => (
                  <tr key={e.id} className="cursor-pointer hover:bg-slate-50" onClick={() => open(e.id)}>
                    <td className="whitespace-nowrap py-2.5">{formatDateTime(e.started_at)}</td>
                    <td className="capitalize">{e.execution_type}<span className="ml-1 text-xs text-slate-400">{e.trigger !== "manual" ? `(${e.trigger})` : ""}</span></td>
                    <td>{e.daily_update_id ? <Link onClick={(ev) => ev.stopPropagation()} className="underline" href={`/updates/${e.daily_update_id}`}>{e.update_date}</Link> : "—"}</td>
                    <td className="max-w-xs truncate text-slate-600">{e.update_summary || "—"}</td>
                    <td><StatusBadge status={e.execution_status} /></td>
                    <td className="max-w-xs truncate text-red-700">{e.error_message || ""}</td>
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
      <Modal open={!!selected} title="Execution details" onClose={close}>
        {selected && <ExecutionView execution={selected} />}
        <div className="mt-4 flex justify-end"><Button variant="secondary" onClick={close}>Close</Button></div>
      </Modal>
    </>
  );
}

export default function HistoryPage() {
  return <Suspense fallback={<p className="text-sm text-slate-500">Loading…</p>}><HistoryInner /></Suspense>;
}
