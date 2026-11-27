"""End-to-end browser automation against the local mock ShiftTrack (never the real site).

The mock reproduces the verified live flow: header Time Tracker drawer -> Stop -> End Session.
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

pytestmark = pytest.mark.browser

CONTENT = "Completed the stand-up and scrum calls, along with the scheduled AI interview successfully."


def run(db, ex_type, update_id=None, svc=None) -> AutomationExecution:
    svc = svc or AutomationService()
    ex = svc.begin_submission(db, update_id) if ex_type == ExecutionType.submit else svc.begin(db, ex_type, update_id=update_id)
    svc.run_job(ex.id)
    db.expire_all()
    return db.get(AutomationExecution, ex.id)


def make_update(db, *, approve=False, content=CONTENT, form_values=None) -> DailyUpdate:
    svc = UpdateService(db)
    upd = svc.create(update_date=local_today(), yesterday_work="", today_plan="", blockers="", final_content=content,
                     form_values=form_values or {})
    if approve:
        svc.approve(upd.id)
    return upd


def test_login_success_and_session_reuse(db):
    ex = run(db, ExecutionType.login)
    assert ex.execution_status == ExecutionStatus.success, ex.error_message
    assert ex.details["login_ok"] is True and ex.screenshot_path
    ex2 = run(db, ExecutionType.login)
    assert any("Existing session is still valid" in s["msg"] for s in ex2.details["steps"])
    raw = (get_settings().browser_dir / "storage_state.enc").read_bytes()
    assert b"mock_session" not in raw  # encrypted at rest


def test_wrong_password_reports_auth_failure(db):
    repo = AccountRepository(db)
    repo.set_password(repo.default(), "wrong")
    db.commit()
    ex = run(db, ExecutionType.login, svc=AutomationService(get_settings()))
    assert ex.execution_status == ExecutionStatus.failed
    assert "Invalid email or password" in ex.error_message and ex.details["login_ok"] is False


def test_otp_pauses_for_manual_intervention(db, mock_state):
    mock_state.mode = "otp"
    ex = run(db, ExecutionType.login)
    assert ex.execution_status == ExecutionStatus.manual_intervention_required


def test_tracker_check_reads_live_state(db, mock_state):
    mock_state.reset_tracker(running_minutes=100)
    ex = run(db, ExecutionType.tracker_check)
    assert ex.execution_status == ExecutionStatus.success, ex.error_message
    t = ex.details["tracker"]
    assert t["is_running"] is True and t["status"] == "WORKING" and 99 <= t["tracked_minutes"] <= 101
    db.expire_all()
    assert SettingsService(db).tracker_state()["tracked_minutes"] == t["tracked_minutes"]


def test_start_tracker_without_project_is_refused(db, mock_state, verified_mapping):
    ex = run(db, ExecutionType.tracker_start)
    assert ex.execution_status == ExecutionStatus.failed and "Set a default project" in ex.error_message
    assert mock_state.starts == []


def test_start_tracker_selects_project_and_type(db, mock_state, verified_mapping):
    verified_mapping.update({"default_form_values": {"project": "Manoj"}})
    db.commit()
    ex = run(db, ExecutionType.tracker_start)
    assert ex.execution_status == ExecutionStatus.success, (ex.error_message, ex.details.get("steps"))
    assert mock_state.starts == [{"project": "p2", "type": "Non-Billable", "nonBillableReason": ""}]
    assert mock_state.tracker["isRunning"] is True
    # Second start is a no-op
    ex = run(db, ExecutionType.tracker_start)
    assert ex.execution_status == ExecutionStatus.skipped and len(mock_state.starts) == 1


def test_non_billable_reason_is_optional(db, mock_state, verified_mapping):
    """Reason left empty -> not filled and the start is not blocked; filled when configured."""
    SettingsService(db).update({"default_form_values": {"project": "Apollo", "billing_type": "Non-Billable"}})
    db.commit()
    ex = run(db, ExecutionType.tracker_start)
    assert ex.execution_status == ExecutionStatus.success, ex.error_message
    assert mock_state.starts[0]["nonBillableReason"] == ""
    assert any("Left 'Reason for Non-Billable' empty" in s["msg"] for s in ex.details["steps"])

    mock_state.reset()
    SettingsService(db).update({"default_form_values": {"project": "Apollo", "billing_type": "Non-Billable",
                                                        "non_billable_reason": "Internal support work"}})
    db.commit()
    ex = run(db, ExecutionType.tracker_start)
    assert ex.execution_status == ExecutionStatus.success, ex.error_message
    assert mock_state.starts[0]["nonBillableReason"] == "Internal support work"


def test_inspect_form_discovers_end_session(db, mock_state):
    mock_state.reset_tracker(running_minutes=60)
    ex = run(db, ExecutionType.inspect)
    assert ex.execution_status == ExecutionStatus.success, ex.error_message
    insp = ex.details["inspection"]
    assert insp["form_found"] is True
    labels = {c["label"] for c in insp["after_navigation"]["controls"]}
    assert "Work Update (min 50 chars)" in labels and "Client Chat" in labels


def test_fill_preview_never_submits(db, mock_state):
    mock_state.reset_tracker(running_minutes=60)
    upd = make_update(db)
    ex = run(db, ExecutionType.fill, upd.id)
    assert ex.execution_status == ExecutionStatus.success, (ex.error_message, ex.details.get("steps"))
    assert mock_state.submissions == [] and mock_state.tracker["isRunning"] is True
    db.refresh(upd)
    assert upd.status == UpdateStatus.pending_approval


def test_fill_preview_requires_running_tracker(db, mock_state):
    upd = make_update(db)
    ex = run(db, ExecutionType.fill, upd.id)
    assert ex.execution_status == ExecutionStatus.failed and "not running" in ex.error_message


def test_end_session_waits_for_minimum_work_time(db, mock_state, verified_mapping):
    mock_state.reset_tracker(running_minutes=100)
    upd = make_update(db, approve=True)
    ex = run(db, ExecutionType.submit, upd.id)
    assert ex.execution_status == ExecutionStatus.skipped
    assert 409 <= ex.details["retry_after_minutes"] <= 411  # 510 - 100
    assert "Nothing was submitted" in ex.error_message
    assert mock_state.submissions == [] and mock_state.tracker["isRunning"] is True
    db.refresh(upd)
    assert upd.status == UpdateStatus.approved  # ready for the retry


def test_end_session_success_and_duplicates_blocked(db, mock_state, verified_mapping):
    mock_state.reset_tracker(running_minutes=515)
    upd = make_update(db, approve=True)
    ex = run(db, ExecutionType.submit, upd.id)
    assert ex.execution_status == ExecutionStatus.success, (ex.error_message, ex.details.get("steps"))
    assert ex.details["verification"]["responses"][0]["status"] == 200
    assert len(mock_state.submissions) == 1
    sub = mock_state.submissions[0]
    assert sub["update"] == CONTENT and sub["clientChat"] == "" and sub["type"] == "Non-Billable"
    assert mock_state.tracker["status"] == "COMPLETED"
    db.refresh(upd)
    assert upd.status == UpdateStatus.submitted and upd.submitted_at

    with pytest.raises(ConflictError, match="already submitted"):
        AutomationService().begin_submission(db, upd.id)
    db.rollback()

    # Even if local state were wrong, a finished session cannot be ended twice
    upd.status = UpdateStatus.approved
    db.commit()
    ex = run(db, ExecutionType.submit, upd.id)
    assert ex.execution_status == ExecutionStatus.failed and "not running" in ex.error_message
    assert len(mock_state.submissions) == 1


def test_billable_session_fills_hours(db, mock_state, verified_mapping):
    mock_state.reset_tracker(running_minutes=520, billing_type="Billable")
    upd = make_update(db, approve=True, form_values={"hours": "8"})
    ex = run(db, ExecutionType.submit, upd.id)
    assert ex.execution_status == ExecutionStatus.success, (ex.error_message, ex.details.get("steps"))
    assert mock_state.submissions[0]["hours"] == "8"


def test_server_error_is_failure(db, mock_state, verified_mapping):
    mock_state.reset_tracker(running_minutes=520)
    mock_state.mode = "reject"
    upd = make_update(db, approve=True)
    ex = run(db, ExecutionType.submit, upd.id)
    assert ex.execution_status == ExecutionStatus.failed
    db.refresh(upd)
    assert upd.status == UpdateStatus.failed


def test_no_response_is_uncertain_and_blocks_retry(db, mock_state, verified_mapping):
    mock_state.reset_tracker(running_minutes=520)
    mock_state.mode = "hang"
    upd = make_update(db, approve=True)
    ex = run(db, ExecutionType.submit, upd.id)
    assert ex.execution_status == ExecutionStatus.uncertain
    db.refresh(upd)
    assert upd.status == UpdateStatus.needs_verification
    with pytest.raises(ConflictError, match="uncertain"):
        AutomationService().begin_submission(db, upd.id)
    db.rollback()
    upd = AutomationService().record_verification(db, upd.id, submitted=True, note="seen on ShiftTrack")
    assert upd.status == UpdateStatus.submitted


def test_short_content_never_reaches_shifttrack(db, mock_state):
    mock_state.reset_tracker(running_minutes=520)
    upd = make_update(db, content="too short")
    ex = run(db, ExecutionType.fill, upd.id)
    assert ex.execution_status == ExecutionStatus.failed and "at least 50" in ex.error_message
    assert mock_state.submissions == []
