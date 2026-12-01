"""Scheduler worker process: `python -m app.scheduler.scheduler`.

Every day (on configured work days, unless the date is skipped) it plans:

Which days run comes from the calendar: Mon-Fri + the 2nd/4th Saturday by default, with per-day
overrides (start only, end only, both, none) set on the dashboard's Calendar page.

* **start** - a random moment inside the start window (default 09:50-10:00 IST): Start Tracker
  (skipped if the tracker is already running).
* **break** - optional (Settings -> Break, API mode): pause the tracker at a random moment inside the
  break window (default 13:30-13:45) and resume it after the break length (25-60 min, default 30).
  Break time is not tracked, and with the break taken 8h tracked is enough instead of 8h30m.
  The resume is retried until it works: the tracker is never left paused.
* **end**   - a random moment inside the end window (default 18:00-18:30 IST): write the daily
  update and End Session - but only once ShiftTrack shows at least the minimum work time
  (default 8h30m). If not yet reached, the end is re-planned for the moment it will be, plus a
  small random delay. Retries stop at 23:30.

The plan is stored in the database (so restarts don't re-roll it) and shown on the dashboard.
A sync every minute picks up settings changes made in the dashboard.

Multiple ShiftTrack accounts: in API mode every active account gets its own AccountPlanner (own
random times, own plan, own jobs ``tracker-start:<account id>``), and their jobs run in parallel in
APScheduler's thread pool. Browser mode is single-account: only the default account is planned.
"""
from __future__ import annotations

import logging
import random
import signal
import threading
import uuid
from datetime import date, datetime, time, timedelta

from apscheduler.executors.pool import ThreadPoolExecutor
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.date import DateTrigger

from app.core.config import get_settings
from app.core.database import db_session
from app.core.logging import configure_logging
from app.models import ExecutionStatus
from app.repositories.account_repository import AccountRepository
from app.scheduler import jobs
from app.services.settings_service import SettingsService
from app.utils.helpers import utcnow
from app.utils.validators import window_minutes

log = logging.getLogger("scheduler")
START_JOB, END_JOB = "tracker-start", "tracker-end"   # job ids are "<prefix>:<account id>"
BREAK_JOB, RESUME_JOB = "tracker-break", "tracker-resume"
MAX_WORKERS = 20                                       # parallel jobs across accounts (API mode)
START_GRACE = timedelta(minutes=45)   # a missed start (e.g. restart) is still run within this delay
END_CUTOFF = time(23, 30)             # stop retrying the end after this local time
BREAK_GRACE = timedelta(minutes=5)    # a missed break start (e.g. restart) is still taken within this delay
BREAK_RETRIES = 5                     # pause attempts when another job of the account is running


def random_in_window(day: date, window: str, tz, rng: random.Random) -> datetime:  # noqa: ANN001
    a, b = window_minutes(window)
    seconds = rng.randint(a * 60, b * 60)
    return datetime.combine(day, time(0), tzinfo=tz) + timedelta(seconds=seconds)


def break_key(brk: dict | None) -> str | None:
    """What the break part of a plan was rolled from ({"window", "minutes"}, None = no break)."""
    return f"{brk['window']}/{brk['minutes']}m" if brk else None


def break_fields(day: date, brk: dict | None, tz, rng: random.Random) -> dict:  # noqa: ANN001
    """Break start (random in the window) and resume (start + length + 0-90 s) for a day."""
    if not brk:
        return {"break_at": None, "resume_at": None, "break_minutes": 0, "break_status": "off"}
    at = random_in_window(day, brk["window"], tz, rng)
    resume = at + timedelta(minutes=int(brk["minutes"]), seconds=rng.randint(0, 90))
    return {"break_at": at.isoformat(), "resume_at": resume.isoformat(), "break_minutes": int(brk["minutes"]),
            "break_status": "pending"}


def new_plan(day: date, start_window: str, end_window: str, tz, rng: random.Random | None = None,  # noqa: ANN001
             brk: dict | None = None) -> dict:
    rng = rng or random.SystemRandom()
    return {
        "date": day.isoformat(),
        "start_at": random_in_window(day, start_window, tz, rng).isoformat(),
        "end_at": random_in_window(day, end_window, tz, rng).isoformat(),
        "start_status": "pending",
        "end_status": "pending",
        "end_attempts": 0,
        **break_fields(day, brk, tz, rng),
        "windows": {"start": start_window, "end": end_window, "break": break_key(brk)},
        "notes": [],
    }


def job_id(prefix: str, account_id: uuid.UUID | None) -> str:
    return f"{prefix}:{account_id or 'none'}"


