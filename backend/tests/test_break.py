"""Daily break: pause/resume the ShiftTrack tracker (API mode) and the 8h / 8h30m rule.

Runs against the local mock ShiftTrack, never the real site.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
import random

import pytest

from app.core.config import get_settings
from app.models import ExecutionStatus, ExecutionType
from app.scheduler.scheduler import SchedulerWorker, new_plan
from app.services.automation_service import AutomationService
from app.services.settings_service import SettingsService
from app.utils.helpers import local_today
from tests.test_automation_api import make_update, run

TZ = get_settings().tz
BREAK_ON = {"shifttrack_mode": "api", "tracker_break_enabled": True}


@pytest.fixture
def api_cfg():  # noqa: ANN201
    return get_settings().model_copy(update={"shifttrack_mode": "api"})


@pytest.fixture
def svc(api_cfg):  # noqa: ANN001, ANN201
    return AutomationService(api_cfg)


def _worker_at(moment: datetime, svc=None) -> SchedulerWorker:  # noqa: ANN001
    w = SchedulerWorker(svc=svc)
    w.now = lambda: moment  # type: ignore[method-assign]
    return w


# ---------------------------------------------------------------------------- pause / resume jobs
def test_pause_and_resume_use_the_web_app_toggle(db, svc, mock_state):
    SettingsService(db).update({"shifttrack_mode": "api"})
    db.commit()
    mock_state.reset_tracker(running_minutes=200)

    ex = run(db, svc, ExecutionType.tracker_pause)
    assert ex.execution_status == ExecutionStatus.success, ex.error_message
    assert mock_state.tracker["isPaused"] is True and mock_state.tracker["status"] == "BREAK"
    assert mock_state.pause_queries == [{"trackerId": "tr-1", "workUpdateId": "wu-1"}]
    assert ex.details["tracker"]["is_paused"] is True

    again = run(db, svc, ExecutionType.tracker_pause)  # already paused: nothing sent
    assert again.execution_status == ExecutionStatus.skipped and len(mock_state.pause_queries) == 1

    ex = run(db, svc, ExecutionType.tracker_resume)
    assert ex.execution_status == ExecutionStatus.success, ex.error_message
    assert mock_state.tracker["isPaused"] is False and mock_state.tracker["status"] == "WORKING"
    assert len(mock_state.pause_queries) == 2
    # Time before the break is kept (totalTime), the break itself is not tracked.
    assert 199 <= ex.details["tracker"]["tracked_minutes"] <= 201


def test_pause_without_running_tracker_is_skipped(db, svc, mock_state):
    SettingsService(db).update({"shifttrack_mode": "api"})
    db.commit()
    ex = run(db, svc, ExecutionType.tracker_pause)
    assert ex.execution_status == ExecutionStatus.skipped and mock_state.pause_queries == []


# ---------------------------------------------------------------------------- 8h vs 8h30m
def test_required_minutes_with_and_without_break(db):
    s = SettingsService(db)
    s.update({"shifttrack_mode": "api"})
    today = local_today()
    assert s.required_work_minutes(today) == 510                      # no break: 8h30m
    s.update({"tracker_break_enabled": True, "tracker_break_minutes": 25})
    assert s.required_work_minutes(today) == 510                      # break not taken yet
    for status in ("on_break", "done"):
        s.set_tracker_plan({"date": today.isoformat(), "break_status": status})
        assert s.required_work_minutes(today) == 480                  # break taken (25 or 30 min): 8h
    s.set_tracker_plan({"date": today.isoformat(), "break_status": "skipped"})
    assert s.required_work_minutes(today) == 510
    s.set_tracker_plan({"date": today.isoformat(), "break_status": "done"})
    s.update({"shifttrack_mode": "browser"})                          # browser mode can't pause
    assert s.required_work_minutes(today) == 510


def test_end_session_after_8h_when_break_taken(db, svc, mock_state):
    s = SettingsService(db)
    s.update(BREAK_ON)
    db.commit()
    assert run(db, svc, ExecutionType.login).execution_status == ExecutionStatus.success
    mock_state.reset_tracker(running_minutes=485)
    upd = make_update(db, approve=True)

    ex = run(db, svc, ExecutionType.submit, upd.id)  # no break taken today: 8h30m needed
    assert ex.execution_status == ExecutionStatus.skipped and "8h 30m" in ex.error_message
    assert mock_state.submissions == []

    s.set_tracker_plan({"date": local_today().isoformat(), "break_status": "done"})
    db.commit()
    ex = run(db, svc, ExecutionType.submit, upd.id)
    assert ex.execution_status == ExecutionStatus.success, ex.error_message
    assert len(mock_state.submissions) == 1


# ---------------------------------------------------------------------------- settings validation
@pytest.mark.parametrize("changes, msg", [
    ({"tracker_break_minutes": 20}, "between 25 and 60"),
    ({"tracker_break_minutes": 61}, "between 25 and 60"),
    ({"tracker_break_window": "09:55-10:10"}, "after the tracker start window"),
    ({"tracker_break_window": "17:40-17:45"}, "before the end window"),
])
def test_break_settings_are_validated(db, changes, msg):
    with pytest.raises(ValueError, match=msg):
        SettingsService(db).update({"tracker_break_enabled": True, **changes})


def test_break_off_skips_the_window_checks(db):
    SettingsService(db).update({"tracker_break_enabled": False, "tracker_break_window": "17:40-17:45"})


# ---------------------------------------------------------------------------- scheduler
def test_break_plan_stays_inside_window():
    rng = random.Random(3)
    for _ in range(200):
        p = new_plan(date(2026, 11, 27), "09:50-10:00", "18:00-18:30", TZ, rng, brk={"window": "13:30-13:45", "minutes": 25})
        b, r = datetime.fromisoformat(p["break_at"]), datetime.fromisoformat(p["resume_at"])
        assert (13, 30) <= (b.hour, b.minute) and (b.hour, b.minute, b.second) <= (13, 45, 0)
        assert timedelta(minutes=25) <= r - b <= timedelta(minutes=26, seconds=30)
        assert p["break_status"] == "pending"
    p = new_plan(date(2026, 11, 27), "09:50-10:00", "18:00-18:30", TZ, rng)
    assert p["break_status"] == "off" and p["break_at"] is None


def test_scheduler_plans_break_only_when_enabled(db):
    SettingsService(db).update({"automation_enabled": True, "shifttrack_mode": "api"})
    db.commit()
    w = _worker_at(datetime(2026, 11, 27, 8, 0, tzinfo=TZ))  # Friday
    plan = w.sync()
    assert plan["break_status"] == "off" and w.scheduler.get_job(w.planner().break_job) is None

    SettingsService(db).update({"tracker_break_enabled": True})
    db.commit()
    plan = w.sync()  # switched on the same day: the break is added to today's plan
    job = w.scheduler.get_job(w.planner().break_job)
    assert plan["break_status"] == "pending" and job.trigger.run_date == datetime.fromisoformat(plan["break_at"])


def test_scheduled_break_pauses_resumes_and_end_needs_8h(db, mock_state, svc):
    SettingsService(db).update({**BREAK_ON, "automation_enabled": True, "tracker_work_days": [1, 2, 3, 4, 5, 6, 7]})
    db.commit()
    mock_state.reset_tracker(running_minutes=200)
    w = SchedulerWorker(svc=svc)
    w.sync()

    w.run_break()
    db.expire_all()
    plan = SettingsService(db).tracker_plan()
    assert plan["break_status"] == "on_break", plan
    assert mock_state.tracker["isPaused"] is True
    resume_job = w.scheduler.get_job(w.planner().resume_job)
    assert resume_job is not None
    assert resume_job.trigger.run_date >= datetime.now(TZ) + timedelta(minutes=29)
    # The end is never planned before the break is over.
    assert w.scheduler.get_job(w.planner().end_job).trigger.run_date > resume_job.trigger.run_date
    assert SettingsService(db).required_work_minutes() == 480

    w.run_resume()
    db.expire_all()
    plan = SettingsService(db).tracker_plan()
    assert plan["break_status"] == "done" and mock_state.tracker["isPaused"] is False
    assert w.scheduler.get_job(w.planner().resume_job) is None


def test_resume_is_retried_even_when_automation_is_switched_off(db, mock_state, svc):
    SettingsService(db).update({**BREAK_ON, "automation_enabled": True, "tracker_work_days": [1, 2, 3, 4, 5, 6, 7]})
    db.commit()
    mock_state.reset_tracker(running_minutes=200)
    w = SchedulerWorker(svc=svc)
    w.sync()
    w.run_break()
    SettingsService(db).update({"automation_enabled": False, "tracker_break_enabled": False})
    db.commit()
    w.sync()
    assert w.scheduler.get_job(w.planner().resume_job) is not None  # still resumes our break

    mock_state.mode = "pause_fail"  # ShiftTrack answers 500 to the resume
    w.run_resume()
    db.expire_all()
    plan = SettingsService(db).tracker_plan()
    assert plan["break_status"] == "on_break" and plan["resume_attempts"] == 1
    assert w.scheduler.get_job(w.planner().resume_job) is not None
