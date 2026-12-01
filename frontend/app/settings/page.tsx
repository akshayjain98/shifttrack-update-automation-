"use client";

import { useEffect, useState } from "react";

import { useToast } from "@/components/common/Toast";
import { Alert, Button, Card, ConfirmDialog, PageHeader } from "@/components/common/ui";
import { AccountsManager } from "@/components/settings/AccountsManager";
import { api } from "@/services/api";
import type { AppSettings } from "@/types";

const TABS = [
  { id: "tracker", label: "Tracker automation", hint: "Windows, work days, minimum hours" },
  { id: "updates", label: "Updates", hint: "Your update list and AI" },
  { id: "accounts", label: "ShiftTrack accounts", hint: "Logins the automation runs for" },
  { id: "shifttrack", label: "ShiftTrack", hint: "Mode, project defaults, session" },
  { id: "mapping", label: "Field mapping", hint: "Browser mode selectors" },
  { id: "account", label: "Dashboard password", hint: "Sign-in for this dashboard" },
] as const;
type TabId = (typeof TABS)[number]["id"];
const isTab = (x: string): x is TabId => TABS.some((t) => t.id === x);

function tabBadge(id: TabId, s: AppSettings): { kind: "ok" | "warn" | "muted"; text: string } | null {
  if (id === "accounts") return s.multi_account ? { kind: "ok", text: "Multi" } : { kind: "muted", text: "Default only" };
  if (id === "tracker") return s.automation_enabled ? { kind: "ok", text: "On" } : { kind: "muted", text: "Off" };
  if (id === "shifttrack") {
    const ok = s.shifttrack_mode === "api" ? s.api_verified : s.field_mapping_verified;
    return { kind: ok ? "ok" : "warn", text: s.shifttrack_mode === "api" ? "API" : "Browser" };
  }
  if (id === "mapping") return s.shifttrack_mode === "api" ? { kind: "muted", text: "Unused" } : s.field_mapping_verified ? { kind: "ok", text: "Verified" } : { kind: "warn", text: "Unverified" };
  return null;
}

// Two formats are accepted (and can be mixed):
//  * one update per line ("1. text" numbering is stripped);
//  * a heading line such as "1st", "2nd", "Day 3", "#4" or "5." followed by the lines of that update.
//    A block with several lines becomes one bullet-point update ("- a\n- b"); blank lines are ignored.
const POOL_HEADING = /^\s*(?:#|day|update)?\s*\d+\s*(?:st|nd|rd|th)?\s*[.):-]?\s*$/i;
const POOL_BULLET = /^\s*(?:[-*•●▪◦‣>]+|\d+[.)])\s*/;
const poolItems = (t: string): string[] => {
  const items: string[] = [];
  let block: string[] | null = null;
  const flush = () => {
    if (block?.length) items.push(block.length === 1 ? block[0] : block.map((x) => `- ${x}`).join("\n"));
    block = null;
  };
  for (const raw of t.replace(/\r/g, "").split("\n")) {
    if (POOL_HEADING.test(raw)) { flush(); block = []; continue; }
    const line = raw.replace(POOL_BULLET, "").trim();
    if (!line) continue;
    if (block) block.push(line);
    else items.push(line);
  }
  flush();
  return items;
};
const ordinal = (n: number) => {
  const s = n % 100 >= 11 && n % 100 <= 13 ? "th" : ({ 1: "st", 2: "nd", 3: "rd" } as Record<number, string>)[n % 10] || "th";
  return `${n}${s}`;
};
// Back to editable text: plain lines, or numbered blocks as soon as one update has several lines.
const poolText = (items: string[]) =>
  items.some((x) => x.includes("\n")) ? items.map((x, i) => `${ordinal(i + 1)}\n${x}`).join("\n\n") : items.join("\n");
const poolLines = (t: string) => poolItems(t).length;
const poolShort = (t: string) => poolItems(t).filter((x) => x.length < 50).length;

