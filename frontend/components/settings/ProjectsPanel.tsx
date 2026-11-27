"use client";

import { useEffect, useState } from "react";

import { useToast } from "@/components/common/Toast";
import { Alert, Button, formatDateTime } from "@/components/common/ui";
import { api } from "@/services/api";
import type { ShiftTrackAccount } from "@/types";

type Billing = "Billable" | "Non-Billable";

/** The account's ShiftTrack projects (from the last sync) and the one the automation starts the tracker on. */
export function ProjectsPanel({ account, timezone, onChange }: {
  account: ShiftTrackAccount;
  timezone: string;
  onChange: (a: ShiftTrackAccount) => void;
}) {
  const toast = useToast();
  const { projects, synced_at, default: current } = account.projects;
  const [pick, setPick] = useState<string | null>(current.project_id);
  const [billing, setBilling] = useState<Billing>(current.billing_type === "Billable" ? "Billable" : "Non-Billable");
  const [reason, setReason] = useState(current.non_billable_reason);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setPick(current.project_id);
    setBilling(current.billing_type === "Billable" ? "Billable" : "Non-Billable");
    setReason(current.non_billable_reason);
  }, [current.project_id, current.billing_type, current.non_billable_reason]);

  const chosen = projects.find((p) => p.id === pick) ?? null;
  // A project that can't be billed only allows Non-Billable (ShiftTrack fills in its own reason).
  const effBilling: Billing = chosen && !chosen.can_billable ? "Non-Billable" : billing;
  const needsReason = !!chosen?.can_billable && effBilling === "Non-Billable";
  const dirty = pick !== current.project_id || effBilling !== current.billing_type
    || (needsReason && reason.trim() !== current.non_billable_reason);

  const save = async () => {
    if (!chosen) return;
    setSaving(true);
    try {
      onChange(await api.setDefaultProject(account.id, { project_id: chosen.id, billing_type: effBilling,
        non_billable_reason: needsReason ? reason.trim() : "" }));
      toast.success(`${account.label}: automation will start on ${chosen.name} (${effBilling})`);
    } catch (e) {
      toast.error(e);
    } finally {
      setSaving(false);
    }
  };

  if (!synced_at) {
    return <Alert kind="warning">Projects not synced yet. Click <b>Sync</b> to load this account&apos;s ShiftTrack projects and pick the one to automate.</Alert>;
  }

  return (
    <div className="space-y-3">
      <div className="text-xs text-slate-500">
        {projects.length} project(s) · synced {formatDateTime(synced_at, timezone)}
      </div>
      {current.project_id === null && (
        <Alert kind="warning">
          {current.project
            ? <>The saved project &quot;{current.project}&quot; isn&apos;t in this account&apos;s ShiftTrack list. Pick one below.</>
            : <>No default project yet. Pick the one the tracker should start on.</>}
        </Alert>
      )}
      {projects.length === 0 ? (
        <Alert kind="warning">ShiftTrack lists no projects for this account.</Alert>
      ) : (
        <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200">
          {projects.map((p) => {
            const isDefault = p.id === current.project_id;
            return (
              <li key={p.id}>
                <label className={`flex items-center gap-3 px-3 py-2 text-sm ${p.can_start_from_web ? "cursor-pointer hover:bg-slate-50" : "cursor-not-allowed opacity-60"}`}>
                  <input type="radio" name={`proj-${account.id}`} checked={pick === p.id} disabled={!p.can_start_from_web}
                    onChange={() => setPick(p.id)} />
                  <span className="min-w-0 flex-1 truncate">{p.name}</span>
                  {isDefault && <span className="rounded-full bg-brand-50 px-2 py-0.5 text-[11px] text-brand-700">automation default</span>}
                  <span className={`rounded-full px-2 py-0.5 text-[11px] ${p.can_billable ? "bg-emerald-100 text-emerald-800" : "bg-slate-100 text-slate-600"}`}>
                    {p.can_billable ? "Billable / Non-Billable" : "Non-Billable only"}
                  </span>
                  {!p.can_start_from_web && <span className="text-[11px] text-slate-500">not startable from web</span>}
                </label>
              </li>
            );
          })}
        </ul>
      )}
      {chosen && (
        <div className="flex flex-col gap-3 md:flex-row md:items-end">
          <div>
            <span className="label">Work type</span>
            <div className="flex gap-2">
              {(["Non-Billable", "Billable"] as const).map((b) => (
                <button key={b} type="button" disabled={b === "Billable" && !chosen.can_billable} onClick={() => setBilling(b)}
                  className={`rounded-lg px-3 py-1.5 text-sm disabled:cursor-not-allowed disabled:opacity-40 ${effBilling === b ? "bg-brand-600 text-white" : "bg-slate-100 text-slate-600"}`}>{b}</button>
              ))}
            </div>
          </div>
          {needsReason && (
            <div className="flex-1">
              <label className="label" htmlFor={`reason-${account.id}`}>Reason for Non-Billable (required by ShiftTrack)</label>
              <input id={`reason-${account.id}`} className="input" value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)} />
            </div>
          )}
          <Button loading={saving} disabled={!dirty || (needsReason && !reason.trim())} onClick={save}>Use for automation</Button>
        </div>
      )}
    </div>
  );
}
