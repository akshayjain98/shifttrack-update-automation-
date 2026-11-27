"""Multiple ShiftTrack accounts: CRUD, isolation of settings/updates/history, locking, scheduler."""
from __future__ import annotations

import threading
from datetime import datetime

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.core.database import BrowserBusyError, account_lock, account_lock_held
from app.models import AutomationExecution, DailyUpdate, ExecutionStatus, ExecutionType, ShiftTrackAccount
from app.repositories.account_repository import AccountRepository
from app.scheduler.scheduler import SchedulerWorker
from app.services.automation_service import AutomationService
from app.services.automation_service_errors import ConflictError
from app.services.settings_service import SettingsService
from app.services.update_service import UpdateService
from app.utils.helpers import local_today

TZ = get_settings().tz
CONTENT = "Completed the stand-up and scrum calls, along with the scheduled AI interview successfully."
SECOND_USER, SECOND_PW = "second@example.com", "second-password"


@pytest.fixture
def api_cfg():  # noqa: ANN201
    return get_settings().model_copy(update={"shifttrack_mode": "api"})


@pytest.fixture
def second(db, mock_state):  # noqa: ANN001, ANN201
    mock_state.extra_users[SECOND_USER] = SECOND_PW
    acc = AccountRepository(db).create(label="Second", username=SECOND_USER, password=SECOND_PW)
    db.commit()
    return acc


def _run(db, svc, ex_type, account_id) -> AutomationExecution:  # noqa: ANN001
    ex = svc.begin(db, ex_type, account_id=account_id)
    svc.run_job(ex.id)
    db.expire_all()
    return db.get(AutomationExecution, ex.id)


# ---------------------------------------------------------------------------- accounts
def test_default_account_seeded_from_env_with_encrypted_password(db, mock_state):
    acc = AccountRepository(db).default()
    assert acc is not None and acc.username == mock_state.user and acc.is_default
    assert mock_state.password.encode() not in acc.password_enc
    assert AccountRepository(db).credentials(acc.id).password == mock_state.password


def test_accounts_crud_never_returns_password(auth_client, db):
    r = auth_client.post("/api/v1/accounts", json={"label": "Alice", "username": "alice@example.com",
                                                    "password": "alice-secret-pw"})
    assert r.status_code == 201, r.text
    created = r.json()
    assert "alice-secret-pw" not in r.text and created["is_default"] is False and created["username_hint"] == "al***@example.com"
    assert auth_client.post("/api/v1/accounts", json={"label": "Dup", "username": "alice@example.com",
                                                       "password": "x"}).status_code == 409
    listing = auth_client.get("/api/v1/accounts")
    assert len(listing.json()) == 2 and "alice-secret-pw" not in listing.text

    r = auth_client.put(f"/api/v1/accounts/{created['id']}", json={"label": "Alice B", "password": "new-pw-123"})
    assert r.status_code == 200 and r.json()["label"] == "Alice B"
    db.expire_all()
    assert AccountRepository(db).credentials(created["id"]).password == "new-pw-123"

    # the default account can't be disabled or deleted while other accounts exist
    default_id = AccountRepository(db).default_id()
    assert auth_client.put(f"/api/v1/accounts/{default_id}", json={"is_active": False}).status_code == 409
    assert auth_client.delete(f"/api/v1/accounts/{default_id}").status_code == 409
    assert auth_client.post(f"/api/v1/accounts/{created['id']}/default").json()["is_default"] is True
    assert auth_client.delete(f"/api/v1/accounts/{default_id}").status_code == 204
    db.expire_all()
    assert [a.label for a in AccountRepository(db).list()] == ["Alice B"]


def test_delete_account_cascades_its_data(auth_client, db, second):
    UpdateService(db, account_id=second.id).create(update_date=local_today(), yesterday_work="", today_plan="",
                                                   blockers="", final_content=CONTENT, form_values={})
    SettingsService(db, account_id=second.id).update({"automation_enabled": True})
    db.commit()
    acc_id = second.id
    assert auth_client.delete(f"/api/v1/accounts/{acc_id}").status_code == 204
    db.expunge_all()
    assert db.execute(select(DailyUpdate).where(DailyUpdate.account_id == acc_id)).first() is None
    assert db.get(ShiftTrackAccount, acc_id) is None


# ---------------------------------------------------------------------------- isolation
def test_settings_are_per_account_except_global_keys(db, second):
    default = SettingsService(db)
    other = SettingsService(db, account_id=second.id)
    default.update({"tracker_start_window": "09:00-09:10", "automation_enabled": True})
    other.update({"tracker_start_window": "11:00-11:10", "shifttrack_mode": "api"})
    db.commit()
    assert SettingsService(db).start_window() == "09:00-09:10"
    assert SettingsService(db, account_id=second.id).start_window() == "11:00-11:10"
    assert SettingsService(db, account_id=second.id).automation_enabled() is False
    assert SettingsService(db).shifttrack_mode() == "api"  # global: set once, applies to everyone


