"""Scheduler worker process: `python -m app.scheduler.scheduler`.

Every day (on configured work days, unless the date is skipped) it plans:

Which days run comes from the calendar: Mon-Fri + the 2nd/4th Saturday by default, with per-day
overrides (start only, end only, both, none) set on the dashboard's Calendar page.

* **start** - a random moment inside the start window (default 09:50-10:00 IST): Start Tracker
  (skipped if the tracker is already running).
* **end**   - a random moment inside the end window (default 18:00-18:30 IST): write the daily
  update and End Session - but only once ShiftTrack shows at least the minimum work time
  (default 8h30m). If not yet reached, the end is re-planned for the moment it will be, plus a
  small random delay. Retries stop at 23:30.

The plan is stored in the database (so restarts don't re-roll it) and shown on the dashboard.
A sync every minute picks up settings changes made in the dashboard.
"""
from __future__ import annotations

import logging
import random
import signal
import threading
from datetime import date, datetime, time, timedelta

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.date import DateTrigger

from app.core.config import get_settings
from app.core.database import db_session
from app.core.logging import configure_logging
from app.models import ExecutionStatus
from app.scheduler import jobs
from app.services.settings_service import SettingsService
from app.utils.helpers import utcnow
from app.utils.validators import window_minutes

log = logging.getLogger("scheduler")
START_JOB, END_JOB = "tracker-start", "tracker-end"
START_GRACE = timedelta(minutes=45)   # a missed start (e.g. restart) is still run within this delay
END_CUTOFF = time(23, 30)             # stop retrying the end after this local time


def random_in_window(day: date, window: str, tz, rng: random.Random) -> datetime:  # noqa: ANN001
    a, b = window_minutes(window)
    seconds = rng.randint(a * 60, b * 60)
    return datetime.combine(day, time(0), tzinfo=tz) + timedelta(seconds=seconds)


def new_plan(day: date, start_window: str, end_window: str, tz, rng: random.Random | None = None) -> dict:  # noqa: ANN001
    rng = rng or random.SystemRandom()
    return {
        "date": day.isoformat(),
        "start_at": random_in_window(day, start_window, tz, rng).isoformat(),
        "end_at": random_in_window(day, end_window, tz, rng).isoformat(),
        "start_status": "pending",
        "end_status": "pending",
        "end_attempts": 0,
        "windows": {"start": start_window, "end": end_window},
        "notes": [],
    }


