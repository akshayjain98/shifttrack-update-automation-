"use client";

import Link from "next/link";
import type { ReactNode } from "react";

import { StatusBadge, formatDateTime } from "@/components/common/ui";
import type { AutomationStatus, DailyUpdate } from "@/types";

function Tile({ label, children, foot }: { label: string; children: ReactNode; foot?: ReactNode }) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
      <div className="text-xs font-medium uppercase tracking-wide text-slate-500">{label}</div>
      <div className="mt-2 text-sm text-slate-900">{children}</div>
      {foot && <div className="mt-2 text-xs text-slate-500">{foot}</div>}
    </div>
  );
}

const CONNECTION_LABEL: Record<AutomationStatus["connection"], string> = {
  unknown: "Not tested",
  connected: "Connected",
  auth_failed: "Login failed",
  manual_intervention_required: "Needs verification",
};

export function StatusCards({ status, today, lastSubmitted }: { status: AutomationStatus | null; today: DailyUpdate | null; lastSubmitted: DailyUpdate | null }) {
  const tz = status?.timezone || "Asia/Kolkata";
  const now = new Date().toLocaleDateString("en-IN", { timeZone: tz, weekday: "long", day: "numeric", month: "long", year: "numeric" });
  return (
    <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
      <Tile label="Today" foot={tz}>
        <span className="text-base font-semibold">{now}</span>
      </Tile>
      <Tile label="ShiftTrack connection" foot={status?.connection_checked_at ? `Checked ${formatDateTime(status.connection_checked_at, tz)}` : status?.shifttrack_configured ? "Run “Test connection”" : "Credentials not configured"}>
        <StatusBadge status={status?.connection || "unknown"} /> <span className="ml-1">{CONNECTION_LABEL[status?.connection || "unknown"]}</span>
        {status?.connection_message && <div className="mt-1 text-xs text-red-700">{status.connection_message}</div>}
      </Tile>
      <Tile label="Automation" foot={status?.running_execution ? `Running: ${status.running_execution.execution_type}` : status?.auto_submit_effective ? "Auto-submit ON" : "Auto-submit OFF (manual approval)"}>
        {status?.busy && <StatusBadge status="running" />}
        <span className={status?.busy ? "ml-2" : ""}>{status?.busy ? "Busy" : "Idle"}</span>
        <span className="ml-2 text-xs text-slate-500">
          · {status?.shifttrack_mode === "api" ? `API ${status.api_verified ? "verified" : "unverified"}` : `browser, mapping ${status?.mapping_verified ? "verified" : "unverified"}`}
        </span>
      </Tile>
      <Tile label="Today's update" foot={today ? <Link className="underline" href={`/updates/${today.id}`}>Open update</Link> : <Link className="underline" href="/updates/new">Create today&apos;s update</Link>}>
        {today ? <StatusBadge status={today.status} /> : <span className="text-slate-500">Not created yet</span>}
      </Tile>
      <Tile label="Last successful submission" foot={lastSubmitted ? lastSubmitted.update_date : undefined}>
        {lastSubmitted ? formatDateTime(lastSubmitted.submitted_at, tz) : <span className="text-slate-500">None yet</span>}
      </Tile>
      <Tile label="Next automatic action" foot={status ? `scheduler ${status.scheduler_alive ? "online" : "offline"}` : undefined}>
        {status?.automation_enabled ? formatDateTime(status.next_scheduled_run, tz) : <span className="text-slate-500">Automation off</span>}
      </Tile>
    </div>
  );
}
