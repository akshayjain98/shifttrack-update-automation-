"use client";

import Link from "next/link";

import { ExecutionView } from "@/components/automation/ExecutionView";
import { useToast } from "@/components/common/Toast";
import { Alert, Button, Card } from "@/components/common/ui";
import { useJob } from "@/hooks/useJob";
import { api } from "@/services/api";
import type { AutomationStatus, Execution } from "@/types";

export function AutomationPanel({ status, onChanged }: { status: AutomationStatus | null; onChanged: () => void }) {
  const toast = useToast();
  const job = useJob((ex: Execution) => {
    onChanged();
    if (ex.execution_status === "success") toast.success(`${ex.execution_type} finished`);
    else if (ex.execution_status === "skipped") toast.info(ex.error_message || "Nothing to do");
    else toast.error(ex.error_message || `${ex.execution_type} ${ex.execution_status}`);
  });
  const busy = job.running || !!status?.busy;

  const go = (fn: () => Promise<unknown>) => async () => {
    try {
      await fn();
    } catch (e) {
      toast.error(e);
    }
  };

  return (
    <Card title="Diagnostics">
      {!status?.shifttrack_configured && (
        <div className="mb-4"><Alert kind="warning">ShiftTrack credentials are missing. Set SHIFTTRACK_USERNAME and SHIFTTRACK_PASSWORD in <code>.env</code> and restart the backend.</Alert></div>
      )}
      {status?.shifttrack_mode === "api" && !status.api_verified && (
        <div className="mb-4">
          <Alert kind="info">
            API mode: run <b>Test connection / login</b> once so the app can confirm it can read your ShiftTrack tracker.
            Submissions are disabled until then.
          </Alert>
        </div>
      )}
      {status && status.shifttrack_mode !== "api" && !status.mapping_verified && (
        <div className="mb-4">
          <Alert kind="info">
            The work-update form mapping is <b>not verified</b>. Run <b>Inspect form</b>, adjust the mapping in{" "}
            <Link href="/settings#mapping" className="underline">Settings</Link> if needed, preview with <b>Fill form</b> on an update, then mark it verified.
            Submissions are disabled until then.
          </Alert>
        </div>
      )}
      <div className="flex flex-wrap gap-2">
        <Button variant="secondary" disabled={busy} onClick={go(() => job.start(api.testLogin))}>Test connection / login</Button>
        <Button variant="secondary" disabled={busy} onClick={go(() => job.start(api.inspectForm))}>Inspect daily update form</Button>
        <Button variant="secondary" disabled={busy} onClick={go(() => job.start(api.runPipeline))}>Run end-of-day pipeline now</Button>
      </div>
      <p className="mt-2 text-xs text-slate-500">
        The end-of-day pipeline uses today&apos;s update and
        {status?.auto_submit_effective ? " ends the tracker session (only once the minimum work time is tracked)." : " prepares a preview of the End Session form, then waits for your approval."}
      </p>
      {(job.running || job.execution) && (
        <div className="mt-5 border-t border-slate-100 pt-4">
          {job.execution ? <ExecutionView execution={job.execution} /> : <p className="text-sm text-slate-500">Starting…</p>}
        </div>
      )}
    </Card>
  );
}