def test_each_account_has_its_own_update_for_the_day(db, second):
    for acc_id in (None, second.id):
        UpdateService(db, account_id=acc_id).create(update_date=local_today(), yesterday_work="", today_plan="",
                                                    blockers="", final_content=CONTENT, form_values={})
    with pytest.raises(ConflictError):
        UpdateService(db, account_id=second.id).create(update_date=local_today(), yesterday_work="", today_plan="",
                                                       blockers="", final_content=CONTENT, form_values={})
    mine = UpdateService(db).repo.get_by_date(local_today())
    assert UpdateService(db, account_id=second.id).repo.get(mine.id) is None  # not visible to the other account


def test_header_selects_account(auth_client, db, second):
    auth_client.post("/api/v1/updates", json={"final_content": CONTENT})
    hdr = {"X-Account-Id": str(second.id)}
    assert auth_client.get("/api/v1/updates/today").json() is not None
    assert auth_client.get("/api/v1/updates/today", headers=hdr).json() is None
    assert auth_client.get("/api/v1/settings", headers=hdr).json()["account_label"] == "Second"
    assert auth_client.get("/api/v1/updates", headers={"X-Account-Id": "not-a-uuid"}).status_code == 400
    assert auth_client.get("/api/v1/updates",
                           headers={"X-Account-Id": "00000000-0000-0000-0000-000000000000"}).status_code == 404


# ---------------------------------------------------------------------------- locking / modes
def test_account_lock_is_per_account(db, second):
    default_id = AccountRepository(db).default_id()
    assert account_lock_held(default_id) is False
    with account_lock(default_id):
        assert account_lock_held(default_id) is True and account_lock_held(second.id) is False
        with pytest.raises(BrowserBusyError):
            with account_lock(default_id):
                pass
        with account_lock(second.id):  # a different account is not blocked
            pass


def test_browser_mode_only_runs_the_default_account(db, second):
    svc = AutomationService(get_settings())  # SHIFTTRACK_MODE=browser in the test env
    with pytest.raises(ConflictError, match="API mode only"):
        svc.begin(db, ExecutionType.tracker_check, account_id=second.id)


def test_api_mode_runs_accounts_in_parallel_with_separate_tokens(db, api_cfg, second, mock_state):
    svc = AutomationService(api_cfg)
    default_id = AccountRepository(db).default_id()
    exs = [svc.begin(db, ExecutionType.login, account_id=a) for a in (default_id, second.id)]
    # a second job for the same account is refused while the first is pending
    with pytest.raises(ConflictError, match="this account"):
        svc.begin(db, ExecutionType.login, account_id=second.id)

    mock_state.login_delay = 0.5
    threads = [threading.Thread(target=svc.run_job, args=(ex.id,)) for ex in exs]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    db.expire_all()
    assert [db.get(AutomationExecution, ex.id).execution_status for ex in exs] == [ExecutionStatus.success] * 2
    assert mock_state.max_parallel_logins == 2
    assert sorted(mock_state.api_login_users) == sorted([mock_state.user, SECOND_USER])
    for a in (default_id, second.id):
        assert (api_cfg.browser_dir / "accounts" / str(a) / "api_token.enc").exists()
        assert SettingsService(db, api_cfg, account_id=a).api_verified() is True


# ---------------------------------------------------------------------------- scheduler
def _worker_at(moment: datetime) -> SchedulerWorker:
    w = SchedulerWorker()
    w.now = lambda: moment  # type: ignore[method-assign]
    return w


def test_scheduler_plans_every_active_account_in_api_mode(db, second):
    s = SettingsService(db)
    s.update({"automation_enabled": True, "shifttrack_mode": "api"})
    SettingsService(db, account_id=second.id).update({"automation_enabled": True, "tracker_start_window": "11:00-11:10"})
    db.commit()
    w = _worker_at(datetime(2026, 11, 27, 8, 0, tzinfo=TZ))  # Friday
    plans = w.sync_all()
    assert len(plans) == 2
    p2 = plans[second.id]
    assert p2["start_at"][11:13] == "11"
    assert w.scheduler.get_job(w.planner(second.id).start_job) is not None
    assert w.scheduler.get_job(w.planner().start_job) is not None
    assert w.planner(second.id).start_job != w.planner().start_job

    # disabling the account drops its jobs at the next sync
    second.is_active = False
    db.commit()
    w.sync_all()
    assert set(w.planners) == {AccountRepository(db).default_id()}
    assert w.scheduler.get_job(f"tracker-start:{second.id}") is None


def test_scheduler_plans_only_the_default_account_in_browser_mode(db, second):
    SettingsService(db).update({"automation_enabled": True, "shifttrack_mode": "browser"})
    SettingsService(db, account_id=second.id).update({"automation_enabled": True})
    db.commit()
    w = _worker_at(datetime(2026, 11, 27, 8, 0, tzinfo=TZ))
    assert list(w.sync_all()) == [AccountRepository(db).default_id()]
