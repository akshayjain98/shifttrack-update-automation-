"use client";

import { useCallback, useEffect, useState } from "react";

import { useToast } from "@/components/common/Toast";
import { Alert, Button, Card, ConfirmDialog, Modal } from "@/components/common/ui";
import { api, selectAccount, selectedAccount } from "@/services/api";
import type { AppSettings, ShiftTrackAccount } from "@/types";

type Form = { id: string | null; label: string; username: string; password: string };
const EMPTY: Form = { id: null, label: "", username: "", password: "" };

/** Add / edit / test the ShiftTrack accounts the automation runs for. Passwords are write-only. */
export function AccountsManager({ settings }: { settings: AppSettings }) {
  const toast = useToast();
  const [accounts, setAccounts] = useState<ShiftTrackAccount[] | null>(null);
  const [form, setForm] = useState<Form | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [remove, setRemove] = useState<ShiftTrackAccount | null>(null);
  const [testing, setTesting] = useState<Record<string, string>>({});

  const load = useCallback(() => api.accounts().then(setAccounts).catch(toast.error), [toast]);
  useEffect(() => { load(); }, [load]);

  const act = async (key: string, fn: () => Promise<unknown>, msg: string) => {
    setBusy(key);
    try {
      await fn();
      toast.success(msg);
      await load();
    } catch (e) {
      toast.error(e);
    } finally {
      setBusy(null);
    }
  };

  const save = async () => {
    if (!form) return;
    const body = {
      label: form.label.trim(),
      ...(form.username.trim() ? { username: form.username.trim() } : {}),
      ...(form.password ? { password: form.password } : {}),
    };
    await act("save", () => (form.id ? api.updateAccount(form.id, body)
      : api.createAccount({ ...body, username: form.username.trim(), password: form.password })),
      form.id ? "Account saved" : "Account added. Run Test login to verify it.");
    setForm(null);
  };

  const test = async (acc: ShiftTrackAccount) => {
    setTesting((t) => ({ ...t, [acc.id]: "running" }));
    try {
      const job = await api.testAccount(acc.id);
      for (let i = 0; i < 40; i++) {
        await new Promise((r) => setTimeout(r, 1500));
        const ex = await api.execution(job.execution_id, acc.id);
        if (ex.execution_status !== "running") {
          setTesting((t) => ({ ...t, [acc.id]: ex.execution_status === "success" ? "ok" : ex.error_message || ex.execution_status }));
          break;
        }
      }
    } catch (e) {
      setTesting((t) => ({ ...t, [acc.id]: e instanceof Error ? e.message : "failed" }));
    }
    load();
  };

  const viewing = settings.account_id;
  const browserMode = !settings.multi_account;

  return (
    <Card title="ShiftTrack accounts" actions={<Button onClick={() => setForm(EMPTY)}>Add account</Button>}>
      {browserMode ? (
        <div className="mb-3"><Alert kind="warning">Browser mode runs <b>only the default account</b>. Switch to Direct API mode (ShiftTrack tab) to automate every active account in parallel.</Alert></div>
      ) : (
        <p className="mb-3 text-sm text-slate-600">
          Every active account gets its own random start/end times, update list, calendar and history, and runs in parallel.
          Pick the account to view and edit with the <b>Account</b> selector in the header.
        </p>
      )}
      {accounts === null ? <p className="text-sm text-slate-500">Loading…</p> : accounts.length === 0 ? (
        <Alert kind="warning">No ShiftTrack account yet. Add one to start automating.</Alert>
      ) : (
        <ul className="divide-y divide-slate-100">
          {accounts.map((a) => {
            const t = testing[a.id];
            return (
              <li key={a.id} className="flex flex-col gap-2 py-3 md:flex-row md:items-center md:justify-between">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2 font-medium">
                    {a.label}
                    {a.is_default && <span className="rounded-full bg-brand-50 px-2 py-0.5 text-[11px] text-brand-700">default</span>}
                    {a.id === viewing && <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[11px] text-slate-600">viewing</span>}
                    {!a.is_active && <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[11px] text-slate-600">disabled</span>}
                    <span className={`rounded-full px-2 py-0.5 text-[11px] ${a.api_verified ? "bg-emerald-100 text-emerald-800" : "bg-amber-100 text-amber-800"}`}>
                      {a.api_verified ? "API verified" : "not verified"}
                    </span>
                  </div>
                  <div className="text-xs text-slate-500">
                    {a.username_hint} · automation {a.automation_enabled ? "on" : "off"}
                    {a.today.date && ` · today: start ${a.today.start_status}, end ${a.today.end_status}`}
                    {a.busy && " · job running"}
                  </div>
                  {t && t !== "running" && (
                    <div className={`text-xs ${t === "ok" ? "text-emerald-700" : "text-red-700"}`}>{t === "ok" ? "Login OK" : `Login failed: ${t}`}</div>
                  )}
                </div>
                <div className="flex flex-wrap gap-2">
                  <Button variant="secondary" loading={t === "running"} disabled={browserMode && !a.is_default}
                    onClick={() => test(a)}>Test login</Button>
                  {a.id !== viewing && settings.multi_account && a.is_active && (
                    <Button variant="ghost" onClick={() => { selectAccount(a.id); window.location.reload(); }}>View</Button>
                  )}
                  <Button variant="ghost" onClick={() => setForm({ id: a.id, label: a.label, username: "", password: "" })}>Edit</Button>
                  {!a.is_default && a.is_active && (
                    <Button variant="ghost" loading={busy === `def-${a.id}`} onClick={() => act(`def-${a.id}`, () => api.makeDefaultAccount(a.id), `${a.label} is now the default account`)}>Make default</Button>
                  )}
                  {!a.is_default && (
                    <Button variant="ghost" loading={busy === `act-${a.id}`}
                      onClick={() => act(`act-${a.id}`, () => api.updateAccount(a.id, { is_active: !a.is_active }), a.is_active ? "Account disabled" : "Account enabled")}>
                      {a.is_active ? "Disable" : "Enable"}
                    </Button>
                  )}
                  {(!a.is_default || accounts.length === 1) && <Button variant="ghost" onClick={() => setRemove(a)}>Delete</Button>}
                </div>
              </li>
            );
          })}
        </ul>
      )}

      <Modal open={form !== null} title={form?.id ? "Edit ShiftTrack account" : "Add ShiftTrack account"} onClose={() => setForm(null)}>
        {form && (
          <div className="space-y-3">
            <div>
              <label className="label" htmlFor="acc-label">Name (shown in the dashboard)</label>
              <input id="acc-label" className="input" value={form.label} onChange={(e) => setForm({ ...form, label: e.target.value })} placeholder="e.g. Priya" />
            </div>
            <div>
              <label className="label" htmlFor="acc-user">ShiftTrack email or employee ID{form.id && " (leave empty to keep)"}</label>
              <input id="acc-user" className="input" autoComplete="off" value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} />
            </div>
            <div>
              <label className="label" htmlFor="acc-pw">ShiftTrack password{form.id && " (leave empty to keep)"}</label>
              <input id="acc-pw" type="password" className="input" autoComplete="new-password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} />
              <p className="mt-1 text-xs text-slate-500">Stored encrypted with APP_SECRET_KEY and never shown again. Changing it signs the account out.</p>
            </div>
            <div className="flex justify-end gap-2">
              <Button variant="ghost" onClick={() => setForm(null)}>Cancel</Button>
              <Button loading={busy === "save"} onClick={save}
                disabled={!form.label.trim() || (!form.id && (!form.username.trim() || !form.password))}>Save</Button>
            </div>
          </div>
        )}
      </Modal>

      <ConfirmDialog open={remove !== null} title={`Delete ${remove?.label ?? "account"}?`} confirmLabel="Delete" variant="danger"
        loading={busy === "delete"} onCancel={() => setRemove(null)}
        onConfirm={async () => {
          const r = remove;
          setRemove(null);
          if (!r) return;
          await act("delete", () => api.deleteAccount(r.id), "Account deleted");
          if (selectedAccount() === r.id) { selectAccount(null); window.location.reload(); }
        }}
        message="This deletes the account with its settings, calendar, updates and history in this app. Nothing is changed on ShiftTrack." />
    </Card>
  );
}
