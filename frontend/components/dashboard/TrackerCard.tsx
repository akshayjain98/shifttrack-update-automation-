"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { ExecutionView } from "@/components/automation/ExecutionView";
import { useToast } from "@/components/common/Toast";
import { Alert, Button, Card, ConfirmDialog, StatusBadge } from "@/components/common/ui";
import { useJob } from "@/hooks/useJob";
import { api } from "@/services/api";
import type { AutomationStatus, DailyUpdate, Execution, ExecutionType } from "@/types";

const hm = (min: number) => `${Math.floor(min / 60)}h ${String(Math.max(0, Math.floor(min % 60))).padStart(2, "0")}m`;
const time = (iso: string | null | undefined, tz: string) =>
  iso ? new Date(iso).toLocaleTimeString("en-IN", { timeZone: tz, hour: "2-digit", minute: "2-digit" }) : "—";

const PLAN_LABEL: Record<string, string> = {
  pending: "planned", success: "started", skipped_already_running: "already running", missed: "missed (too late)",
  failed: "failed", done: "ended", gave_up: "not ended (minimum not reachable)", skipped: "skipped",
  manual_intervention_required: "needs you",
};
const JOB_DONE: Partial<Record<ExecutionType, string>> = {
  tracker_start: "Tracker started", tracker_pause: "Tracker paused for a break", tracker_resume: "Tracker resumed",
};
const BREAK_LABEL: Record<string, string> = {
  pending: "planned", on_break: "on break now", done: "taken", skipped: "skipped", missed: "missed (too late)",
  failed: "failed", resume_failed: "could not resume - resume in ShiftTrack",
};

