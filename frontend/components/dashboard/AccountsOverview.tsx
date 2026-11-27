"use client";

import { useEffect, useState } from "react";

import { Card } from "@/components/common/ui";
import { api, selectAccount } from "@/services/api";
import type { ShiftTrackAccount } from "@/types";

const time = (iso: string | null) => (iso ? iso.slice(11, 16) : "–");

function tone(status: string | null) {
  if (!status) return "text-slate-500";
  if (["success", "done", "skipped_already_running"].includes(status)) return "text-emerald-700";
  if (status === "pending") return "text-slate-700";
  return "text-amber-700";
}

/** Today's start/end for every account (API mode, more than one account). Refreshes with the dashboard. */
export function AccountsOverview({ currentId, refreshKey }: { currentId: string | null; refreshKey: number }) {
  const [accounts, setAccounts] = useState<ShiftTrackAccount[]>([]);
  useEffect(() => { api.accounts().then(setAccounts).catch(() => {}); }, [refreshKey]);

  const active = accounts.filter((a) => a.is_active);
  if (active.length < 2) return null;

  return (
    <Card title="All accounts today">
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left text-xs text-slate-500">
              <th className="py-1 pr-3 font-medium">Account</th>
              <th className="py-1 pr-3 font-medium">Automation</th>
              <th className="py-1 pr-3 font-medium">Start</th>
              <th className="py-1 pr-3 font-medium">End</th>
              <th className="py-1 font-medium" />
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {active.map((a) => (
              <tr key={a.id}>
                <td className="py-2 pr-3 font-medium">
                  {a.label}{a.busy && <span className="ml-2 text-xs font-normal text-brand-600">running…</span>}
                </td>
                <td className="py-2 pr-3">{a.automation_enabled ? "on" : <span className="text-slate-500">off</span>}</td>
                <td className={`py-2 pr-3 ${tone(a.today.start_status)}`}>{a.today.date ? `${time(a.today.start_at)} · ${a.today.start_status}` : "–"}</td>
                <td className={`py-2 pr-3 ${tone(a.today.end_status)}`}>{a.today.date ? `${time(a.today.end_at)} · ${a.today.end_status}` : "–"}</td>
                <td className="py-2 text-right">
                  {a.id === currentId ? <span className="text-xs text-slate-500">viewing</span> : (
                    <button className="text-xs text-brand-600 underline" onClick={() => { selectAccount(a.id); window.location.reload(); }}>View</button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}