class AccountPlanner:
    """Today's start/end plan and jobs for one ShiftTrack account."""

    def __init__(self, worker: "SchedulerWorker", account_id: uuid.UUID | None) -> None:
        self.worker = worker
        self.account_id = account_id
        self.start_job = job_id(START_JOB, account_id)
        self.end_job = job_id(END_JOB, account_id)
        self.break_job = job_id(BREAK_JOB, account_id)
        self.resume_job = job_id(RESUME_JOB, account_id)
        self._lock = threading.RLock()
        self._busy: set[str] = set()  # jobs currently executing (never re-scheduled while running)

    @property
    def scheduler(self) -> BlockingScheduler:
        return self.worker.scheduler

    @property
    def tz(self):  # noqa: ANN201
        return self.worker.tz

    def now(self) -> datetime:
        return self.worker.now()

    def _settings(self, db) -> SettingsService:  # noqa: ANN001
        return SettingsService(db, self.worker.cfg, account_id=self.account_id)

    # ------------------------------------------------------------------ plan
    def _load(self) -> tuple[dict, dict]:
        with db_session() as db:
            s = self._settings(db)
            conf = {
                "enabled": s.automation_enabled(),
                "start_window": s.start_window(),
                "end_window": s.end_window(),
                "break": {"window": s.break_window(), "minutes": s.break_minutes()} if s.break_enabled() else None,
                "day": s.day_plan(self.now().date()),
            }
            return conf, s.tracker_plan()

    def _save_plan(self, plan: dict) -> None:
        with db_session() as db:
            self._settings(db).set_tracker_plan(plan)
            db.commit()

    def remove_jobs(self) -> None:
        for jid in (self.start_job, self.end_job, self.break_job, self.resume_job):
            if jid not in self._busy and self.scheduler.get_job(jid):
                self.scheduler.remove_job(jid)

    def sync(self) -> dict:
        """Ensure today's plan exists and the one-off jobs match it. Returns the plan."""
        with self._lock:
            conf, plan = self._load()
            today = self.now().date()
            windows = {"start": conf["start_window"], "end": conf["end_window"], "break": break_key(conf["break"])}
            if plan.get("date") != today.isoformat():
                plan = new_plan(today, conf["start_window"], conf["end_window"], self.tz, brk=conf["break"])
                self._save_plan(plan)
                log.info("[%s] Planned %s: start %s, end %s", self.label, plan["date"], plan["start_at"][11:19],
                         plan["end_at"][11:19])
            elif plan.get("windows") != windows:
                # Windows edited today: re-roll only what has not happened yet.
                fresh = new_plan(today, conf["start_window"], conf["end_window"], self.tz, brk=conf["break"])
                if plan.get("start_status") == "pending":
                    plan["start_at"] = fresh["start_at"]
                if plan.get("end_status") == "pending" and not plan.get("end_attempts"):
                    plan["end_at"] = fresh["end_at"]
                if plan.get("break_status") in (None, "pending", "off"):
                    # Break switched on/off or edited before it started. A running break keeps its resume.
                    plan.update({k: fresh[k] for k in ("break_at", "resume_at", "break_minutes", "break_status")})
                plan["windows"] = windows
                self._save_plan(plan)
            day = conf["day"]
            active = conf["enabled"] and (day["start"] or day["end"])
            self.remove_jobs()
            if active:
                if day["end"] and not plan.get("update_prepared"):
                    self._prepare_update(plan, today)
                self._schedule(plan, start=day["start"], end=day["end"], brk=conf["break"] is not None)
            self._schedule_resume(plan)  # even when switched off meanwhile: never leave our break paused
            self._publish(plan, conf)
            return plan

    @property
    def label(self) -> str:
        return str(self.account_id)[:8] if self.account_id else "no-account"

    def _prepare_update(self, plan: dict, today: date) -> None:
        """Put a random text from your update list on today's update, unless you already wrote one."""
        from app.services.update_service import UpdateService

        with db_session() as db:
            svc = UpdateService(db, self.worker.cfg, account_id=self.account_id)
            existing = svc.repo.get_by_date(today)
            upd = existing or svc.ensure_from_pool(today)
            if upd is not None and existing is None:
                log.info("[%s] Today's update picked at random from your update list", self.label)
                plan.setdefault("notes", []).append("Today's update was picked at random from your update list.")
        plan["update_prepared"] = upd is not None
        self._save_plan(plan)

    def _schedule(self, plan: dict, *, start: bool = True, end: bool = True, brk: bool = False) -> None:
        now = self.now()
        start_at = datetime.fromisoformat(plan["start_at"])
        end_at = datetime.fromisoformat(plan["end_at"])
        if start and plan["start_status"] == "pending" and self.start_job not in self._busy:
            if start_at > now:
                self.scheduler.add_job(self.run_start, DateTrigger(start_at), id=self.start_job)
            elif now - start_at <= START_GRACE:
                self.scheduler.add_job(self.run_start, DateTrigger(now + timedelta(seconds=5)), id=self.start_job)
            else:
                plan["start_status"] = "missed"
                self._save_plan(plan)
        if brk and plan.get("break_status") == "pending" and plan.get("break_at") and self.break_job not in self._busy:
            break_at = datetime.fromisoformat(plan["break_at"])
            if break_at > now:
                self.scheduler.add_job(self.run_break, DateTrigger(break_at), id=self.break_job)
            elif now - break_at <= BREAK_GRACE:
                self.scheduler.add_job(self.run_break, DateTrigger(now + timedelta(seconds=5)), id=self.break_job)
            else:
                plan["break_status"] = "missed"
                self._save_plan(plan)
        if end and plan["end_status"] == "pending" and self.end_job not in self._busy:
            when = end_at if end_at > now else now + timedelta(seconds=10)
            if plan.get("break_status") in ("pending", "on_break") and plan.get("resume_at"):
                # Never end the session before today's break is over.
                when = max(when, datetime.fromisoformat(plan["resume_at"]) + timedelta(minutes=1))
            cutoff = datetime.combine(date.fromisoformat(plan["date"]), END_CUTOFF, tzinfo=self.tz)
            if when > cutoff:
                plan["end_status"] = "gave_up"
                plan.setdefault("notes", []).append(
                    f"Minimum work time cannot be reached before {END_CUTOFF:%H:%M}; the session was NOT ended automatically.")
                self._save_plan(plan)
            else:
                self.scheduler.add_job(self.run_end, DateTrigger(when), id=self.end_job)

    def _schedule_resume(self, plan: dict) -> None:
        if plan.get("break_status") != "on_break" or self.resume_job in self._busy:
            return
        now = self.now()
        resume_at = datetime.fromisoformat(plan["resume_at"])
        when = resume_at if resume_at > now else now + timedelta(seconds=5)
        self.scheduler.add_job(self.run_resume, DateTrigger(when), id=self.resume_job)

    def _publish(self, plan: dict, conf: dict) -> None:
        with db_session() as db:
            s = self._settings(db)
            state = s.scheduler_state()
            jobs_ = [self.scheduler.get_job(j) for j in (self.start_job, self.end_job, self.break_job, self.resume_job)]
            next_runs = [j.trigger.run_date.isoformat() for j in jobs_ if j]
            s.set_scheduler_state({
                **{k: v for k, v in state.items() if k == "last_run"},
                "heartbeat": utcnow().isoformat(),
                "next_run": min(next_runs) if next_runs else None,
                "enabled": conf["enabled"],
                "workday": conf["day"]["start"] or conf["day"]["end"],
                "day": conf["day"],
            })
            db.commit()

    # ------------------------------------------------------------------ jobs
    def _record(self, what: str, ex) -> None:  # noqa: ANN001
        with db_session() as db:
            s = self._settings(db)
            state = s.scheduler_state()
            state["last_run"] = {"job": what, "at": utcnow().isoformat(),
                                 "execution_id": str(ex.id) if ex else None,
                                 "status": ex.execution_status.value if ex else "not_started"}
            s.set_scheduler_state(state)
            db.commit()

    def run_start(self) -> None:
        self._busy.add(self.start_job)
        try:
            ex = jobs.start_tracker_job(self.worker.svc, account_id=self.account_id)
        except Exception:  # noqa: BLE001
            log.exception("[%s] Scheduled job crashed", self.label)
            ex = None
        self._record("start", ex)
        with self._lock:
            _, plan = self._load()
            if ex is None:
                plan["start_status"] = "pending"  # another job was running: retry in a minute
                plan["start_at"] = (self.now() + timedelta(minutes=1)).isoformat()
            elif ex.execution_status == ExecutionStatus.success:
                plan["start_status"] = "success"
            elif ex.execution_status == ExecutionStatus.skipped:
                plan["start_status"] = "skipped_already_running"
            else:
                plan["start_status"] = "failed"
                plan.setdefault("notes", []).append(f"Start failed: {ex.error_message}")
            plan["start_execution_id"] = str(ex.id) if ex else None
            self._save_plan(plan)
            self._busy.discard(self.start_job)
        self.sync()

    def run_break(self) -> None:
        self._busy.add(self.break_job)
        try:
            ex = jobs.pause_tracker_job(self.worker.svc, account_id=self.account_id)
        except Exception:  # noqa: BLE001
            log.exception("[%s] Scheduled job crashed", self.label)
            ex = None
        self._record("break", ex)
        with self._lock:
            _, plan = self._load()
            now = self.now()
            plan["break_execution_id"] = str(ex.id) if ex else None
            if ex is None:
                plan["break_attempts"] = int(plan.get("break_attempts", 0)) + 1
                if plan["break_attempts"] < BREAK_RETRIES:
                    plan["break_at"] = (now + timedelta(minutes=1)).isoformat()  # another job was running
                else:
                    plan["break_status"] = "failed"
                    plan.setdefault("notes", []).append(f"{now:%H:%M} Break not taken: the account stayed busy.")
            elif ex.execution_status == ExecutionStatus.success:
                plan["break_status"] = "on_break"
                plan["break_started_at"] = now.isoformat()
                # A late pause still gets the full break length.
                earliest = now + timedelta(minutes=int(plan.get("break_minutes") or 0))
                if datetime.fromisoformat(plan["resume_at"]) < earliest:
                    plan["resume_at"] = (earliest + timedelta(seconds=random.SystemRandom().randint(0, 90))).isoformat()
                plan.setdefault("notes", []).append(
                    f"{now:%H:%M} Tracker paused for a {plan.get('break_minutes')} min break; resuming at "
                    f"{datetime.fromisoformat(plan['resume_at']):%H:%M}.")
            elif ex.execution_status == ExecutionStatus.skipped:
                plan["break_status"] = "skipped"
                plan.setdefault("notes", []).append(f"{now:%H:%M} Break skipped: {ex.error_message}")
            else:
                plan["break_status"] = "failed"
                plan.setdefault("notes", []).append(f"{now:%H:%M} Break failed: {ex.error_message}")
            self._save_plan(plan)
            self._busy.discard(self.break_job)
        self.sync()

    def run_resume(self) -> None:
        self._busy.add(self.resume_job)
        try:
            ex = jobs.resume_tracker_job(self.worker.svc, account_id=self.account_id)
        except Exception:  # noqa: BLE001
            log.exception("[%s] Scheduled job crashed", self.label)
            ex = None
        self._record("resume", ex)
        with self._lock:
            _, plan = self._load()
            now = self.now()
            plan["resume_execution_id"] = str(ex.id) if ex else None
            ok = ex is not None and ex.execution_status in (ExecutionStatus.success, ExecutionStatus.skipped)
            if ok:
                plan["break_status"] = "done"
                plan["break_ended_at"] = now.isoformat()
                if ex.execution_status == ExecutionStatus.skipped:
                    plan.setdefault("notes", []).append(f"{now:%H:%M} Resume not needed: {ex.error_message}")
            else:
                plan["resume_attempts"] = int(plan.get("resume_attempts", 0)) + 1
                cutoff = datetime.combine(date.fromisoformat(plan["date"]), END_CUTOFF, tzinfo=self.tz)
                if now + timedelta(minutes=2) > cutoff:
                    plan["break_status"] = "resume_failed"
                    plan.setdefault("notes", []).append(f"{now:%H:%M} Could not resume the tracker; resume it in ShiftTrack.")
                else:
                    plan["resume_at"] = (now + timedelta(minutes=2)).isoformat()  # keep trying: never stay paused
                    if plan["resume_attempts"] <= 3:
                        why = ex.error_message if ex else "another job was running"
                        plan.setdefault("notes", []).append(f"{now:%H:%M} Resume failed ({why}); retrying every 2 min.")
            self._save_plan(plan)
            self._busy.discard(self.resume_job)
        self.sync()

    def run_end(self) -> None:
        self._busy.add(self.end_job)
        try:
            ex = jobs.end_session_job(self.worker.svc, account_id=self.account_id)
        except Exception:  # noqa: BLE001
            log.exception("[%s] Scheduled job crashed", self.label)
            ex = None
        self._record("end", ex)
        with self._lock:
            _, plan = self._load()
            plan["end_attempts"] = int(plan.get("end_attempts", 0)) + 1
            plan["end_execution_id"] = str(ex.id) if ex else None
            retry = (ex.details or {}).get("retry_after_minutes") if ex else None
            if ex is None:
                plan["end_at"] = (self.now() + timedelta(minutes=1)).isoformat()
            elif retry:
                # Not enough time tracked yet: re-plan for when it will be, plus 1-4 random minutes.
                when = self.now() + timedelta(minutes=int(retry), seconds=random.SystemRandom().randint(60, 240))
                plan["end_at"] = when.isoformat()
                plan.setdefault("notes", []).append(f"{self.now():%H:%M} {ex.error_message} Retrying at {when:%H:%M}.")
            elif ex.execution_status == ExecutionStatus.success:
                plan["end_status"] = "done"
            elif ex.execution_status == ExecutionStatus.failed and plan["end_attempts"] < 4 and "NOT stopped" not in (ex.error_message or ""):
                plan["end_at"] = (self.now() + timedelta(minutes=10)).isoformat()  # transient error: retry
                plan.setdefault("notes", []).append(f"{self.now():%H:%M} End failed ({ex.error_message}); retrying in 10 min.")
            else:
                plan["end_status"] = ex.execution_status.value
                if ex.error_message:
                    plan.setdefault("notes", []).append(f"{self.now():%H:%M} {ex.error_message}")
            self._save_plan(plan)
            self._busy.discard(self.end_job)
        self.sync()


