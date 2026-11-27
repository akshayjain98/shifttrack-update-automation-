"use client";

import { useEffect, useState } from "react";

import { api, selectAccount, selectedAccount } from "@/services/api";
import type { ShiftTrackAccount } from "@/types";

/**
 * Picks which ShiftTrack account the dashboard shows and controls. Only shown in API mode
 * (browser mode is single-account) and only when there is more than one account.
 */
export function AccountSwitcher({ className = "" }: { className?: string }) {
  const [accounts, setAccounts] = useState<ShiftTrackAccount[]>([]);
  const [multi, setMulti] = useState(false);
  const [current, setCurrent] = useState<string | null>(null);

  useEffect(() => {
    Promise.all([api.settings(), api.accounts()])
      .then(([s, list]) => {
        setMulti(s.multi_account);
        setAccounts(list);
        setCurrent(s.account_id);
        // Browser mode is single-account: drop a stale selection so every page shows the default account.
        if (!s.multi_account && selectedAccount()) {
          selectAccount(null);
          window.location.reload();
        }
      })
      .catch(() => {});
  }, []);

  const active = accounts.filter((a) => a.is_active || a.id === current);
  if (!multi || active.length < 2) return null;

  return (
    <label className={`flex items-center gap-2 text-sm ${className}`}>
      <span className="text-slate-500">Account</span>
      <select
        className="rounded-lg border border-slate-200 bg-white px-2 py-1 text-sm"
        value={current ?? ""}
        onChange={(e) => {
          selectAccount(e.target.value || null);
          window.location.reload(); // every page reloads its data for the new account
        }}
      >
        {active.map((a) => (
          <option key={a.id} value={a.id}>
            {a.label}{a.is_default ? " (default)" : ""}{a.is_active ? "" : " (disabled)"}
          </option>
        ))}
      </select>
    </label>
  );
}