class SchedulerWorker:
    def __init__(self, svc=None) -> None:  # noqa: ANN001
        self.cfg = get_settings()
        self.tz = self.cfg.tz
        self.svc = svc
        self.scheduler = BlockingScheduler(timezone=self.tz)
        self._lock = threading.RLock()
        self._busy: set[str] = set()  # jobs currently executing (never re-scheduled while running)

    # ------------------------------------------------------------------ plan
    def now(self) -> datetime:
        return datetime.now(self.tz)

    def _load(self) -> tuple[dict, dict]:
        with db_session() as db:
            s = SettingsService(db, self.cfg)
            conf = {
                "enabled": s.automation_enabled(),
                "start_window": s.start_window(),
                "end_window": s.end_window(),
                "day": s.day_plan(self.now().date()),
            }
            return conf, s.tracker_plan()

    def _save_plan(self, plan: dict) -> None:
        with db_session() as db:
            SettingsService(db, self.cfg).set_tracker_plan(plan)
            db.commit()

    def sync(self) -> dict:
        """Ensure today's plan exists and the one-off jobs match it. Returns the plan."""
        with self._lock:
            conf, plan = self._load()
            today = self.now().date()
            windows = {"start": conf["start_window"], "end": conf["end_window"]}
            if plan.get("date") != today.isoformat():
                plan = new_plan(today, conf["start_window"], conf["end_window"], self.tz)
                self._save_plan(plan)
                log.info("Planned %s: start %s, end %s", plan["date"], plan["start_at"][11:19], plan["end_at"][11:19])
            elif plan.get("windows") != windows:
                # Windows edited today: re-roll only what has not happened yet.
                fresh = new_plan(today, conf["start_window"], conf["end_window"], self.tz)
                if plan.get("start_status") == "pending":
                    plan["start_at"] = fresh["start_at"]
                if plan.get("end_status") == "pending" and not plan.get("end_attempts"):
                    plan["end_at"] = fresh["end_at"]
                plan["windows"] = windows
                self._save_plan(plan)
            day = conf["day"]
            active = conf["enabled"] and (day["start"] or day["end"])
            for job_id in (START_JOB, END_JOB):
                if job_id not in self._busy and self.scheduler.get_job(job_id):
                    self.scheduler.remove_job(job_id)
            if active:
                if day["end"] and not plan.get("update_prepared"):
                    self._prepare_update(plan, today)
                self._schedule(plan, start=day["start"], end=day["end"])
            self._publish(plan, conf)
            return plan

    def _prepare_update(self, plan: dict, today: date) -> None:
        """Put a random text from your update list on today's update, unless you already wrote one."""
        from app.services.update_service import UpdateService

        with db_session() as db:
            existing = UpdateService(db, self.cfg).repo.get_by_date(today)
            upd = existing or UpdateService(db, self.cfg).ensure_from_pool(today)
            if upd is not None and existing is None:
                log.info("Today's update picked at random from your update list")
                plan.setdefault("notes", []).append("Today's update was picked at random from your update list.")
        plan["update_prepared"] = upd is not None
        self._save_plan(plan)

    def _schedule(self, plan: dict, *, start: bool = True, end: bool = True) -> None:
        now = self.now()
        start_at = datetime.fromisoformat(plan["start_at"])
        end_at = datetime.fromisoformat(plan["end_at"])
        if start and plan["start_status"] == "pending" and START_JOB not in self._busy:
            if start_at > now:
                self.scheduler.add_job(self.run_start, DateTrigger(start_at), id=START_JOB)
            elif now - start_at <= START_GRACE:
                self.scheduler.add_job(self.run_start, DateTrigger(now + timedelta(seconds=5)), id=START_JOB)
            else:
                plan["start_status"] = "missed"
                self._save_plan(plan)
        if end and plan["end_status"] == "pending" and END_JOB not in self._busy:
            when = end_at if end_at > now else now + timedelta(seconds=10)
            cutoff = datetime.combine(date.fromisoformat(plan["date"]), END_CUTOFF, tzinfo=self.tz)
            if when > cutoff:
                plan["end_status"] = "gave_up"
                plan.setdefault("notes", []).append(
                    f"Minimum work time cannot be reached before {END_CUTOFF:%H:%M}; the session was NOT ended automatically.")
                self._save_plan(plan)
            else:
                self.scheduler.add_job(self.run_end, DateTrigger(when), id=END_JOB)

    def _publish(self, plan: dict, conf: dict) -> None:
        with db_session() as db:
            s = SettingsService(db, self.cfg)
            state = s.scheduler_state()
            next_runs = [j.trigger.run_date.isoformat() for j in (self.scheduler.get_job(START_JOB), self.scheduler.get_job(END_JOB)) if j]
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
            s = SettingsService(db, self.cfg)
            state = s.scheduler_state()
            state["last_run"] = {"job": what, "at": utcnow().isoformat(),
                                 "execution_id": str(ex.id) if ex else None,
                                 "status": ex.execution_status.value if ex else "not_started"}
            s.set_scheduler_state(state)
            db.commit()

    def run_start(self) -> None:
        self._busy.add(START_JOB)
        try:
            ex = jobs.start_tracker_job(self.svc)
        except Exception:  # noqa: BLE001
            log.exception("Scheduled job crashed")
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
            self._busy.discard(START_JOB)
        self.sync()

    def run_end(self) -> None:
        self._busy.add(END_JOB)
        try:
            ex = jobs.end_session_job(self.svc)
        except Exception:  # noqa: BLE001
            log.exception("Scheduled job crashed")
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
            self._busy.discard(END_JOB)
        self.sync()

    # ------------------------------------------------------------------ main
    def run(self) -> None:
        self.sync()
        self.scheduler.add_job(self.sync, "interval", seconds=60, id="sync", max_instances=1, coalesce=True)
        signal.signal(signal.SIGTERM, lambda *_: self.scheduler.shutdown(wait=False))
        log.info("Scheduler started (tz=%s)", self.cfg.app_timezone)
        self.scheduler.start()


def main() -> None:
    cfg = get_settings()
    configure_logging(cfg.log_level, cfg.secret_values())
    SchedulerWorker().run()


if __name__ == "__main__":
    main()
