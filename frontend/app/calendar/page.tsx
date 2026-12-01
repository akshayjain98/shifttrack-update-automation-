"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";

import { useToast } from "@/components/common/Toast";
import { Alert, Button, Card, Modal, PageHeader, StatusBadge } from "@/components/common/ui";
import { api, request } from "@/services/api";

interface CalDay {
  date: string;
  weekday: number;
  nth_saturday: number | null;
  default_working: boolean;
  start: boolean;
  end: boolean;
  source: "default" | "override" | "skipped";
  update: null | { id: string; status: string; final_content: string; length: number; submitted_at: string | null; auto: boolean };
}
interface CalMonth {
  month: string;
  today: string;
  timezone: string;
  work_days: number[];
  saturday_weeks: number[];
  start_window: string;
  end_window: string;
  automation_enabled: boolean;
  pool_size: number;
  days: CalDay[];
}

const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const ORD = ["", "1st", "2nd", "3rd", "4th", "5th"];
const LOCKED = new Set(["submitting", "submitted", "needs_verification"]);
const MIN = 50;

function shiftMonth(m: string, delta: number) {
  const [y, mo] = m.split("-").map(Number);
  const d = new Date(Date.UTC(y, mo - 1 + delta, 1));
  return `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, "0")}`;
}
const monthTitle = (m: string) =>
  new Date(`${m}-01T00:00:00Z`).toLocaleDateString("en-IN", { month: "long", year: "numeric", timeZone: "UTC" });
const longDate = (d: string) =>
  new Date(`${d}T00:00:00Z`).toLocaleDateString("en-IN", { weekday: "long", day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });

