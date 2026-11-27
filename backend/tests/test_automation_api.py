"""SHIFTTRACK_MODE=api end-to-end against the local mock ShiftTrack (never the real site).

Same flows as test_automation_playwright.py, but over the JSON API: no browser is launched.
"""
from __future__ import annotations

import pytest

from app.core.config import get_settings
from app.models import AutomationExecution, DailyUpdate, ExecutionStatus, ExecutionType, UpdateStatus
from app.repositories.account_repository import AccountRepository
from app.services.automation_service import AutomationService
from app.services.automation_service_errors import ConflictError
from app.services.settings_service import SettingsService
from app.services.update_service import UpdateService
from app.utils.helpers import local_today

CONTENT = "Completed the stand-up and scrum calls, along with the scheduled AI interview successfully."


@pytest.fixture
def api_cfg():  # noqa: ANN201
    return get_settings().model_copy(update={"shifttrack_mode": "api"})


@pytest.fixture
def svc(api_cfg):  # noqa: ANN001, ANN201
    return AutomationService(api_cfg)


@pytest.fixture
def api_verified(db, svc):  # noqa: ANN001, ANN201
    ex = run(db, svc, ExecutionType.login)
    assert ex.execution_status == ExecutionStatus.success, ex.error_message
    return True


def run(db, svc, ex_type, update_id=None) -> AutomationExecution:  # noqa: ANN001
    ex = svc.begin_submission(db, update_id) if ex_type == ExecutionType.submit else svc.begin(db, ex_type, update_id=update_id)
    svc.run_job(ex.id)
    db.expire_all()
    return db.get(AutomationExecution, ex.id)


def make_update(db, *, approve=False, content=CONTENT, form_values=None) -> DailyUpdate:  # noqa: ANN001
    us = UpdateService(db)
    upd = us.create(update_date=local_today(), yesterday_work="", today_plan="", blockers="", final_content=content,
                    form_values=form_values or {})
    if approve:
        us.approve(upd.id)
    return upd


def _steps(ex: AutomationExecution) -> list[str]:
    return [s["msg"] for s in ex.details["steps"]]


# ---------------------------------------------------------------------------- login / session
def test_login_reuses_encrypted_token_and_marks_api_verified(db, svc, api_cfg, mock_state):
    ex = run(db, svc, ExecutionType.login)
    assert ex.execution_status == ExecutionStatus.success, ex.error_message
    assert ex.details["login_ok"] is True and ex.details["mode"] == "api" and not ex.screenshot_path
    assert SettingsService(db, api_cfg).api_verified() is True
    acc_id = AccountRepository(db).default_id()
    raw = (api_cfg.browser_dir / "accounts" / str(acc_id) / "api_token.enc").read_bytes()
    assert next(iter(mock_state.sessions)).encode() not in raw  # encrypted at rest

    ex2 = run(db, svc, ExecutionType.login)
    assert "Existing API session is still valid" in _steps(ex2) and mock_state.api_logins == 1


def test_expired_token_signs_in_again(db, svc, mock_state):
    run(db, svc, ExecutionType.login)
    mock_state.sessions.clear()  # ShiftTrack forgot the token
    ex = run(db, svc, ExecutionType.tracker_check)
    assert ex.execution_status == ExecutionStatus.success, ex.error_message
    assert mock_state.api_logins == 2


def test_wrong_password_is_auth_failure(db, api_cfg):
    repo = AccountRepository(db)
    repo.set_password(repo.default(), "wrong")
    db.commit()
    cfg = api_cfg
    ex = run(db, AutomationService(cfg), ExecutionType.login)
    assert ex.execution_status == ExecutionStatus.failed and ex.details["login_ok"] is False
    assert "Invalid Username or Password" in ex.error_message
    assert SettingsService(db, cfg).api_verified() is False


def test_otp_is_manual_intervention(db, svc, mock_state):
    mock_state.mode = "otp"
    ex = run(db, svc, ExecutionType.login)
    assert ex.execution_status == ExecutionStatus.manual_intervention_required


# ---------------------------------------------------------------------------- tracker
def test_tracker_check_reads_live_state(db, svc, api_cfg, mock_state):
    mock_state.reset_tracker(running_minutes=100)
    ex = run(db, svc, ExecutionType.tracker_check)
    assert ex.execution_status == ExecutionStatus.success, ex.error_message
    t = ex.details["tracker"]
    assert t["is_running"] is True and t["status"] == "WORKING" and 99 <= t["tracked_minutes"] <= 101
    db.expire_all()
    assert SettingsService(db, api_cfg).tracker_state()["tracked_minutes"] == t["tracked_minutes"]


