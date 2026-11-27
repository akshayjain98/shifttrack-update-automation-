from __future__ import annotations

from datetime import date, datetime

from app.core.config import get_settings
from app.scheduler.scheduler import SchedulerWorker
from app.services.settings_service import SettingsService

TZ = get_settings().tz


def test_default_rule_second_and_fourth_saturdays(db):
    s = SettingsService(db)
    # November 2026 Saturdays: 7, 14, 21, 28
    assert [d for d in (7, 14, 21, 28) if s.default_working(date(2026, 11, d))] == [14, 28]
    # August 2026 has five Saturdays (1, 8, 15, 22, 29): the 5th is off
    assert [d for d in (1, 8, 15, 22, 29) if s.default_working(date(2026, 8, d))] == [8, 22]
    assert s.default_working(date(2026, 11, 27))       # Friday
    assert not s.default_working(date(2026, 11, 29))   # Sunday


def test_overrides_win_and_reset(db):
    s = SettingsService(db)
    sun = date(2026, 11, 29)
    s.set_day_override(sun, True, None)
    assert s.day_plan(sun) == {"start": True, "end": False, "source": "override"}
    s.set_day_override(sun, None, True)
    assert s.day_plan(sun) == {"start": True, "end": True, "source": "override"}
    s.set_day_override(sun, None, None)
    assert s.day_plan(sun)["source"] == "default" and not s.is_workday(sun)


def test_calendar_api_month_override_and_advance_update(auth_client):
    r = auth_client.get("/api/v1/calendar?month=2026-11")
    assert r.status_code == 200
    days = {d["date"]: d for d in r.json()["days"]}
    assert len(days) == 30 and r.json()["saturday_weeks"] == [2, 4]
    assert days["2026-11-14"]["start"] and days["2026-11-14"]["nth_saturday"] == 2
    assert not days["2026-11-21"]["start"]

    # Work on the 3rd Saturday: start only
    r = auth_client.put("/api/v1/calendar/2026-11-21", json={"start": True})
    assert r.json() == {"date": "2026-11-21", "start": True, "end": False, "source": "override"}
    # Leave on a weekday
    auth_client.put("/api/v1/calendar/2026-11-30", json={"start": False, "end": False})
    days = {d["date"]: d for d in auth_client.get("/api/v1/calendar?month=2026-11").json()["days"]}
    assert days["2026-11-21"]["start"] and not days["2026-11-21"]["end"]
    assert not days["2026-11-30"]["start"] and days["2026-11-30"]["source"] == "override"
    auth_client.put("/api/v1/calendar/2026-11-30", json={"reset": True})
    assert auth_client.get("/api/v1/calendar?month=2026-11").json()["days"][29]["source"] == "default"

    # Update written in advance appears on its day
    text = "Will attend sprint planning and continue the payment-service refactor."
    auth_client.post("/api/v1/updates", json={"update_date": "2026-12-02", "final_content": text})
    dec = {d["date"]: d for d in auth_client.get("/api/v1/calendar?month=2026-12").json()["days"]}
    assert dec["2026-12-02"]["update"]["final_content"] == text and dec["2026-12-02"]["update"]["length"] == len(text)

    # Saturday rule is configurable
    auth_client.put("/api/v1/settings", json={"tracker_saturday_weeks": [1, 3]})
    days = {d["date"]: d for d in auth_client.get("/api/v1/calendar?month=2026-11").json()["days"]}
    assert days["2026-11-07"]["start"] and not days["2026-11-14"]["start"]
    assert auth_client.put("/api/v1/calendar/2026-13-01", json={"start": True}).status_code == 422


def _worker_at(moment: datetime) -> SchedulerWorker:
    w = SchedulerWorker()
    w.now = lambda: moment  # type: ignore[method-assign]
    return w


def test_scheduler_follows_calendar(db):
    s = SettingsService(db)
    s.update({"automation_enabled": True})
    s.set_day_override(date(2026, 11, 27), False, True)   # Friday: end only (started manually)
    db.commit()
    w = _worker_at(datetime(2026, 11, 27, 8, 0, tzinfo=TZ))
    w.sync()
    assert w.scheduler.get_job(w.planner().start_job) is None and w.scheduler.get_job(w.planner().end_job) is not None

    w = _worker_at(datetime(2026, 11, 28, 8, 0, tzinfo=TZ))  # 4th Saturday -> working by default
    w.sync()
    assert w.scheduler.get_job(w.planner().start_job) is not None and w.scheduler.get_job(w.planner().end_job) is not None

    w = _worker_at(datetime(2026, 11, 21, 8, 0, tzinfo=TZ))  # 3rd Saturday -> off
    w.sync()
    assert w.scheduler.get_job(w.planner().start_job) is None and w.scheduler.get_job(w.planner().end_job) is None
