"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";

import { ExecutionView } from "@/components/automation/ExecutionView";
import { useToast } from "@/components/common/Toast";
import { Alert, Button, Card, ConfirmDialog, Modal, PageHeader, StatusBadge, formatDateTime } from "@/components/common/ui";
import { useJob } from "@/hooks/useJob";
import { api } from "@/services/api";
import type { AppSettings, DailyUpdate, Execution } from "@/types";

const LOCKED = new Set(["submitting", "submitted", "needs_verification"]);
const MIN_CONTENT = 50;

function todayIn(tz: string) {
  return new Date().toLocaleDateString("en-CA", { timeZone: tz }); // YYYY-MM-DD
}

interface Draft {
  update_date: string;
  yesterday_work: string;
  today_plan: string;
  blockers: string;
  final_content: string;
  form_values: Record<string, string>;
}

export function UpdateEditor({ id }: { id: string | null }) {
  const router = useRouter();
  const toast = useToast();
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [update, setUpdate] = useState<DailyUpdate | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [generated, setGenerated] = useState<{ content: string; method: string; warnings: string[] } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<"submit" | "delete" | null>(null);
  const [verifyOpen, setVerifyOpen] = useState(false);
  const [lastPreview, setLastPreview] = useState<Execution | null>(null);

  const tz = settings?.timezone || "Asia/Kolkata";

  const hydrate = useCallback((u: DailyUpdate) => {
    setUpdate(u);
    setDraft({
      update_date: u.update_date, yesterday_work: u.yesterday_work, today_plan: u.today_plan, blockers: u.blockers,
      final_content: u.final_content || "", form_values: u.form_values || {},
    });
    if (u.generated_content) setGenerated((g) => g ?? { content: u.generated_content!, method: "saved", warnings: [] });
  }, []);

  useEffect(() => {
    (async () => {
      try {
        const s = await api.settings();
        setSettings(s);
        if (id) {
          hydrate(await api.getUpdate(id));
          const prev = await api.history(`?update_id=${id}&limit=1&execution_type=fill`);
          if (prev.items[0]) setLastPreview(await api.execution(prev.items[0].id));
        } else {
          const wanted = new URLSearchParams(window.location.search).get("date");
          const date = wanted && /^\d{4}-\d{2}-\d{2}$/.test(wanted) ? wanted : todayIn(s.timezone);
          if (date === todayIn(s.timezone)) {
            const existing = await api.todayUpdate();
            if (existing) return router.replace(`/updates/${existing.id}`);
          }
          setDraft({ update_date: date, yesterday_work: "", today_plan: "", blockers: "", final_content: "", form_values: {} });
        }
      } catch (e) {
        toast.error(e);
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  const reload = useCallback(async () => {
    if (update) hydrate(await api.getUpdate(update.id));
  }, [update, hydrate]);

  const job = useJob(async (ex) => {
    await reload();
    if (ex.execution_type === "fill") setLastPreview(ex);
    if (ex.execution_status === "success") toast.success(ex.execution_type === "submit" ? "Submitted and verified on ShiftTrack" : "Form filled - check the preview screenshot");
    else toast.error(ex.error_message || `Job ${ex.execution_status}`);
  });

  const locked = !!update && LOCKED.has(update.status);
  const dirty = useMemo(() => {
    if (!update || !draft) return !!draft;
    return (
      draft.update_date !== update.update_date || draft.yesterday_work !== update.yesterday_work || draft.today_plan !== update.today_plan ||
      draft.blockers !== update.blockers || draft.final_content !== (update.final_content || "") ||
      JSON.stringify(draft.form_values) !== JSON.stringify(update.form_values || {})
    );
  }, [update, draft]);

  if (!draft) return <p className="text-sm text-slate-500">Loading…</p>;

  const set = <K extends keyof Draft>(k: K, v: Draft[K]) => setDraft({ ...draft, [k]: v });
  const formKeys = ["client_chat", "hours"];
  const contentLen = draft.final_content.trim().length;
  const isToday = draft.update_date === todayIn(tz);

  const run = async (label: string, fn: () => Promise<void>) => {
    setBusy(label);
    try {
      await fn();
    } catch (e) {
      toast.error(e);
    } finally {
      setBusy(null);
    }
  };

  const save = async (): Promise<DailyUpdate> => {
    const body = { ...draft, final_content: draft.final_content || null } as unknown as Partial<DailyUpdate>;
    if (!update) {
      const created = await api.createUpdate(body);
      router.replace(`/updates/${created.id}`);
      hydrate(created);
      return created;
    }
    if (!dirty) return update;
    const saved = await api.saveUpdate(update.id, body);
    hydrate(saved);
    return saved;
  };

  const generate = () => run("generate", async () => {
    const res = await api.generate({ yesterday_work: draft.yesterday_work, today_plan: draft.today_plan, blockers: draft.blockers });
    setGenerated(res);
    const userEdited = draft.final_content.trim() && draft.final_content.trim() !== (generated?.content || "").trim();
    if (!userEdited) setDraft({ ...draft, final_content: res.content });
    res.warnings.forEach((w) => toast.info(w));
    toast.success(res.ai_used ? "Generated with AI - review it carefully" : "Formatted (deterministic)");
  });

  const saveDraft = () => run("save", async () => { await save(); toast.success("Saved"); });

  const fillPreview = () => run("fill", async () => {
    const u = await save();
    await job.start(() => api.fill(u.id));
  });

  const approveAndSubmit = () => run("submit", async () => {
    setConfirm(null);
    let u = await save();
    if (u.status !== "approved" && u.status !== "failed") u = await api.approve(u.id);
    else if (u.status === "failed" && !u.approved_at) u = await api.approve(u.id);
    hydrate(u);
    await job.start(() => api.submit(u.id));
  });

  const approveOnly = () => run("approve", async () => {
    const u = await save();
    hydrate(await api.approve(u.id));
    toast.success("Approved. The next scheduled run or 'Submit' will send exactly this text.");
  });

  const remove = () => run("delete", async () => {
    if (update) await api.deleteUpdate(update.id);
    toast.success("Deleted");
    router.replace("/updates");
  });

  const verify = (submitted: boolean) => run("verify", async () => {
    if (!update) return;
    hydrate(await api.verify(update.id, submitted));
    setVerifyOpen(false);
    toast.success(submitted ? "Marked as submitted" : "Marked as not submitted - you can retry");
  });

  const submitBlockers: string[] = [];
  if (!settings?.shifttrack_configured) submitBlockers.push("ShiftTrack credentials are not configured.");
  if (settings && settings.shifttrack_mode === "api" && !settings.api_verified) submitBlockers.push("The ShiftTrack API connection is not verified yet (run Test connection).");
  if (settings && settings.shifttrack_mode !== "api" && !settings.field_mapping_verified) submitBlockers.push("The form mapping is not verified yet (Settings).");
  if (!isToday) submitBlockers.push("Only today's update can be submitted.");
  if (contentLen < MIN_CONTENT) submitBlockers.push(`Final content needs at least ${MIN_CONTENT} characters.`);

  return (
    <>
      <PageHeader
        title={update ? `Update for ${update.update_date}` : "New daily update"}
        subtitle={update ? <span className="flex items-center gap-2"><StatusBadge status={update.status} />{update.submitted_at && <span>submitted {formatDateTime(update.submitted_at, tz)}</span>}{update.approved_at && update.status !== "submitted" && <span>approved {formatDateTime(update.approved_at, tz)}</span>}</span> : "Write rough notes - they will be cleaned up for you"}
        actions={update && !locked ? <Button variant="ghost" onClick={() => setConfirm("delete")}>Delete</Button> : undefined}
      />

      {update?.status === "needs_verification" && (
        <div className="mb-6"><Alert kind="warning">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <span>The last submission could not be confirmed. Open ShiftTrack, check whether today&apos;s update is there, and record the result. Retrying is blocked until you do.</span>
            <Button variant="secondary" onClick={() => setVerifyOpen(true)}>Record result</Button>
          </div>
        </Alert></div>
      )}
      {update?.status === "submitted" && <div className="mb-6"><Alert kind="success">This update was submitted to ShiftTrack and verified. It is now read-only.</Alert></div>}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <Card title="1. Rough notes">
          <div className="space-y-4">
            <div>
              <label className="label" htmlFor="date">Date</label>
              <input id="date" type="date" className="input" value={draft.update_date} disabled={locked} onChange={(e) => set("update_date", e.target.value)} />
            </div>
            {(["yesterday_work", "today_plan", "blockers"] as const).map((k) => (
              <div key={k}>
                <label className="label" htmlFor={k}>{{ yesterday_work: "Yesterday's work", today_plan: "Today's plan", blockers: "Blockers" }[k]}</label>
                <textarea id={k} rows={k === "blockers" ? 2 : 5} className="input font-mono" disabled={locked} value={draft[k]}
                  placeholder={k === "blockers" ? "None" : "- one item per line"} onChange={(e) => set(k, e.target.value)} />
              </div>
            ))}
            <div className="flex flex-wrap gap-2">
              <Button onClick={generate} loading={busy === "generate"} disabled={locked}>Generate update</Button>
              {settings && !(settings.ai_enabled_env && settings.ai_consent) && <span className="self-center text-xs text-slate-500">Deterministic formatter (AI off)</span>}
            </div>
          </div>
        </Card>

        <Card title="2. Review & edit (sent as the Work Update)">
          {generated && (
            <details className="mb-4 rounded-lg border border-slate-200 bg-slate-50 p-3 text-sm">
              <summary className="cursor-pointer font-medium text-slate-700">Generated preview <span className="text-xs text-slate-500">({generated.method})</span></summary>
              <pre className="mt-2 whitespace-pre-wrap font-sans text-slate-700">{generated.content}</pre>
            </details>
          )}
          <label className="label" htmlFor="final">Final content (sent to ShiftTrack)</label>
          <textarea id="final" rows={12} className="input" disabled={locked} value={draft.final_content} onChange={(e) => set("final_content", e.target.value)} />
          <div className={`mt-1 text-xs ${contentLen < MIN_CONTENT ? "text-amber-700" : "text-slate-500"}`}>{contentLen} characters (ShiftTrack requires at least {MIN_CONTENT})</div>

          {formKeys.length > 0 && (
            <div className="mt-4 grid grid-cols-2 gap-3">
              {formKeys.map((k) => (
                <div key={k}>
                  <label className="label text-xs" htmlFor={`fv-${k}`}>{k.replace(/_/g, " ")}</label>
                  <input id={`fv-${k}`} className="input" disabled={locked} placeholder={settings?.default_form_values[k] || "(default)"}
                    value={draft.form_values[k] || ""} onChange={(e) => set("form_values", { ...draft.form_values, [k]: e.target.value })} />
                </div>
              ))}
              <p className="col-span-2 text-xs text-slate-500">Client chat is optional. Hours is only asked by ShiftTrack for Billable sessions.</p>
            </div>
          )}

          {!locked && (
            <div className="mt-5 flex flex-wrap gap-2">
              <Button variant="secondary" onClick={saveDraft} loading={busy === "save"} disabled={!dirty && !!update}>Save draft</Button>
              <Button variant="secondary" onClick={fillPreview} loading={busy === "fill" || (job.running && job.execution?.execution_type === "fill")} disabled={job.running || contentLen === 0 || !settings?.shifttrack_configured}>Preview End Session form</Button>
              {update?.status !== "approved" && <Button variant="secondary" onClick={approveOnly} loading={busy === "approve"} disabled={contentLen < MIN_CONTENT}>Approve</Button>}
              <Button variant="success" onClick={() => setConfirm("submit")} disabled={job.running || submitBlockers.length > 0}>Approve &amp; end session</Button>
            </div>
          )}
          {!locked && submitBlockers.length > 0 && <ul className="mt-2 list-inside list-disc text-xs text-slate-500">{submitBlockers.map((b) => <li key={b}>{b}</li>)}</ul>}
        </Card>
      </div>

      {(job.execution || lastPreview) && (
        <Card title={job.execution ? "Automation run" : "Last form preview"} className="mt-6">
          <ExecutionView execution={(job.execution || lastPreview)!} />
        </Card>
      )}

      <ConfirmDialog
        open={confirm === "submit"} title="End the ShiftTrack session now?" confirmLabel="Approve & end session" variant="success"
        loading={busy === "submit"} onCancel={() => setConfirm(null)} onConfirm={approveAndSubmit}
        message={<>
          <p className="mb-2">This approves the text below, submits it as your work update and <b>ends your ShiftTrack tracker session</b> (clock-out) for <b>{draft.update_date}</b>. It is refused if less than the minimum work time is tracked. Success is only reported after ShiftTrack confirms it.</p>
          <pre className="max-h-48 overflow-auto whitespace-pre-wrap rounded bg-slate-50 p-2 text-xs">{draft.final_content}</pre>
          {!lastPreview && <p className="mt-2 text-amber-700">Tip: you have not previewed the filled form for this update yet.</p>}
        </>}
      />
      <ConfirmDialog open={confirm === "delete"} title="Delete this update?" message="Notes and generated content will be removed. Execution history is kept."
        confirmLabel="Delete" variant="danger" loading={busy === "delete"} onCancel={() => setConfirm(null)} onConfirm={remove} />
      <Modal open={verifyOpen} title="Record submission result" onClose={() => setVerifyOpen(false)}>
        <p className="mb-5 text-sm text-slate-600">Check ShiftTrack. Is today&apos;s work update there?</p>
        <div className="flex flex-wrap justify-end gap-2">
          <Button variant="secondary" onClick={() => setVerifyOpen(false)}>Cancel</Button>
          <Button variant="danger" onClick={() => verify(false)} loading={busy === "verify"}>No, it is not there</Button>
          <Button variant="success" onClick={() => verify(true)} loading={busy === "verify"}>Yes, it was submitted</Button>
        </div>
      </Modal>
    </>
  );
}
