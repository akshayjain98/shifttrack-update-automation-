"""Sync what an account needs from ShiftTrack to start the tracker: its projects and their billing rules.

Uses the JSON API in either connection mode (the project list is only available there). The result is
stored per account (SettingsService.projects_catalog) so the dashboard can offer the account's own
projects instead of a hard-coded name.
"""
from __future__ import annotations

import logging
import uuid
from typing import Any

from app.automation.api_client import ShiftTrackApiClient, project_summary
from app.automation.errors import ConfigurationError
from app.core.config import Settings
from app.core.database import account_lock, db_session
from app.repositories.account_repository import AccountRepository
from app.services.settings_service import SettingsService
from app.utils.helpers import utcnow

log = logging.getLogger(__name__)


def store_catalog(account_id: uuid.UUID | None, client: ShiftTrackApiClient, cfg: Settings) -> list[dict]:
    """Read the project list with an already signed-in client and save it for the account."""
    projects = [project_summary(p) for p in client.all_projects()]
    with db_session() as db:
        SettingsService(db, cfg, account_id=account_id).set_projects_catalog(projects, utcnow().isoformat())
        db.commit()
    client.step(f"Synced {len(projects)} project(s) from ShiftTrack")
    return projects


def sync_account(cfg: Settings, account_id: uuid.UUID) -> dict[str, Any]:
    """Sign in as the account, read its projects and live tracker, store them. Raises AutomationError subclasses."""
    with db_session() as db:
        creds = AccountRepository(db).credentials(account_id)
    if creds is None or not creds.configured:
        raise ConfigurationError("This ShiftTrack account has no credentials")
    steps: list[str] = []

    def step(msg: str) -> None:
        steps.append(msg)
        log.info("[sync %s] %s", str(account_id)[:8], msg)

    # Same lock as jobs: never refresh the account's token while one of its jobs uses it.
    with account_lock(account_id), ShiftTrackApiClient(cfg, step, creds) as client:
        client.login()
        state = client.tracker_state()
        store_catalog(account_id, client, cfg)
    with db_session() as db:
        s = SettingsService(db, cfg, account_id=account_id)
        s.set_tracker_state(state.as_dict())
        s.set_api_verified()  # login + tracker read worked, exactly what "Test login" proves
        db.commit()
    return {"tracker": state.as_dict(), "steps": steps}