class SchedulerWorker:
    """The scheduler process: one AccountPlanner per automated ShiftTrack account."""

    def __init__(self, svc=None) -> None:  # noqa: ANN001
        self.cfg = get_settings()
        self.tz = self.cfg.tz
        self.svc = svc
        self.scheduler = BlockingScheduler(timezone=self.tz, executors={"default": ThreadPoolExecutor(MAX_WORKERS)})
        self._lock = threading.RLock()
        self.planners: dict[uuid.UUID | None, AccountPlanner] = {}

    def now(self) -> datetime:
        return datetime.now(self.tz)

    def accounts_to_run(self) -> tuple[list[uuid.UUID | None], uuid.UUID | None]:
        """API mode: every active account. Browser mode: only the default account (single-account)."""
        with db_session() as db:
            repo = AccountRepository(db)
            default_id = repo.default_id()
            api_mode = SettingsService(db, self.cfg, account_id=default_id).api_mode()
            if api_mode:
                ids = [a.id for a in repo.list(active_only=True)]
            else:
                default = repo.default()
                ids = [default.id] if default is not None and default.is_active else []
            if not repo.list():
                ids = [None]  # no account yet: still keep the (legacy, unscoped) plan up to date
            return ids, default_id

    def planner(self, account_id: uuid.UUID | None = None) -> AccountPlanner:
        """The planner of an account (default account when None)."""
        if account_id is None:
            _, account_id = self.accounts_to_run()
        with self._lock:
            if account_id not in self.planners:
                self.planners[account_id] = AccountPlanner(self, account_id)
            return self.planners[account_id]

    def sync_all(self) -> dict[uuid.UUID | None, dict]:
        ids, _ = self.accounts_to_run()
        with self._lock:
            for gone in set(self.planners) - set(ids):
                self.planners.pop(gone).remove_jobs()
                log.info("Stopped planning account %s", str(gone)[:8])
        plans: dict[uuid.UUID | None, dict] = {}
        for account_id in ids:
            try:
                plans[account_id] = self.planner(account_id).sync()
            except Exception:  # noqa: BLE001 - one broken account must not stop the others
                log.exception("Sync failed for account %s", str(account_id)[:8])
        return plans

    # Single-account helpers (default account), used by the tests and kept for compatibility.
    def sync(self, account_id: uuid.UUID | None = None) -> dict:
        self.sync_all()
        return self.planner(account_id).sync()

    def run_start(self, account_id: uuid.UUID | None = None) -> None:
        self.planner(account_id).run_start()

    def run_end(self, account_id: uuid.UUID | None = None) -> None:
        self.planner(account_id).run_end()

    def run_break(self, account_id: uuid.UUID | None = None) -> None:
        self.planner(account_id).run_break()

    def run_resume(self, account_id: uuid.UUID | None = None) -> None:
        self.planner(account_id).run_resume()

    # ------------------------------------------------------------------ main
    def run(self) -> None:
        self.sync_all()
        self.scheduler.add_job(self.sync_all, "interval", seconds=60, id="sync", max_instances=1, coalesce=True)
        signal.signal(signal.SIGTERM, lambda *_: self.scheduler.shutdown(wait=False))
        log.info("Scheduler started (tz=%s, %d account(s))", self.cfg.app_timezone, len(self.planners))
        self.scheduler.start()


def main() -> None:
    cfg = get_settings()
    configure_logging(cfg.log_level, cfg.secret_values())
    SchedulerWorker().run()


if __name__ == "__main__":
    main()