export default function CalendarPage() {
  const toast = useToast();
  const [month, setMonth] = useState<string | null>(null);
  const [data, setData] = useState<CalMonth | null>(null);
  const [open, setOpen] = useState<CalDay | null>(null);

  const load = useCallback(async (m: string | null) => {
    const res = await request<CalMonth>(`/calendar${m ? `?month=${m}` : ""}`);
    setData(res);
    setMonth(res.month);
    return res;
  }, []);

  useEffect(() => {
    load(null).catch(toast.error);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const cells = useMemo(() => {
    if (!data) return [];
    const lead = data.days[0].weekday - 1;
    return [...Array(lead).fill(null), ...data.days] as (CalDay | null)[];
  }, [data]);

  const refresh = async () => {
    const res = await load(month);
    if (open) setOpen(res.days.find((d) => d.date === open.date) || null);
  };

  const toggleSaturday = async (n: number) => {
    if (!data) return;
    const weeks = data.saturday_weeks.includes(n) ? data.saturday_weeks.filter((w) => w !== n) : [...data.saturday_weeks, n].sort();
    try {
      await api.saveSettings({ tracker_saturday_weeks: weeks });
      await refresh();
    } catch (e) {
      toast.error(e);
    }
  };

  return (
    <>
      <PageHeader
        title="Calendar"
        subtitle="Choose the days the tracker starts and ends, and write updates in advance"
        actions={
          <div className="flex items-center gap-1">
            <Button variant="secondary" onClick={() => month && load(shiftMonth(month, -1))} aria-label="Previous month">‹</Button>
            <Button variant="secondary" onClick={() => load(null)}>Today</Button>
            <Button variant="secondary" onClick={() => month && load(shiftMonth(month, 1))} aria-label="Next month">›</Button>
          </div>
        }
      />
      {!data ? (
        <p className="text-sm text-slate-500">Loading…</p>
      ) : (
        <>
          {!data.automation_enabled && (
            <div className="mb-4"><Alert kind="warning">Daily automation is OFF. The calendar is saved, but nothing runs until you turn it on (dashboard or Settings).</Alert></div>
          )}
          <Card>
            <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
              <h2 className="text-lg font-semibold text-slate-900">{monthTitle(data.month)}</h2>
              <div className="flex flex-wrap items-center gap-2 text-xs text-slate-600">
                <span>Working Saturdays:</span>
                {[1, 2, 3, 4, 5].map((n) => (
                  <button key={n} onClick={() => toggleSaturday(n)}
                    className={`rounded-full px-2.5 py-1 ${data.saturday_weeks.includes(n) ? "bg-brand-600 text-white" : "bg-slate-100 text-slate-500"}`}>
                    {ORD[n]}
                  </button>
                ))}
              </div>
            </div>

            <div className="grid grid-cols-7 gap-1 text-center text-xs font-medium uppercase text-slate-500">
              {WEEKDAYS.map((w) => <div key={w} className="py-1">{w}</div>)}
            </div>
            <div className="grid grid-cols-7 gap-1">
              {cells.map((d, i) => d === null ? <div key={`b${i}`} /> : (
                <DayCell key={d.date} day={d} today={data.today} onClick={() => setOpen(d)} />
              ))}
            </div>

            <div className="mt-4 flex flex-wrap gap-x-5 gap-y-2 text-xs text-slate-600">
              <span className="flex items-center gap-1"><span className="rounded bg-emerald-100 px-1.5 text-emerald-800">▶ start</span> tracker starts {data.start_window}</span>
              <span className="flex items-center gap-1"><span className="rounded bg-indigo-100 px-1.5 text-indigo-800">■ end</span> session ends {data.end_window} (after 8h30m, or 8h with a break)</span>
              <span className="flex items-center gap-1"><span className="h-2 w-2 rounded-full bg-amber-500" /> changed from the default rule</span>
              <span className="flex items-center gap-1">✎ update written (auto = picked from your list) · ✓ submitted</span>
            </div>
          </Card>
        </>
      )}

      {open && data && <DayPanel day={open} today={data.today} poolSize={data.pool_size} onClose={() => setOpen(null)} onChanged={refresh} />}
    </>
  );
}

function DayCell({ day, today, onClick }: { day: CalDay; today: string; onClick: () => void }) {
  const n = Number(day.date.slice(8));
  const past = day.date < today;
  const isToday = day.date === today;
  const off = !day.start && !day.end;
  const u = day.update;
  return (
    <button onClick={onClick}
      className={`relative flex min-h-[76px] flex-col items-start gap-1 rounded-lg border p-1.5 text-left transition hover:border-brand-500 sm:min-h-[96px] sm:p-2
        ${isToday ? "border-brand-600 ring-2 ring-brand-100" : "border-slate-200"} ${off ? "bg-slate-50" : "bg-white"} ${past ? "opacity-60" : ""}`}>
      <div className="flex w-full items-center justify-between">
        <span className={`text-sm font-semibold ${isToday ? "text-brand-700" : "text-slate-800"}`}>{n}</span>
        {day.source !== "default" && <span className="h-2 w-2 rounded-full bg-amber-500" title="Changed from the default rule" />}
      </div>
      {off ? (
        <span className="text-[11px] text-slate-400">Off</span>
      ) : (
        <div className="flex flex-wrap gap-0.5">
          {day.start && <span className="rounded bg-emerald-100 px-1 text-[10px] text-emerald-800 sm:text-[11px]">▶<span className="hidden sm:inline"> start</span></span>}
          {day.end && <span className="rounded bg-indigo-100 px-1 text-[10px] text-indigo-800 sm:text-[11px]">■<span className="hidden sm:inline"> end</span></span>}
        </div>
      )}
      {u && (
        <span className={`mt-auto truncate text-[10px] sm:text-[11px] ${u.status === "submitted" ? "text-emerald-700" : u.length >= MIN ? "text-slate-600" : "text-amber-700"}`}>
          {u.status === "submitted" ? "✓ submitted" : `✎ ${u.length < MIN ? "too short" : u.auto ? "auto" : "update"}`}
        </span>
      )}
    </button>
  );
}

function DayPanel({ day, today, poolSize, onClose, onChanged }: { day: CalDay; today: string; poolSize: number; onClose: () => void; onChanged: () => Promise<void> }) {
  const toast = useToast();
  const [text, setText] = useState(day.update?.final_content || "");
  const [busy, setBusy] = useState<string | null>(null);
  useEffect(() => setText(day.update?.final_content || ""), [day.date, day.update?.final_content]);
  const locked = !!day.update && LOCKED.has(day.update.status);
  const past = day.date < today;
  const len = text.trim().length;

  const run = (label: string, fn: () => Promise<unknown>, msg?: string) => async () => {
    setBusy(label);
    try {
      await fn();
      await onChanged();
      if (msg) toast.success(msg);
    } catch (e) {
      toast.error(e);
    } finally {
      setBusy(null);
    }
  };
  const setDay = (body: Record<string, unknown>) => request(`/calendar/${day.date}`, { method: "PUT", body: JSON.stringify(body) });

  const saveUpdate = run("save", async () => {
    if (day.update) await api.saveUpdate(day.update.id, { final_content: text });
    else await api.createUpdate({ update_date: day.date, final_content: text } as never);
  }, "Update saved for " + day.date);

  return (
    <Modal open title={longDate(day.date)} onClose={onClose}>
      {past && <div className="mb-3"><Alert kind="info">This day is in the past - changes only affect the record.</Alert></div>}
      <div className="space-y-2">
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={day.start} disabled={!!busy} onChange={(e) => run("t", () => setDay({ start: e.target.checked }))()} />
          <span><b>Start tracker</b> in the morning</span>
        </label>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={day.end} disabled={!!busy} onChange={(e) => run("t", () => setDay({ end: e.target.checked }))()} />
          <span><b>End session</b> in the evening (submits the update below, only after 8h30m tracked, or 8h with a break)</span>
        </label>
        <div className="flex flex-wrap gap-2 pt-1">
          <Button variant="secondary" disabled={!!busy} onClick={run("w", () => setDay({ start: true, end: true }), "Marked as a working day")}>Working day</Button>
          <Button variant="secondary" disabled={!!busy} onClick={run("o", () => setDay({ start: false, end: false }), "Marked as a day off")}>Day off / leave</Button>
          {day.source !== "default" && (
            <Button variant="ghost" disabled={!!busy} onClick={run("r", () => setDay({ reset: true }), "Back to the default rule")}>
              Reset to default ({day.default_working ? "working" : "off"})
            </Button>
          )}
        </div>
        <p className="text-xs text-slate-500">
          {day.source === "default" ? "Following the default rule" : "Custom setting for this day"}
          {day.nth_saturday ? ` · ${ORD[day.nth_saturday]} Saturday of the month` : ""}
        </p>
      </div>

      <div className="mt-5 border-t border-slate-100 pt-4">
        <div className="mb-1 flex items-center justify-between">
          <label className="label mb-0" htmlFor="adv">Work update for this day</label>
          {day.update && <StatusBadge status={day.update.status} />}
        </div>
        <textarea id="adv" rows={5} className="input" disabled={locked} value={text} onChange={(e) => setText(e.target.value)}
          placeholder="What you did / will do that day. Sent to ShiftTrack when the session ends." />
        <div className={`mt-1 text-xs ${len < MIN ? "text-amber-700" : "text-slate-500"}`}>{len} characters (ShiftTrack needs at least {MIN})</div>
        {day.end && !day.update && !locked && (
          <p className="mt-1 text-xs text-slate-500">
            {poolSize > 0
              ? `Leave empty and one of your ${poolSize} saved updates is picked at random that morning.`
              : "No update yet, and your update list (Settings) is empty: the session will not be ended that day."}
          </p>
        )}
        {day.update?.auto && <p className="mt-1 text-xs text-slate-500">Picked at random from your update list - edit it if you like.</p>}
        <div className="mt-3 flex flex-wrap items-center gap-2">
          {!locked && (
            <Button onClick={saveUpdate} loading={busy === "save"} disabled={len < MIN || text === (day.update?.final_content || "")}>Save update</Button>
          )}
          {!locked && poolSize > 0 && (
            <Button variant="secondary" loading={busy === "rnd"} onClick={run("rnd", () => api.randomUpdate(day.date), "Picked a random update")}>Random from my list</Button>
          )}
          <Link href={day.update ? `/updates/${day.update.id}` : `/updates/new?date=${day.date}`} className="text-sm text-brand-600 underline">
            Open full editor (notes, AI generate)
          </Link>
          <Button variant="secondary" className="ml-auto" onClick={onClose}>Close</Button>
        </div>
      </div>
    </Modal>
  );
}
