from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

from app.core.config import get_settings
from app.models import DailyUpdate
from app.scheduler.scheduler import SchedulerWorker
from app.services.automation_service import AutomationService
from app.services.settings_service import SettingsService
from app.services.update_service import UpdateService
from app.utils.helpers import local_today

POOL = [f"Attended the daily stand-up meeting number {i} and worked with the developer on the assigned tasks." for i in range(1, 13)]


def _pool(db, items=POOL):
    SettingsService(db).update({"update_pool": items})
    db.commit()


def test_pool_validation(auth_client):
    r = auth_client.put("/api/v1/settings", json={"update_pool": ["too short", POOL[0]]})
    assert r.status_code == 422 and "#1" in r.text
    r = auth_client.put("/api/v1/settings", json={"update_pool": [POOL[0], "  " + POOL[0] + " ", "", POOL[1]]})
    assert r.json()["update_pool"] == [POOL[0], POOL[1]]  # trimmed, de-duplicated, blanks dropped


def test_pick_avoids_recent_texts(db):
    _pool(db)
    svc = UpdateService(db)
    base = date(2026, 12, 1)
    used = []
    for i in range(30):
        d = base + timedelta(days=i)
        upd = svc.ensure_from_pool(d)
        used.append(upd.final_content)
        window = used[-11:]  # today + the 10 previous days
        assert len(set(window)) == len(window), f"repeat within 10 days on {d}"
    assert len(set(used)) == len(POOL)  # everything gets used


def test_own_update_is_never_overwritten(db):
    _pool(db)
    svc = UpdateService(db)
    mine = "My own update text for today which is definitely longer than fifty characters."
    svc.create(update_date=local_today(), yesterday_work="", today_plan="", blockers="", final_content=mine, form_values={})
    assert svc.ensure_from_pool(local_today()).final_content == mine


def test_random_endpoint_and_calendar_flag(auth_client, db):
    _pool(db)
    r = auth_client.post("/api/v1/updates/random", json={"update_date": "2026-12-03"})
    assert r.status_code == 200 and r.json()["final_content"] in POOL and r.json()["form_values"]["source"] == "pool"
    day = [d for d in auth_client.get("/api/v1/calendar?month=2026-12").json()["days"] if d["date"] == "2026-12-03"][0]
    assert day["update"]["auto"] is True
    _pool(db, [])
    assert auth_client.post("/api/v1/updates/random", json={"update_date": "2026-12-04"}).status_code == 409


def test_scheduler_prefills_todays_update_in_the_morning(db):
    _pool(db)
    s = SettingsService(db)
    s.update({"automation_enabled": True, "tracker_work_days": [1, 2, 3, 4, 5, 6, 7]})
    db.commit()
    SchedulerWorker().sync()
    upd = UpdateService(db).repo.get_by_date(local_today())
    assert upd is not None and upd.final_content in POOL
    db.expire_all()
    assert SettingsService(db).tracker_plan()["update_prepared"] is True


@pytest.mark.browser
def test_end_session_uses_pool_when_nothing_written(db, mock_state, verified_mapping):
    _pool(db)
    mock_state.reset_tracker(running_minutes=520)
    cfg = get_settings().model_copy(update={"auto_submit": True})
    w = SchedulerWorker(svc=AutomationService(cfg))
    w.run_end()
    assert len(mock_state.submissions) == 1 and mock_state.submissions[0]["update"] in POOL
    upd = db.query(DailyUpdate).filter(DailyUpdate.update_date == local_today()).one()
    assert upd.status.value == "submitted"


def test_pool_keeps_bullet_point_updates(auth_client):
    bullets = "- Follow-up calls with the team\n-   Discussion with QA to resolve pending issues\n\n- Pair programming with the developer"
    r = auth_client.put("/api/v1/settings", json={"update_pool": [bullets, POOL[0]]})
    assert r.status_code == 200
    assert r.json()["update_pool"] == [
        "- Follow-up calls with the team\n- Discussion with QA to resolve pending issues\n- Pair programming with the developer",
        POOL[0],
    ]
