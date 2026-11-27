"""Syncing an account's ShiftTrack projects and picking the default one for the automation."""
from __future__ import annotations

import pytest

from app.core.config import get_settings
from app.models import AutomationExecution, ExecutionStatus, ExecutionType
from app.repositories.account_repository import AccountRepository
from app.services.automation_service import AutomationService
from app.services.settings_service import SettingsService

SECOND_USER, SECOND_PW = "second@example.com", "second-password"


@pytest.fixture
def api_cfg():  # noqa: ANN201
    return get_settings().model_copy(update={"shifttrack_mode": "api"})


def _run(db, svc, ex_type, account_id=None) -> AutomationExecution:  # noqa: ANN001
    ex = svc.begin(db, ex_type, account_id=account_id)
    svc.run_job(ex.id)
    db.expire_all()
    return db.get(AutomationExecution, ex.id)


def test_new_account_has_no_hardcoded_project(db):
    acc = AccountRepository(db).create(label="Other", username="other@example.com", password="pw")
    db.commit()
    s = SettingsService(db, get_settings(), account_id=acc.id)
    assert s.default_form_values()["project"] == "" and s.default_project() is None


def test_sync_stores_projects_and_billing_rules(auth_client, db, mock_state):
    acc_id = AccountRepository(db).default_id()
    r = auth_client.post(f"/api/v1/accounts/{acc_id}/sync")
    assert r.status_code == 200, r.text
    proj = r.json()["projects"]
    assert proj["synced_at"]
    by_id = {p["id"]: p for p in proj["projects"]}
    assert set(by_id) == {"p1", "p2", "p3", "p4"}
    assert by_id["p1"]["can_billable"] is True and by_id["p2"]["can_billable"] is False
    assert by_id["p4"]["can_start_from_web"] is False
    assert proj["default"]["project_id"] is None  # several projects: the user picks one
    db.expire_all()
    assert SettingsService(db, get_settings(), account_id=acc_id).api_verified() is True


def test_sync_wrong_password_is_400(auth_client, db):
    repo = AccountRepository(db)
    repo.set_password(repo.default(), "wrong")
    db.commit()
    r = auth_client.post(f"/api/v1/accounts/{repo.default_id()}/sync")
    assert r.status_code == 400 and "Invalid Username or Password" in r.json()["detail"]


def test_pick_default_project_validates_billing(auth_client, db):
    acc_id = AccountRepository(db).default_id()
    url = f"/api/v1/accounts/{acc_id}/default-project"
    assert auth_client.put(url, json={"project_id": "p1"}).status_code == 422  # unsynced
    auth_client.post(f"/api/v1/accounts/{acc_id}/sync")
    assert auth_client.put(url, json={"project_id": "p2", "billing_type": "Billable"}).status_code == 422
    assert auth_client.put(url, json={"project_id": "p4"}).status_code == 422  # not startable from the web
    r = auth_client.put(url, json={"project_id": "p1", "billing_type": "Non-Billable"})
    assert r.status_code == 422 and "Reason for Non-Billable" in r.json()["detail"]

    r = auth_client.put(url, json={"project_id": "p1", "billing_type": "Non-Billable", "non_billable_reason": "Internal"})
    assert r.status_code == 200, r.text
    d = r.json()["projects"]["default"]
    assert d == {"project_id": "p1", "project": "Apollo Website", "billing_type": "Non-Billable", "non_billable_reason": "Internal"}

    r = auth_client.put(url, json={"project_id": "p3", "billing_type": "Billable", "non_billable_reason": "ignored"})
    assert r.json()["projects"]["default"]["non_billable_reason"] == ""


def test_tracker_starts_on_the_picked_project(auth_client, db, api_cfg, mock_state):
    acc_id = AccountRepository(db).default_id()
    auth_client.post(f"/api/v1/accounts/{acc_id}/sync")
    auth_client.put(f"/api/v1/accounts/{acc_id}/default-project", json={"project_id": "p3", "billing_type": "Billable"})
    ex = _run(db, AutomationService(api_cfg), ExecutionType.tracker_start)
    assert ex.execution_status == ExecutionStatus.success, ex.error_message
    assert mock_state.starts[0]["project"] == "p3" and mock_state.starts[0]["type"] == "Billable"


def test_test_login_syncs_projects_per_account(db, api_cfg, mock_state):
    mock_state.extra_users[SECOND_USER] = SECOND_PW
    second = AccountRepository(db).create(label="Second", username=SECOND_USER, password=SECOND_PW)
    db.commit()
    ex = _run(db, AutomationService(api_cfg), ExecutionType.login, second.id)
    assert ex.execution_status == ExecutionStatus.success, ex.error_message
    db.expire_all()
    assert len(SettingsService(db, api_cfg, account_id=second.id).projects_catalog()["projects"]) == 4
    assert SettingsService(db, api_cfg).projects_catalog() == {}  # the default account was not touched


def test_single_project_becomes_default(db, api_cfg):
    acc = AccountRepository(db).create(label="Solo", username="solo@example.com", password="pw")
    db.commit()
    s = SettingsService(db, api_cfg, account_id=acc.id)
    s.set_projects_catalog([{"id": "x1", "name": "Only One", "can_billable": False, "can_start_from_web": True},
                            {"id": "x2", "name": "Mobile", "can_billable": False, "can_start_from_web": False}], "t")
    db.commit()
    assert s.default_project()["id"] == "x1"
    assert s.default_form_values()["project"] == "Only One"
