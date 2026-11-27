"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { AutomationPanel } from "@/components/automation/AutomationPanel";
import { Card, PageHeader, StatusBadge, formatDateTime } from "@/components/common/ui";
import { AccountsOverview } from "@/components/dashboard/AccountsOverview";
import { StatusCards } from "@/components/dashboard/StatusCards";
import { TrackerCard } from "@/components/dashboard/TrackerCard";
import { api } from "@/services/api";
import type { AutomationStatus, DailyUpdate, Execution } from "@/types";

export default function DashboardPage() {
  const [status, setStatus] = useState<AutomationStatus | null>(null);
  const [today, setToday] = useState<DailyUpdate | null>(null);
  const [last, setLast] = useState<DailyUpdate | null>(null);
  const [recent, setRecent] = useState<Execution[]>([]);
  const [multi, setMulti] = useState<{ on: boolean; current: string | null }>({ on: false, current: null });
  const [tick, setTick] = useState(0);

  const load = useCallback(async () => {
    const [s, t, l, h] = await Promise.all([
      api.automationStatus(),
      api.todayUpdate(),
      api.listUpdates("?status=submitted&limit=1"),
      api.history("?limit=8"),
    ]);
    setStatus(s);
    setToday(t);
    setLast(l.items[0] || null);
    setRecent(h.items);
    setTick((n) => n + 1);
  }, []);

  useEffect(() => {
    api.settings().then((x) => setMulti({ on: x.multi_account, current: x.account_id })).catch(() => {});
  }, []);

  useEffect(() => {
    load().catch(() => {});
    const t = setInterval(() => load().catch(() => {}), 15000);
    return () => clearInterval(t);
  }, [load]);

  return (
    <>
      <PageHeader title="Dashboard" subtitle="Starts and ends your ShiftTrack tracker, and submits your daily work update" />
      {multi.on && <div className="mb-6"><AccountsOverview currentId={multi.current} refreshKey={tick} /></div>}
      <TrackerCard status={status} today={today} onChanged={() => load().catch(() => {})} />
      <div className="mt-6"><StatusCards status={status} today={today} lastSubmitted={last} /></div>
      <div className="mt-6 grid grid-cols-1 gap-6 lg:grid-cols-5">
        <div className="lg:col-span-3"><AutomationPanel status={status} onChanged={() => load().catch(() => {})} /></div>
        <div className="lg:col-span-2">
          <Card title="Recent activity" actions={<Link href="/history" className="text-sm text-brand-600 underline">All history</Link>}>
            {recent.length === 0 ? (
              <p className="text-sm text-slate-500">No automation runs yet.</p>
            ) : (
              <ul className="divide-y divide-slate-100">
                {recent.map((e) => (
                  <li key={e.id} className="flex items-center justify-between gap-2 py-2 text-sm">
                    <Link href={`/history?execution=${e.id}`} className="truncate hover:underline">
                      <span className="capitalize">{e.execution_type.replace("_", " ")}</span>
                      <span className="ml-2 text-xs text-slate-500">{formatDateTime(e.started_at)}</span>
                    </Link>
                    <StatusBadge status={e.execution_status} />
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>
      </div>
    </>
  );
}