export function TrackerCard({ status, today, onChanged }: { status: AutomationStatus | null; today: DailyUpdate | null; onChanged: () => void }) {
  const toast = useToast();
  const [now, setNow] = useState(Date.now());
  const [confirmStart, setConfirmStart] = useState(false);
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 30000);
    return () => clearInterval(t);
  }, []);
  const job = useJob((ex: Execution) => {
    onChanged();
    if (ex.execution_status === "success") toast.success(JOB_DONE[ex.execution_type] || "Tracker status updated");
    else if (ex.execution_status === "skipped") toast.info(ex.error_message || "Nothing to do");
    else toast.error(ex.error_message || `${ex.execution_type} ${ex.execution_status}`);
  });

  if (!status) return null;
  const tz = status.timezone;
  const t = status.tracker || {};
  const plan = status.plan || {};
  const min = status.min_work_minutes;
  const live = t.is_running && !t.is_paused && t.checked_at
    ? (t.tracked_minutes || 0) + (now - new Date(t.checked_at).getTime()) / 60000
    : t.tracked_minutes || 0;
  const pct = Math.min(100, (live / Math.max(1, min)) * 100);
  const breakPlanned = !!plan.break_status && ["pending", "on_break", "done"].includes(plan.break_status);
  const breakMin = breakPlanned ? plan.break_minutes || 0 : 0;
  const earliestEnd = t.first_start_at ? new Date(new Date(t.first_start_at).getTime() + (min + breakMin) * 60000).toISOString() : null;
  const busy = job.running || status.busy;
  const skipped = !status.workday_today;

  const go = (fn: () => Promise<unknown>) => async () => {
    try { await fn(); } catch (e) { toast.error(e); }
  };

  return (
    <Card
      title="ShiftTrack tracker"
      actions={
        <label className="flex cursor-pointer items-center gap-2 text-sm">
          <input type="checkbox" checked={status.automation_enabled}
            onChange={go(async () => { await api.saveSettings({ automation_enabled: !status.automation_enabled }); onChanged(); })} />
          Daily automation {status.automation_enabled ? "ON" : "OFF"}
        </label>
      }
    >
      <div className="grid grid-cols-1 gap-5 md:grid-cols-2">
        <div>
          <div className="flex items-center gap-2">
            <StatusBadge status={t.is_running ? (t.is_paused ? "pending_approval" : "running") : t.status === "COMPLETED" ? "success" : "unknown"} />
            <span className="text-sm font-medium">{t.status || "Unknown - click Check now"}</span>
          </div>
          <div className="mt-3 text-3xl font-semibold tabular-nums text-slate-900">{hm(live)}</div>
          <div className="text-xs text-slate-500">
            tracked today{t.first_start_at ? ` · started ${time(t.first_start_at, tz)}` : ""}{t.checked_at ? ` · checked ${time(t.checked_at, tz)}` : ""}
          </div>
          <div className="mt-3 h-2 overflow-hidden rounded-full bg-slate-100">
            <div className={`h-full ${pct >= 100 ? "bg-emerald-500" : "bg-brand-500"}`} style={{ width: `${pct}%` }} />
          </div>
          <div className="mt-1 text-xs text-slate-500">
            Minimum {hm(min)} before the session can end{earliestEnd ? ` · earliest end ${time(earliestEnd, tz)}` : ""}
            {status.break_enabled && (min === status.base_min_work_minutes
              ? ` · ${hm(Math.max(0, status.base_min_work_minutes - 30))} once today's break is taken`
              : ` · break taken (${hm(status.base_min_work_minutes)} without a break)`)}
          </div>
        </div>

        <div className="text-sm">
          <div className="mb-2 font-medium text-slate-700">Today&apos;s plan ({status.start_window} start · {status.end_window} end)</div>
          {skipped ? (
            <p className="text-slate-500">Not a work day (see the <Link className="underline" href="/calendar">calendar</Link>) - nothing will run today.</p>
          ) : !status.automation_enabled ? (
            <p className="text-slate-500">Automation is off. Turn it on to start and end the tracker automatically.</p>
          ) : plan.date ? (
            <ul className="space-y-1">
              <li>Start: <b>{time(plan.start_at, tz)}</b> <span className="text-slate-500">({PLAN_LABEL[plan.start_status || ""] || plan.start_status})</span></li>
              {plan.break_status && plan.break_status !== "off" && (
                <li>Break: <b>{time(plan.break_at, tz)} – {time(plan.resume_at, tz)}</b> <span className="text-slate-500">({plan.break_minutes} min, {BREAK_LABEL[plan.break_status] || plan.break_status})</span></li>
              )}
              <li>End: <b>{time(plan.end_at, tz)}</b> <span className="text-slate-500">({PLAN_LABEL[plan.end_status || ""] || plan.end_status}{plan.end_attempts ? `, attempt ${plan.end_attempts}` : ""})</span></li>
            </ul>
          ) : (
            <p className="text-slate-500">Waiting for the scheduler to plan today…</p>
          )}
          {!!plan.notes?.length && (
            <ul className="mt-2 space-y-1 text-xs text-slate-600">{plan.notes.slice(-3).map((n, i) => <li key={i}>• {n}</li>)}</ul>
          )}
          {status.automation_enabled && !status.scheduler_alive && <div className="mt-2"><Alert kind="warning">The scheduler container is not running.</Alert></div>}
          {status.automation_enabled && !status.auto_submit_effective && (
            <div className="mt-2"><Alert kind="info">AUTO_SUBMIT is off or the mapping is unverified: at the end time the update is only previewed and waits for your approval.</Alert></div>
          )}
          {status.automation_enabled && !today && !skipped && (
            <div className="mt-2"><Alert kind="info">No update for today yet. One is picked at random from your update list (Settings) - or <Link className="underline" href="/updates/new">write your own</Link>. If the list is empty, the session will not be ended.</Alert></div>
          )}
        </div>
      </div>

      <div className="mt-5 flex flex-wrap gap-2 border-t border-slate-100 pt-4">
        <Button variant="secondary" disabled={busy} onClick={go(() => job.start(api.trackerCheck))}>Check now</Button>
        <Button variant="secondary" disabled={busy || !!t.is_running} onClick={() => setConfirmStart(true)}>Start tracker now</Button>
        {status.shifttrack_mode === "api" && t.is_running && (t.is_paused
          ? <Button variant="secondary" disabled={busy} onClick={go(() => job.start(api.trackerResume))}>Resume (end break)</Button>
          : <Button variant="secondary" disabled={busy} onClick={go(() => job.start(api.trackerPause))}>Pause (break)</Button>)}
        {today ? (
          <Link href={`/updates/${today.id}`}><Button variant="secondary">Today&apos;s update / End session</Button></Link>
        ) : (
          <Link href="/updates/new"><Button variant="secondary">Write today&apos;s update</Button></Link>
        )}
        <Button variant="ghost" onClick={go(async () => { await api.skipToday(status.workday_today); onChanged(); toast.success(status.workday_today ? "Today skipped (leave/holiday)" : "Today re-enabled"); })}>
          {status.workday_today ? "Skip today (leave)" : "Un-skip today"}
        </Button>
        <Link href="/calendar"><Button variant="ghost">Calendar</Button></Link>
      </div>

      {(job.running || job.execution) && (
        <div className="mt-4 border-t border-slate-100 pt-4">
          {job.execution ? <ExecutionView execution={job.execution} compact /> : <p className="text-sm text-slate-500">Starting…</p>}
        </div>
      )}

      <ConfirmDialog open={confirmStart} title="Start the ShiftTrack tracker now?" confirmLabel="Start tracker"
        onCancel={() => setConfirmStart(false)}
        onConfirm={go(async () => { setConfirmStart(false); await job.start(api.trackerStart); })}
        message="This clocks you in on ShiftTrack with the project and work type from Settings → Tracker automation." />
    </Card>
  );
}
