"use client";

import { useEffect, useState } from "react";

import { useToast } from "@/components/common/Toast";
import { Alert, Button, Card, ConfirmDialog, PageHeader } from "@/components/common/ui";
import { api } from "@/services/api";
import type { AppSettings } from "@/types";

export default function SettingsPage() {
  const toast = useToast();
  const [s, setS] = useState<AppSettings | null>(null);
  const [cron, setCron] = useState("");
  const [mappingText, setMappingText] = useState("");
  const [defaults, setDefaults] = useState<[string, string][]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<"reset" | "verify" | "consent" | null>(null);
  const [pw, setPw] = useState({ current: "", next: "" });

  const hydrate = (x: AppSettings) => {
    setS(x);
    setCron(x.daily_schedule);
    setMappingText(JSON.stringify(x.field_mapping, null, 2));
    setDefaults(Object.entries(x.default_form_values));
  };

  useEffect(() => {
    api.settings().then(hydrate).catch(toast.error);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const save = async (label: string, body: Record<string, unknown>, msg = "Settings saved") => {
    setBusy(label);
    try {
      hydrate(await api.saveSettings(body));
      toast.success(msg);
    } catch (e) {
      toast.error(e);
    } finally {
      setBusy(null);
      setConfirm(null);
    }
  };

  if (!s) return <p className="text-sm text-slate-500">Loading…</p>;

  let mappingError: string | null = null;
  try { JSON.parse(mappingText); } catch (e) { mappingError = (e as Error).message; }
  const mappingDirty = !mappingError && JSON.stringify(JSON.parse(mappingText)) !== JSON.stringify(s.field_mapping);

  return (
    <>
      <PageHeader title="Settings" subtitle="Secrets and credentials live only in .env and are never shown here" />
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <Card title="Schedule">
          <label className="mb-3 flex items-center gap-2 text-sm">
            <input type="checkbox" checked={s.schedule_enabled} onChange={(e) => save("sched", { schedule_enabled: e.target.checked })} />
            Run the daily pipeline automatically
          </label>
          <label className="label" htmlFor="cron">Cron expression ({s.timezone})</label>
          <div className="flex gap-2">
            <input id="cron" className="input font-mono" value={cron} onChange={(e) => setCron(e.target.value)} />
            <Button variant="secondary" loading={busy === "cron"} disabled={cron === s.daily_schedule} onClick={() => save("cron", { daily_schedule: cron })}>Save</Button>
          </div>
          <p className="mt-2 text-xs text-slate-500">minute hour day month weekday. Default <code>0 17 * * 1-5</code> = 5 PM, Monday–Friday.</p>
          <div className="mt-4">
            <Alert kind={s.auto_submit_effective ? "warning" : "info"}>
              Automatic submission is <b>{s.auto_submit_effective ? "ON" : "OFF"}</b>.{" "}
              {s.auto_submit_env
                ? s.field_mapping_verified ? "Scheduled runs submit without asking." : "AUTO_SUBMIT=true, but it stays off until the mapping is verified."
                : "Set AUTO_SUBMIT=true in .env to allow it. Until then, scheduled runs prepare a preview and wait for your approval."}
            </Alert>
          </div>
        </Card>

        <Card title="AI rewriting">
          <p className="mb-3 text-sm text-slate-600">
            Provider from .env: <b>{s.ai_enabled_env ? `${s.ai_provider} / ${s.ai_model}` : "disabled (AI_ENABLED=false)"}</b>
          </p>
          <label className="flex items-start gap-2 text-sm">
            <input type="checkbox" className="mt-1" disabled={!s.ai_enabled_env} checked={s.ai_consent}
              onChange={(e) => (e.target.checked ? setConfirm("consent") : save("ai", { ai_consent: false }))} />
            <span>I authorise sending my daily notes to the configured AI provider. Without this, only the local deterministic formatter is used.</span>
          </label>
        </Card>

        <Card title="Default ShiftTrack form values">
          <p className="mb-3 text-xs text-slate-500">Used when an update does not set its own value. Keys are referenced by the field mapping (<code>value_key</code>). Project/skill must match the option text shown in ShiftTrack exactly.</p>
          <div className="space-y-2">
            {defaults.map(([k, v], i) => (
              <div key={i} className="flex gap-2">
                <input className="input w-40 font-mono" value={k} onChange={(e) => setDefaults(defaults.map((d, j) => (j === i ? [e.target.value, d[1]] : d)))} />
                <input className="input" value={v} onChange={(e) => setDefaults(defaults.map((d, j) => (j === i ? [d[0], e.target.value] : d)))} />
                <Button variant="ghost" onClick={() => setDefaults(defaults.filter((_, j) => j !== i))} aria-label="Remove">✕</Button>
              </div>
            ))}
          </div>
          <div className="mt-3 flex gap-2">
            <Button variant="secondary" onClick={() => setDefaults([...defaults, ["", ""]])}>Add value</Button>
            <Button loading={busy === "defaults"} onClick={() => save("defaults", { default_form_values: Object.fromEntries(defaults.filter(([k]) => k.trim())) })}>Save values</Button>
          </div>
        </Card>

        <Card title="Environment (read-only)">
          <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-sm">
            <dt className="text-slate-500">ShiftTrack URL</dt><dd className="truncate">{s.shifttrack_url}</dd>
            <dt className="text-slate-500">ShiftTrack account</dt><dd>{s.shifttrack_configured ? s.shifttrack_username_hint : <span className="text-red-700">not configured</span>}</dd>
            <dt className="text-slate-500">Environment</dt><dd>{s.app_env}</dd>
            <dt className="text-slate-500">Browser</dt><dd>{s.browser_headless ? "headless" : "headed"}, {s.browser_timeout} ms timeout</dd>
          </dl>
          <div className="mt-4 flex flex-wrap gap-2">
            <Button variant="secondary" loading={busy === "clear"} onClick={async () => {
              setBusy("clear");
              try { await api.clearSession(); toast.success("Stored ShiftTrack browser session cleared"); } catch (e) { toast.error(e); } finally { setBusy(null); }
            }}>Clear stored ShiftTrack session</Button>
          </div>
        </Card>

        <Card title="Field mapping" className="lg:col-span-2"
          actions={<>
            <Button variant="ghost" onClick={() => setConfirm("reset")}>Reset to defaults</Button>
            <Button variant="secondary" loading={busy === "mapping"} disabled={!!mappingError || !mappingDirty} onClick={() => save("mapping", { field_mapping: JSON.parse(mappingText) }, "Mapping saved (verification reset)")}>Save mapping</Button>
          </>}>
          <div className="mb-3">
            <Alert kind={s.field_mapping_verified ? "success" : "warning"}>
              {s.field_mapping_verified ? (
                <span>Mapping verified. <button className="underline" onClick={() => save("verify", { field_mapping_verified: false }, "Verification revoked")}>Revoke</button></span>
              ) : (
                <span>
                  Not verified. Login selectors were checked against the live site; the work-update form was derived from ShiftTrack&apos;s code and must be confirmed
                  with <b>Inspect form</b> and a <b>Fill form</b> preview before any submission.{" "}
                  <button className="font-medium underline" onClick={() => setConfirm("verify")}>Mark as verified</button>
                </span>
              )}
            </Alert>
          </div>
          <textarea className="input h-[480px] font-mono text-xs" spellCheck={false} value={mappingText} onChange={(e) => setMappingText(e.target.value)} />
          {mappingError && <p className="mt-1 text-xs text-red-700">Invalid JSON: {mappingError}</p>}
          <details className="mt-3 text-xs text-slate-600">
            <summary className="cursor-pointer font-medium">Mapping reference</summary>
            <ul className="mt-2 list-inside list-disc space-y-1">
              <li><code>navigation</code>: steps <code>goto</code> (path), <code>click</code>/<code>wait_for</code> (locator), <code>wait_ms</code>.</li>
              <li>Locator = <code>{"{ candidates: [ {css|role+name|label|placeholder|text|title, exact?, nth?} ] }"}</code>, first visible wins.</li>
              <li>Field <code>type</code>: text, textarea, select, mui_select, autocomplete, radio, checkbox, date (<code>date_mode</code> fill/verify/skip).</li>
              <li>Field <code>source</code>: content (final text), date (<code>format</code>), form_value (<code>value_key</code>), literal (<code>value</code>). Optional <code>when: {"{field, equals}"}</code>.</li>
              <li><code>success</code>: <code>response_url_contains</code> + methods and/or <code>text_any</code>. Without evidence the result is “uncertain”.</li>
            </ul>
          </details>
        </Card>

        <Card title="Dashboard password">
          <div className="space-y-3">
            <input type="password" className="input" placeholder="Current password" autoComplete="current-password" value={pw.current} onChange={(e) => setPw({ ...pw, current: e.target.value })} />
            <input type="password" className="input" placeholder="New password (min 12 characters)" autoComplete="new-password" value={pw.next} onChange={(e) => setPw({ ...pw, next: e.target.value })} />
            <Button disabled={!pw.current || pw.next.length < 12} loading={busy === "pw"} onClick={async () => {
              setBusy("pw");
              try { await api.changePassword(pw.current, pw.next); setPw({ current: "", next: "" }); toast.success("Password changed"); } catch (e) { toast.error(e); } finally { setBusy(null); }
            }}>Change password</Button>
          </div>
        </Card>
      </div>

      <ConfirmDialog open={confirm === "reset"} title="Reset field mapping?" message="Replaces the mapping with the built-in defaults and marks it unverified."
        confirmLabel="Reset" variant="danger" loading={busy === "reset"} onCancel={() => setConfirm(null)} onConfirm={() => save("reset", { reset_field_mapping: true }, "Mapping reset")} />
      <ConfirmDialog open={confirm === "verify"} title="Mark mapping as verified?" confirmLabel="I checked it" loading={busy === "verify"}
        onCancel={() => setConfirm(null)} onConfirm={() => save("verify", { field_mapping_verified: true }, "Mapping verified")}
        message="Only do this after a Fill form preview screenshot showed every field filled correctly on the real ShiftTrack form. Verification enables submissions (and auto-submit when AUTO_SUBMIT=true)." />
      <ConfirmDialog open={confirm === "consent"} title="Send notes to the AI provider?" confirmLabel="I authorise this" loading={busy === "ai"}
        onCancel={() => setConfirm(null)} onConfirm={() => save("ai", { ai_consent: true }, "AI enabled")}
        message={`Your rough notes will be sent to ${s.ai_provider} (${s.ai_model}) each time you generate an update. Make sure this is allowed by your company's policy.`} />
    </>
  );
}
