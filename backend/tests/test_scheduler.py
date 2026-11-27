from __future__ import annotations

import random
from datetime import date, datetime, timedelta

import pytest

from app.core.config import get_settings
from app.models import AutomationExecution, ExecutionStatus, UpdateStatus
from app.scheduler.scheduler import SchedulerWorker, new_plan
from app.services.automation_service import AutomationService
from app.services.settings_service import SettingsService
from app.services.update_service import UpdateService
from app.utils.helpers import local_today

TZ = get_settings().tz


def test_random_plan_stays_inside_windows():
    rng = random.Random(1)
    seen_start, seen_end = set(), set()
    for _ in range(300):
        p = new_plan(date(2026, 11, 27), "09:50-10:00", "18:00-18:30", TZ, rng)
        s, e = datetime.fromisoformat(p["start_at"]), datetime.fromisoformat(p["end_at"])
        assert (9, 50) <= (s.hour, s.minute) and (s.hour, s.minute, s.second) <= (10, 0, 0)
        assert (18, 0) <= (e.hour, e.minute) and (e.hour, e.minute, e.second) <= (18, 30, 0)
        assert s.utcoffset() == timedelta(hours=5, minutes=30)
        seen_start.add(s.minute), seen_end.add(e.minute)
    assert len(seen_start) > 5 and len(seen_end) > 15  # actually random


def _worker_at(moment: datetime) -> SchedulerWorker:
    w = SchedulerWorker()
    w.now = lambda: moment  # type: ignore[method-assign]
    return w


def test_disabled_by_default_schedules_nothing(db):
    w = _worker_at(datetime(2026, 11, 27, 8, 0, tzinfo=TZ))  # Friday
    plan = w.sync()
    assert plan["date"] == "2026-11-27"
    assert w.scheduler.get_job(w.planner().start_job) is None and w.scheduler.get_job(w.planner().end_job) is None


def test_enabled_workday_schedules_start_and_end(db):
    SettingsService(db).update({"automation_enabled": True})
    db.commit()
    w = _worker_at(datetime(2026, 11, 27, 8, 0, tzinfo=TZ))
    plan = w.sync()
    assert w.scheduler.get_job(w.planner().start_job).trigger.run_date == datetime.fromisoformat(plan["start_at"])
    assert w.scheduler.get_job(w.planner().end_job).trigger.run_date == datetime.fromisoformat(plan["end_at"])
    # The plan is stable across syncs / restarts
    assert _worker_at(datetime(2026, 11, 27, 8, 5, tzinfo=TZ)).sync()["start_at"] == plan["start_at"]
    db.expire_all()
    assert SettingsService(db).scheduler_state()["heartbeat"]


def test_weekend_and_skipped_dates_do_nothing(db):
    SettingsService(db).update({"automation_enabled": True, "tracker_skip_dates": ["2026-11-27"]})
    db.commit()
    w = _worker_at(datetime(2026, 11, 21, 8, 0, tzinfo=TZ))  # 3rd Saturday, not a work day
    w.sync()
    assert w.scheduler.get_job(w.planner().start_job) is None
    w = _worker_at(datetime(2026, 11, 27, 8, 0, tzinfo=TZ))  # skipped (leave)
    w.sync()
    assert w.scheduler.get_job(w.planner().start_job) is None


def test_missed_start_is_not_run_late(db):
    SettingsService(db).update({"automation_enabled": True})
    db.commit()
    w = _worker_at(datetime(2026, 11, 27, 14, 0, tzinfo=TZ))
    plan = w.sync()
    assert plan["start_status"] == "missed" and w.scheduler.get_job(w.planner().start_job) is None
    assert w.scheduler.get_job(w.planner().end_job) is not None


@pytest.mark.browser
def test_full_day_start_then_end_after_minimum(db, mock_state, verified_mapping):
    """Start -> end attempted too early (re-planned) -> end after 8h30m tracked."""
    SettingsService(db).update({"automation_enabled": True, "tracker_work_days": [1, 2, 3, 4, 5, 6, 7],
                                "default_form_values": {"project": "Manoj"}})
    db.commit()
    cfg = get_settings().model_copy(update={"auto_submit": True})
    w = SchedulerWorker(svc=AutomationService(cfg))
    w.sync()

    w.run_start()
    db.expire_all()
    plan = SettingsService(db).tracker_plan()
    assert plan["start_status"] == "success" and len(mock_state.starts) == 1

    UpdateService(db).create(update_date=local_today(), yesterday_work="- fixed login bug in auth-svc and wrote tests",
                             today_plan="- deploy auth-svc to UAT and monitor", blockers="", final_content=None, form_values={})
    w.run_end()  # only ~0 minutes tracked
    db.expire_all()
    plan = SettingsService(db).tracker_plan()
    assert plan["end_attempts"] == 1 and plan["end_status"] in ("pending", "gave_up")  # gave_up if 8h30 passes 23:30
    assert datetime.fromisoformat(plan["end_at"]) > datetime.now(TZ) + timedelta(hours=8)
    assert mock_state.submissions == []
    upd = UpdateService(db).repo.get_by_date(local_today())
    assert upd.status == UpdateStatus.approved and upd.final_content.startswith("Yesterday:")

    mock_state.reset_tracker(running_minutes=512)
    w.run_end()
    db.expire_all()
    plan = SettingsService(db).tracker_plan()
    assert plan["end_status"] == "done", plan
    assert len(mock_state.submissions) == 1 and mock_state.tracker["status"] == "COMPLETED"
    assert db.get(AutomationExecution, plan["end_execution_id"]).execution_status == ExecutionStatus.success


@pytest.mark.browser
def test_end_without_update_or_fallback_leaves_tracker_running(db, mock_state, verified_mapping):
    SettingsService(db).update({"automation_enabled": True})
    db.commit()
    mock_state.reset_tracker(running_minutes=520)
    cfg = get_settings().model_copy(update={"auto_submit": True})
    w = SchedulerWorker(svc=AutomationService(cfg))
    w.sync()
    w.run_end()
    db.expire_all()
    plan = SettingsService(db).tracker_plan()
    assert plan["end_status"] == "failed" and "NOT stopped" in plan["notes"][-1]
    assert mock_state.tracker["isRunning"] is True

    # With a fallback text it ends the session
    SettingsService(db).update({"fallback_update_text": "Attended the stand-up and scrum calls and worked on assigned tasks."})
    db.commit()
    w.run_end()
    assert len(mock_state.submissions) == 1
