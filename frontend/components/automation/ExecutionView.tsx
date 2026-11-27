"use client";

import { useState } from "react";

import { Alert, StatusBadge, formatDateTime } from "@/components/common/ui";
import { api } from "@/services/api";
import type { Execution } from "@/types";

const STATUS_HELP: Partial<Record<Execution["execution_status"], { kind: "error" | "warning" | "success" | "info"; text: string }>> = {
  uncertain: {
    kind: "warning",
    text: "ShiftTrack did not confirm the submission. Check ShiftTrack yourself, then record the result on the update page before retrying.",
  },
  manual_intervention_required: {
    kind: "warning",
    text: "ShiftTrack asked for human verification (CAPTCHA/OTP/MFA). Complete it in a normal browser; the automation will not bypass it.",
  },
};

export function ExecutionView({ execution, compact = false }: { execution: Execution; compact?: boolean }) {
  const [zoom, setZoom] = useState<string | null>(null);
  const shots = execution.details?.screenshots || [];
  const steps = execution.details?.steps || [];
  const help = STATUS_HELP[execution.execution_status];
  const inspection = execution.details?.inspection;
  const verification = execution.details?.verification;
  const requestPreview = execution.details?.request_preview;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <StatusBadge status={execution.execution_status} />
        <span className="font-medium capitalize text-slate-700">{execution.execution_type}</span>
        <span className="text-slate-500">via {execution.trigger}</span>
        <span className="text-slate-500">started {formatDateTime(execution.started_at)}</span>
        {execution.completed_at && <span className="text-slate-500">finished {formatDateTime(execution.completed_at)}</span>}
      </div>

      {execution.error_message && (
        <Alert kind={execution.execution_status === "skipped" ? "info" : "error"}>{execution.error_message}</Alert>
      )}
      {help && <Alert kind={help.kind}>{help.text}</Alert>}

      {steps.length > 0 && (
        <ol className="max-h-64 space-y-1 overflow-auto rounded-lg bg-slate-50 p-3 font-mono text-xs text-slate-700">
          {steps.map((s, i) => (
            <li key={i}>
              <span className="text-slate-400">{new Date(s.t).toLocaleTimeString("en-IN")}</span> {s.msg}
            </li>
          ))}
        </ol>
      )}

      {shots.length > 0 && (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          {shots.map((name) => (
            <button key={name} onClick={() => setZoom(name)} className="group overflow-hidden rounded-lg border border-slate-200 text-left">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={api.screenshotUrl(execution.id, name)} alt={name} className="max-h-64 w-full object-cover object-top" loading="lazy" />
              <div className="truncate px-2 py-1 text-xs text-slate-500 group-hover:text-slate-800">{name.split("-").slice(6).join("-") || name}</div>
            </button>
          ))}
        </div>
      )}

      {!compact && verification && (
        <details className="rounded-lg border border-slate-200 p-3 text-sm">
          <summary className="cursor-pointer font-medium">Verification evidence</summary>
          <pre className="mt-2 overflow-auto text-xs">{JSON.stringify(verification, null, 2)}</pre>
        </details>
      )}

      {!compact && requestPreview && (
        <details className="rounded-lg border border-slate-200 p-3 text-sm" open>
          <summary className="cursor-pointer font-medium">Request that will be sent on submit (dry run)</summary>
          <pre className="mt-2 overflow-auto text-xs">{JSON.stringify(requestPreview, null, 2)}</pre>
        </details>
      )}

      {!compact && inspection && (inspection as Record<string, unknown>).mode === "api"
        ? <ApiInspectionView inspection={inspection as Record<string, unknown>} />
        : !compact && inspection && <InspectionView inspection={inspection as Record<string, unknown>} />}

      {zoom && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/80 p-4" onClick={() => setZoom(null)}>
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={api.screenshotUrl(execution.id, zoom)} alt={zoom} className="max-h-full max-w-full rounded-lg bg-white" />
        </div>
      )}
    </div>
  );
}

type Snapshot = {
  url?: string;
  headings?: string[];
  controls?: Record<string, unknown>[];
  buttons?: Record<string, unknown>[];
  update_navigation_candidates?: Record<string, unknown>[];
  suggested_fields?: Record<string, unknown>[];
};

function ApiInspectionView({ inspection }: { inspection: Record<string, unknown> }) {
  return (
    <div className="space-y-3">
      <Alert kind="success">Signed in through the ShiftTrack API and read the live tracker. Check the default project below matches one of yours.</Alert>
      <details className="rounded-lg border border-slate-200 p-3 text-sm" open>
        <summary className="cursor-pointer font-medium">Projects you can start (default: {String(inspection.default_project || "-")})</summary>
        <pre className="mt-2 max-h-60 overflow-auto text-xs">{JSON.stringify(inspection.projects, null, 2)}</pre>
      </details>
      <details className="rounded-lg border border-slate-200 p-3 text-sm">
        <summary className="cursor-pointer font-medium">Live tracker</summary>
        <pre className="mt-2 max-h-60 overflow-auto text-xs">{JSON.stringify(inspection.tracker, null, 2)}</pre>
      </details>
    </div>
  );
}

function InspectionView({ inspection }: { inspection: Record<string, unknown> }) {
  const after = (inspection.after_navigation || {}) as Snapshot;
  const login = (inspection.after_login || {}) as Snapshot;
  return (
    <div className="space-y-3">
      <Alert kind={inspection.form_found ? "success" : "warning"}>
        {inspection.form_found
          ? "The configured form locator matched. Review the detected fields below, adjust the mapping if needed, run “Fill form” and check the screenshot."
          : "The daily update form was not found with the current mapping. Use the candidates and controls below to update the navigation steps and field locators in Settings."}
      </Alert>
      {Array.isArray(inspection.navigation_problems) && inspection.navigation_problems.length > 0 && (
        <Alert kind="warning">{(inspection.navigation_problems as string[]).join(" · ")}</Alert>
      )}
      <details className="rounded-lg border border-slate-200 p-3 text-sm" open>
        <summary className="cursor-pointer font-medium">Navigation candidates on the landing page ({login.url})</summary>
        <pre className="mt-2 max-h-60 overflow-auto text-xs">{JSON.stringify(login.update_navigation_candidates, null, 2)}</pre>
      </details>
      <details className="rounded-lg border border-slate-200 p-3 text-sm" open>
        <summary className="cursor-pointer font-medium">Form controls after navigation ({after.url})</summary>
        <pre className="mt-2 max-h-80 overflow-auto text-xs">{JSON.stringify((after.controls || []).filter((c) => c.visible || c.type === "radio"), null, 2)}</pre>
      </details>
      <details className="rounded-lg border border-slate-200 p-3 text-sm">
        <summary className="cursor-pointer font-medium">Suggested field mapping entries</summary>
        <pre className="mt-2 max-h-80 overflow-auto text-xs">{JSON.stringify(after.suggested_fields, null, 2)}</pre>
      </details>
      <details className="rounded-lg border border-slate-200 p-3 text-sm">
        <summary className="cursor-pointer font-medium">Buttons and links after navigation</summary>
        <pre className="mt-2 max-h-80 overflow-auto text-xs">{JSON.stringify(after.buttons, null, 2)}</pre>
      </details>
    </div>
  );
}