export default function SettingsPage() {
  const toast = useToast();
  const [s, setS] = useState<AppSettings | null>(null);
  const [tk, setTk] = useState({ start: "", end: "", minH: "8.5", days: [] as number[], skip: "", fallback: "" });
  const [brk, setBrk] = useState({ window: "", minutes: "30" });
  const [mappingText, setMappingText] = useState("");
  const [defaults, setDefaults] = useState<[string, string][]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<"reset" | "verify" | "consent" | null>(null);
  const [pw, setPw] = useState({ current: "", next: "" });
  const [pool, setPool] = useState("");
  const [tab, setTab] = useState<TabId>("tracker");

  // The tab lives in the URL hash (/settings#shifttrack) so links and reloads keep it.
  useEffect(() => {
    const read = () => { const h = window.location.hash.slice(1); if (isTab(h)) setTab(h); };
    read();
    window.addEventListener("hashchange", read);
    return () => window.removeEventListener("hashchange", read);
  }, []);
  const selectTab = (id: TabId) => {
    setTab(id);
    window.history.replaceState(null, "", `#${id}`);
  };

  const hydrate = (x: AppSettings) => {
    setS(x);
    setTk({ start: x.tracker_start_window, end: x.tracker_end_window, minH: String(x.tracker_min_work_minutes / 60),
      days: x.tracker_work_days, skip: x.tracker_skip_dates.join(", "), fallback: x.fallback_update_text });
    setBrk({ window: x.tracker_break_window, minutes: String(x.tracker_break_minutes) });
    setMappingText(JSON.stringify(x.field_mapping, null, 2));
    setPool(poolText(x.update_pool));
    setDefaults(Object.entries(x.default_form_values));
  };

  useEffect(() => {
    api.settings().then(hydrate).catch(toast.error);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  // A project picked under ShiftTrack accounts changes default_form_values: reload before showing them.
  useEffect(() => {
    if (tab === "shifttrack") api.settings().then(hydrate).catch(toast.error);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab]);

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
      <PageHeader title="Settings" subtitle={s.multi_account && s.account_label
        ? <>Tracker, updates and form values below are for <b>{s.account_label}</b>; mode, AI and field mapping apply to every account</>
        : "Passwords are stored encrypted and never shown here"} />
      <div className="flex flex-col gap-6 lg:flex-row lg:items-start">
        <nav aria-label="Settings sections" className="-mx-1 flex gap-1 overflow-x-auto pb-1 lg:sticky lg:top-4 lg:mx-0 lg:w-56 lg:shrink-0 lg:flex-col lg:overflow-visible lg:pb-0">
          {TABS.map((t) => {
            const active = tab === t.id;
            const badge = tabBadge(t.id, s);
            return (
              <button key={t.id} type="button" onClick={() => selectTab(t.id)} aria-current={active ? "page" : undefined}
                className={`flex shrink-0 items-center justify-between gap-2 rounded-lg px-3 py-2 text-left text-sm whitespace-nowrap ${active ? "bg-brand-50 font-medium text-brand-700" : "text-slate-600 hover:bg-slate-100"}`}>
                <span>
                  {t.label}
                  <span className="hidden text-xs font-normal text-slate-500 lg:block">{t.hint}</span>
                </span>
                {badge && <span className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${badge.kind === "ok" ? "bg-emerald-100 text-emerald-800" : badge.kind === "warn" ? "bg-amber-100 text-amber-800" : "bg-slate-100 text-slate-600"}`}>{badge.text}</span>}
              </button>
            );
          })}
        </nav>

        <div className="min-w-0 flex-1 space-y-6">
          {tab === "tracker" && (
            <>
            <Card title="Tracker automation">
              <label className="mb-4 flex items-center gap-2 text-sm">
                <input type="checkbox" checked={s.automation_enabled} onChange={(e) => save("auto", { automation_enabled: e.target.checked })} />
                <span><b>Start and end my ShiftTrack tracker automatically</b> on work days</span>
              </label>
              <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
                <div>
                  <label className="label" htmlFor="sw">Start between ({s.timezone})</label>
                  <input id="sw" className="input font-mono" value={tk.start} onChange={(e) => setTk({ ...tk, start: e.target.value })} placeholder="09:50-10:00" />
                </div>
                <div>
                  <label className="label" htmlFor="ew">End between</label>
                  <input id="ew" className="input font-mono" value={tk.end} onChange={(e) => setTk({ ...tk, end: e.target.value })} placeholder="18:00-18:30" />
                </div>
                <div>
                  <label className="label" htmlFor="mh">Minimum tracked hours before ending</label>
                  <input id="mh" type="number" step="0.25" min="0" max="16" className="input" value={tk.minH} onChange={(e) => setTk({ ...tk, minH: e.target.value })} />
                </div>
              </div>
              <p className="mt-2 text-xs text-slate-500">A new random moment is picked inside each window every day. The session is only ended once ShiftTrack shows at least the minimum tracked time; if it is not reached at the planned end, the end moves to when it will be (plus 1-4 random minutes).</p>
              <div className="mt-4">
                <span className="label">Work days <span className="font-normal text-slate-500">(Saturday here = every Saturday; for 2nd/4th Saturdays leave it off and use the Calendar page)</span></span>
                <div className="flex flex-wrap gap-2">
                  {["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map((d, i) => {
                    const n = i + 1, on = tk.days.includes(n);
                    return (
                      <button key={d} type="button" onClick={() => setTk({ ...tk, days: on ? tk.days.filter((x) => x !== n) : [...tk.days, n].sort() })}
                        className={`rounded-lg px-3 py-1.5 text-sm ${on ? "bg-brand-600 text-white" : "bg-slate-100 text-slate-600"}`}>{d}</button>
                    );
                  })}
                </div>
              </div>
              <div className="mt-4 grid grid-cols-1 gap-4 md:grid-cols-2">
                <div>
                  <label className="label" htmlFor="skip">Extra skip dates (easier: click a day on the Calendar page)</label>
                  <input id="skip" className="input font-mono" value={tk.skip} onChange={(e) => setTk({ ...tk, skip: e.target.value })} placeholder="2026-12-25, 2026-12-31" />
                </div>
                <div>
                  <label className="label" htmlFor="fb">Fallback update text (only used if your update list is empty)</label>
                  <textarea id="fb" rows={2} className="input" value={tk.fallback} onChange={(e) => setTk({ ...tk, fallback: e.target.value })}
                    placeholder="Used only if you did not write today's update. Empty = the session is NOT ended without an update." />
                </div>
              </div>
              <div className="mt-4 flex flex-wrap items-center gap-3">
                <Button loading={busy === "tracker"} onClick={() => save("tracker", {
                  tracker_start_window: tk.start, tracker_end_window: tk.end,
                  tracker_min_work_minutes: Math.round(parseFloat(tk.minH || "0") * 60), tracker_work_days: tk.days,
                  tracker_skip_dates: tk.skip.split(",").map((x) => x.trim()).filter(Boolean), fallback_update_text: tk.fallback,
                })}>Save tracker settings</Button>
                <span className="text-xs text-slate-500">Project and work type used when starting: see <button type="button" className="underline" onClick={() => selectTab("shifttrack")}>ShiftTrack → Default form values</button>.</span>
              </div>
              <div className="mt-4">
                <Alert kind={s.auto_submit_effective ? "info" : "warning"}>
                  Automatic End Session is <b>{s.auto_submit_effective ? "ON" : "OFF"}</b>.{" "}
                  {s.auto_submit_env
                    ? (s.shifttrack_mode === "api" ? s.api_verified : s.field_mapping_verified) ? "At the end time the update is submitted and the session ended without asking." : s.shifttrack_mode === "api" ? "AUTO_SUBMIT=true, but it stays off until a successful API connection test." : "AUTO_SUBMIT=true, but it stays off until the mapping is verified."
                    : "Set AUTO_SUBMIT=true in .env. Until then the end time only prepares a preview and waits for your approval (the tracker keeps running)."}
                </Alert>
              </div>
            </Card>

            <Card title="Break">
              <label className="mb-4 flex items-center gap-2 text-sm">
                <input type="checkbox" checked={s.tracker_break_enabled} disabled={s.shifttrack_mode !== "api" && !s.tracker_break_enabled}
                  onChange={(e) => save("break", { tracker_break_enabled: e.target.checked, tracker_break_window: brk.window,
                    tracker_break_minutes: parseInt(brk.minutes || "0", 10) }, e.target.checked ? "Daily break enabled" : "Daily break disabled")} />
                <span><b>Pause the tracker for a daily break</b></span>
              </label>
              <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
                <div>
                  <label className="label" htmlFor="bw">Break starts between ({s.timezone})</label>
                  <input id="bw" className="input font-mono" value={brk.window} onChange={(e) => setBrk({ ...brk, window: e.target.value })} placeholder="13:30-13:45" />
                </div>
                <div>
                  <label className="label" htmlFor="bm">Break length (minutes)</label>
                  <input id="bm" type="number" step="1" min="25" max="60" className="input" value={brk.minutes} onChange={(e) => setBrk({ ...brk, minutes: e.target.value })} />
                </div>
                <div className="flex items-end">
                  <Button loading={busy === "break-save"} disabled={brk.window === s.tracker_break_window && brk.minutes === String(s.tracker_break_minutes)}
                    onClick={() => save("break-save", { tracker_break_window: brk.window, tracker_break_minutes: parseInt(brk.minutes || "0", 10) }, "Break saved")}>Save break</Button>
                </div>
              </div>
              <p className="mt-2 text-xs text-slate-500">
                At a random moment in the window the tracker is paused (ShiftTrack shows <b>BREAK</b> and does not count the time), then resumed after the break length (25-60 min, usually 25-30).
                With the break taken, <b>{(Math.max(0, s.tracker_min_work_minutes - 30) / 60).toFixed(2).replace(/\.?0+$/, "")}h</b> tracked is enough to end the session; without a break the minimum above applies (<b>{(s.tracker_min_work_minutes / 60).toFixed(2).replace(/\.?0+$/, "")}h</b>).
                The break must start after the start window and be over before the end window.
              </p>
              {s.shifttrack_mode !== "api" && (
                <div className="mt-3"><Alert kind="warning">The break works in direct API mode only (ShiftTrack → connection mode).{s.tracker_break_enabled ? " It is switched on but inactive until you change the mode." : ""}</Alert></div>
              )}
            </Card>
            </>
          )}
          {tab === "updates" && (
            <>
            <Card title="My update list"
              actions={<Button loading={busy === "pool"} disabled={pool === poolText(s.update_pool)}
                onClick={() => save("pool", { update_pool: poolItems(pool) }, "Update list saved")}>Save list</Button>}>
              <p className="mb-3 text-sm text-slate-600">
                One update per line, or bullet-point updates: a heading line like <b>1st</b>, <b>2nd</b>… followed by the points of that update ({poolLines(pool)} updates entered). On every working day without an update you wrote yourself, one of these is picked
                <b> at random</b> (never one used in the last 10 days) and submitted when the session ends. Each must be at least 50 characters.
              </p>
              <textarea className="input h-72 text-sm" spellCheck value={pool} onChange={(e) => setPool(e.target.value)}
                placeholder="Attended the daily stand-up meeting and shared my progress with the team..." />
              {poolShort(pool) > 0 && <p className="mt-1 text-xs text-amber-700">{poolShort(pool)} update(s) shorter than 50 characters.</p>}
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
            </>
          )}
          {tab === "accounts" && <AccountsManager settings={s} />}
          {tab === "shifttrack" && (
            <>
            <Card title="ShiftTrack connection mode">
              <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                {([
                  ["api", "Direct API (recommended)", "Sends the same requests the ShiftTrack web app sends. Fast, no browser. Preview shows the exact request; no screenshots."],
                  ["browser", "Browser (Playwright)", "Opens ShiftTrack in a headless browser and clicks through the UI using the field mapping below. Slower, with screenshots. Use as a fallback."],
                ] as const).map(([mode, title, text]) => {
                  const on = s.shifttrack_mode === mode;
                  return (
                    <button key={mode} type="button" disabled={busy === "mode" || on}
                      onClick={() => save("mode", { shifttrack_mode: mode }, `Switched to ${mode === "api" ? "direct API" : "browser"} mode`)}
                      className={`rounded-lg border p-3 text-left text-sm ${on ? "border-brand-600 bg-brand-50 ring-1 ring-brand-600" : "border-slate-200 hover:border-slate-400"}`}>
                      <div className="flex items-center gap-2 font-medium">
                        <input type="radio" readOnly checked={on} /> {title}
                      </div>
                      <p className="mt-1 text-xs text-slate-600">{text}</p>
                    </button>
                  );
                })}
              </div>
              <div className="mt-3">
                {s.shifttrack_mode === "api" ? (
                  <Alert kind={s.api_verified ? "success" : "warning"}>
                    {s.api_verified
                      ? "API connection verified for this account. Submissions and automatic End Session are allowed."
                      : "Not verified yet: run Test connection / login on the dashboard once. Submissions stay blocked until then."}
                  </Alert>
                ) : (
                  <Alert kind={s.field_mapping_verified ? "success" : "warning"}>
                    {s.field_mapping_verified ? "Browser mode with a verified field mapping." : "Browser mode needs a verified field mapping (see Field mapping below) before submissions."}
                  </Alert>
                )}
              </div>
              <p className="mt-2 text-xs text-slate-500">
                Applies from the next job (a job that is already running finishes in its current mode). Default from .env: SHIFTTRACK_MODE={s.shifttrack_mode_env}.
              </p>
            </Card>

            <Card title="Default ShiftTrack form values">
              <p className="mb-3 text-xs text-slate-500">Easiest: pick the project with <button type="button" className="underline" onClick={() => selectTab("accounts")}>ShiftTrack accounts → Sync → Projects</button>, which fills <code>project</code>, <code>project_id</code> and <code>billing_type</code> from the account&apos;s own ShiftTrack list. <code>project</code>: part of the project name in the tracker&apos;s project list. <code>billing_type</code>: Billable or Non-Billable. <code>non_billable_reason</code>: only needed if ShiftTrack asks for it. <code>hours</code>: Billable Hours (billable sessions only).</p>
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
                <dt className="text-slate-500">ShiftTrack account</dt><dd>{s.shifttrack_configured ? `${s.account_label} (${s.shifttrack_username_hint})` : <span className="text-red-700">not configured (add one under ShiftTrack accounts)</span>}</dd>
                <dt className="text-slate-500">Environment</dt><dd>{s.app_env}</dd>
                <dt className="text-slate-500">Mode</dt><dd>{s.shifttrack_mode === "api" ? `Direct API${s.api_verified ? " (verified)" : " (not verified yet)"}` : "Browser (Playwright)"}</dd>
                <dt className="text-slate-500">Browser</dt><dd>{s.browser_headless ? "headless" : "headed"}, {s.browser_timeout} ms timeout</dd>
              </dl>
              <div className="mt-4 flex flex-wrap gap-2">
                <Button variant="secondary" loading={busy === "clear"} onClick={async () => {
                  setBusy("clear");
                  try { await api.clearSession(); toast.success("Stored ShiftTrack browser session cleared"); } catch (e) { toast.error(e); } finally { setBusy(null); }
                }}>Clear stored ShiftTrack session</Button>
              </div>
            </Card>
            </>
          )}
          {tab === "mapping" && (
            <>
            <Card title="Field mapping"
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
            </>
          )}
          {tab === "account" && (
            <>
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
            </>
          )}
        </div>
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