def test_start_tracker_sends_web_app_payload(db, svc, api_cfg, mock_state):
    SettingsService(db, api_cfg).update({"default_form_values": {"project": "Manoj"}})
    db.commit()
    ex = run(db, svc, ExecutionType.tracker_start)
    assert ex.execution_status == ExecutionStatus.success, ex.error_message
    # project "Manoj" -> p2, not billable -> ShiftTrack's own default reason
    assert mock_state.starts == [{"workType": "Project", "project": "p2", "type": "Non-Billable",
                                  "nonBillableReason": "User don't have permission to work on a billable project"}]
    assert mock_state.tracker["isRunning"] is True
    ex = run(db, svc, ExecutionType.tracker_start)
    assert ex.execution_status == ExecutionStatus.skipped and len(mock_state.starts) == 1


def test_start_billable_project_rules(db, svc, api_cfg, mock_state):
    s = SettingsService(db, api_cfg)
    s.update({"default_form_values": {"project": "Apollo", "billing_type": "Non-Billable"}})
    db.commit()
    ex = run(db, svc, ExecutionType.tracker_start)
    assert ex.execution_status == ExecutionStatus.failed and "Reason for Non-Billable" in ex.error_message
    assert mock_state.starts == []

    s.update({"default_form_values": {"project": "Apollo", "billing_type": "Billable"}})
    db.commit()
    ex = run(db, svc, ExecutionType.tracker_start)
    assert ex.execution_status == ExecutionStatus.success, ex.error_message
    assert mock_state.starts[0]["project"] == "p1" and mock_state.starts[0]["type"] == "Billable"


def test_unknown_project_lists_choices(db, svc, api_cfg, mock_state):
    SettingsService(db, api_cfg).update({"default_form_values": {"project": "Nope"}})
    db.commit()
    ex = run(db, svc, ExecutionType.tracker_start)
    assert ex.execution_status == ExecutionStatus.failed and "Apollo Website" in ex.error_message
    assert "Mobile Only" not in ex.error_message  # canStartFromWeb=false is hidden, like the web app


def test_inspect_lists_projects(db, svc, mock_state):
    ex = run(db, svc, ExecutionType.inspect)
    assert ex.execution_status == ExecutionStatus.success, ex.error_message
    insp = ex.details["inspection"]
    assert insp["mode"] == "api" and {p["id"] for p in insp["projects"]} == {"p1", "p2", "p3"}


# ---------------------------------------------------------------------------- fill (dry run) / submit
def test_fill_is_a_dry_run_with_exact_request(db, svc, mock_state):
    mock_state.reset_tracker(running_minutes=60)
    upd = make_update(db)
    ex = run(db, svc, ExecutionType.fill, upd.id)
    assert ex.execution_status == ExecutionStatus.success, ex.error_message
    prev = ex.details["request_preview"]
    assert prev["path"] == "/v2/work-update/web-tracker-update"
    assert prev["body"] == {"update": CONTENT, "clientChat": "", "hours": ""}
    assert mock_state.submissions == [] and mock_state.tracker["isRunning"] is True
    db.refresh(upd)
    assert upd.status == UpdateStatus.pending_approval


def test_submit_requires_api_verification(db, svc):
    upd = make_update(db, approve=True)
    with pytest.raises(ConflictError, match="API connection is not verified"):
        svc.begin_submission(db, upd.id)


def test_end_session_waits_for_minimum_work_time(db, svc, mock_state, api_verified):
    mock_state.reset_tracker(running_minutes=100)
    upd = make_update(db, approve=True)
    ex = run(db, svc, ExecutionType.submit, upd.id)
    assert ex.execution_status == ExecutionStatus.skipped and "Nothing was submitted" in ex.error_message
    assert mock_state.submissions == []
    db.refresh(upd)
    assert upd.status == UpdateStatus.approved


def test_end_session_success_and_duplicates_blocked(db, svc, mock_state, api_verified):
    mock_state.reset_tracker(running_minutes=515)
    upd = make_update(db, approve=True)
    ex = run(db, svc, ExecutionType.submit, upd.id)
    assert ex.execution_status == ExecutionStatus.success, (ex.error_message, _steps(ex))
    assert ex.details["verification"]["response"]["status"] == 200
    assert mock_state.submissions[0]["update"] == CONTENT and mock_state.tracker["status"] == "COMPLETED"
    db.refresh(upd)
    assert upd.status == UpdateStatus.submitted
    with pytest.raises(ConflictError, match="already submitted"):
        svc.begin_submission(db, upd.id)
    db.rollback()

    upd.status = UpdateStatus.approved
    db.commit()
    ex = run(db, svc, ExecutionType.submit, upd.id)
    assert ex.execution_status == ExecutionStatus.failed and "not running" in ex.error_message
    assert len(mock_state.submissions) == 1


def test_billable_session_needs_hours(db, svc, mock_state, api_verified):
    mock_state.reset_tracker(running_minutes=520, billing_type="Billable")
    upd = make_update(db, approve=True)
    ex = run(db, svc, ExecutionType.submit, upd.id)
    assert ex.execution_status == ExecutionStatus.failed and "Billable Hours" in ex.error_message
    assert mock_state.submissions == []
    db.refresh(upd)
    assert upd.status == UpdateStatus.failed  # nothing was sent, so not 'needs verification'

    upd.status = UpdateStatus.approved
    upd.form_values = {"hours": "8"}
    db.commit()
    ex = run(db, svc, ExecutionType.submit, upd.id)
    assert ex.execution_status == ExecutionStatus.success, ex.error_message
    assert mock_state.submissions[0]["hours"] == "8"


def test_paused_session_sends_tracker_ids(db, svc, mock_state, api_verified):
    mock_state.reset_tracker(running_minutes=520)
    mock_state.tracker.update({"isPaused": True, "_id": "wu-1"})
    mock_state.tracker["trackerData"]["_id"] = "tr-1"
    mock_state.tracker["trackerData"]["totalTime"] = 8.7
    upd = make_update(db, approve=True)
    ex = run(db, svc, ExecutionType.submit, upd.id)
    assert ex.execution_status == ExecutionStatus.success, ex.error_message
    assert mock_state.end_queries == [{"trackerId": "tr-1", "workUpdateId": "wu-1"}]


def test_rejected_update_is_failure(db, svc, mock_state, api_verified):
    mock_state.reset_tracker(running_minutes=520)
    mock_state.mode = "invalid"
    upd = make_update(db, approve=True)
    ex = run(db, svc, ExecutionType.submit, upd.id)
    assert ex.execution_status == ExecutionStatus.failed and "HTTP 422" in ex.error_message
    db.refresh(upd)
    assert upd.status == UpdateStatus.failed


@pytest.mark.parametrize("mode", ["reject", "hang"])
def test_server_error_or_timeout_is_uncertain(db, svc, mock_state, api_verified, mode):
    mock_state.reset_tracker(running_minutes=520)
    mock_state.mode = mode
    upd = make_update(db, approve=True)
    ex = run(db, svc, ExecutionType.submit, upd.id)
    assert ex.execution_status == ExecutionStatus.uncertain, ex.error_message
    db.refresh(upd)
    assert upd.status == UpdateStatus.needs_verification
    with pytest.raises(ConflictError, match="uncertain"):
        svc.begin_submission(db, upd.id)
    db.rollback()


# ---------------------------------------------------------------------------- mode chosen in the dashboard
def test_dashboard_mode_overrides_env(db, auth_client, mock_state):
    """SHIFTTRACK_MODE=browser in the test env; the dashboard switch makes jobs use the API."""
    r = auth_client.get("/api/v1/settings")
    assert r.json()["shifttrack_mode"] == "browser" and r.json()["shifttrack_mode_env"] == "browser"

    r = auth_client.put("/api/v1/settings", json={"shifttrack_mode": "api"})
    assert r.status_code == 200 and r.json()["shifttrack_mode"] == "api"
    assert auth_client.get("/api/v1/automation/status").json()["shifttrack_mode"] == "api"

    db.expire_all()
    ex = run(db, AutomationService(), ExecutionType.login)  # default (.env = browser) config
    assert ex.execution_status == ExecutionStatus.success, ex.error_message
    assert "Mode: direct API" in _steps(ex) and mock_state.api_logins == 1 and not ex.screenshot_path

    r = auth_client.put("/api/v1/settings", json={"shifttrack_mode": "sideways"})
    assert r.status_code == 422
