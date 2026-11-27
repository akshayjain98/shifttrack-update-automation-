"""ShiftTrack accounts managed by the dashboard admin. Passwords are write-only and encrypted at rest."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.v1.endpoints.settings import _hint
from app.api.deps import current_user
from app.automation.api_client import api_token_store
from app.core.config import get_settings
from app.automation.errors import AuthenticationError, AutomationError, ManualInterventionRequired
from app.core.database import BrowserBusyError, account_lock_held, get_db
from app.models import ShiftTrackAccount
from app.repositories.account_repository import AccountRepository
from app.repositories.execution_repository import ExecutionRepository
from app.schemas.account import (
    AccountCreate,
    AccountOut,
    AccountProjects,
    AccountToday,
    AccountUpdate,
    DefaultProjectIn,
    DefaultProjectOut,
)
from app.services.project_sync import sync_account
from app.services.settings_service import SettingsService
from app.utils.helpers import local_today, sanitize_error

router = APIRouter(prefix="/accounts", tags=["accounts"], dependencies=[Depends(current_user)])


def _projects(s: SettingsService) -> AccountProjects:
    catalog, vals, chosen = s.projects_catalog(), s.default_form_values(), s.default_project()
    return AccountProjects(
        synced_at=catalog.get("synced_at"),
        projects=catalog.get("projects", []),
        default=DefaultProjectOut(
            project_id=chosen["id"] if chosen else None,
            project=str(vals.get("project") or ""),
            billing_type=str(vals.get("billing_type") or "Non-Billable"),
            non_billable_reason=str(vals.get("non_billable_reason") or ""),
        ),
    )


def _out(db: Session, acc: ShiftTrackAccount) -> AccountOut:
    s = SettingsService(db, get_settings(), account_id=acc.id)
    plan = s.tracker_plan()
    today = AccountToday(**{k: plan.get(k) for k in AccountToday.model_fields}) \
        if plan.get("date") == local_today().isoformat() else AccountToday()
    return AccountOut(
        id=str(acc.id), label=acc.label, username_hint=_hint(acc.username), is_active=acc.is_active,
        is_default=acc.is_default, automation_enabled=s.automation_enabled(), api_verified=s.api_verified(),
        busy=bool(ExecutionRepository(db, acc.id).running()) or account_lock_held(acc.id),
        today=today, projects=_projects(s), created_at=acc.created_at,
    )


def _get(db: Session, account_id: uuid.UUID) -> ShiftTrackAccount:
    acc = AccountRepository(db).get(account_id)
    if acc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "ShiftTrack account not found")
    return acc


def _forget_session(acc: ShiftTrackAccount, db: Session) -> None:
    """Credentials changed: the stored token and the API verification belong to the old login."""
    creds = AccountRepository(db).credentials(acc.id)
    api_token_store(get_settings(), creds).clear()
    SettingsService(db, get_settings(), account_id=acc.id).clear_api_verified()


@router.get("", response_model=list[AccountOut])
def list_accounts(db: Session = Depends(get_db)) -> list[AccountOut]:
    return [_out(db, a) for a in AccountRepository(db).list()]


@router.post("", response_model=AccountOut, status_code=status.HTTP_201_CREATED)
def create_account(body: AccountCreate, db: Session = Depends(get_db)) -> AccountOut:
    repo = AccountRepository(db)
    if repo.by_username(body.username):
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this ShiftTrack username already exists")
    try:
        acc = repo.create(label=body.label, username=body.username, password=body.password, is_active=body.is_active)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this ShiftTrack username already exists") from None
    return _out(db, acc)


@router.get("/{account_id}", response_model=AccountOut)
def get_account(account_id: uuid.UUID, db: Session = Depends(get_db)) -> AccountOut:
    return _out(db, _get(db, account_id))


@router.put("/{account_id}", response_model=AccountOut)
def update_account(account_id: uuid.UUID, body: AccountUpdate, db: Session = Depends(get_db)) -> AccountOut:
    repo = AccountRepository(db)
    acc = _get(db, account_id)
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    if "username" in changes:
        changes["username"] = changes["username"].strip()
        other = repo.by_username(changes["username"])
        if other is not None and other.id != acc.id:
            raise HTTPException(status.HTTP_409_CONFLICT, "An account with this ShiftTrack username already exists")
    if changes.get("is_active") is False and acc.is_default:
        raise HTTPException(status.HTTP_409_CONFLICT, "Make another account the default before disabling this one")
    credentials_changed = changes.get("username", acc.username) != acc.username or "password" in changes
    if credentials_changed:
        _forget_session(acc, db)
    if "label" in changes:
        acc.label = changes["label"].strip()
    if "username" in changes:
        acc.username = changes["username"]
    if "password" in changes:
        repo.set_password(acc, changes["password"])
    if "is_active" in changes:
        acc.is_active = changes["is_active"]
    db.commit()
    return _out(db, acc)


@router.post("/{account_id}/default", response_model=AccountOut)
def make_default(account_id: uuid.UUID, db: Session = Depends(get_db)) -> AccountOut:
    """The default account is used in browser mode and when a request names no account."""
    acc = _get(db, account_id)
    if not acc.is_active:
        raise HTTPException(status.HTTP_409_CONFLICT, "Enable the account before making it the default")
    AccountRepository(db).make_default(acc)
    db.commit()
    return _out(db, acc)


@router.post("/{account_id}/sync", response_model=AccountOut)
def sync_projects(account_id: uuid.UUID, db: Session = Depends(get_db)) -> AccountOut:
    """Sign in as the account and fetch its projects (with billing rules) and live tracker from ShiftTrack."""
    acc = _get(db, account_id)
    try:
        sync_account(get_settings(), acc.id)
    except BrowserBusyError:
        raise HTTPException(status.HTTP_409_CONFLICT, "A job is running for this account. Try again when it has finished.") from None
    except AuthenticationError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, sanitize_error(str(exc))) from None
    except ManualInterventionRequired as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, sanitize_error(str(exc))) from None
    except AutomationError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, sanitize_error(str(exc))) from None
    db.expire_all()
    return _out(db, acc)


@router.put("/{account_id}/default-project", response_model=AccountOut)
def set_default_project(account_id: uuid.UUID, body: DefaultProjectIn, db: Session = Depends(get_db)) -> AccountOut:
    """Pick, from the synced list, the project (and work type) the automation starts the tracker on."""
    acc = _get(db, account_id)
    try:
        SettingsService(db, get_settings(), account_id=acc.id).set_default_project(
            body.project_id, billing_type=body.billing_type, reason=body.non_billable_reason)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from None
    db.commit()
    return _out(db, acc)


@router.delete("/{account_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
def delete_account(account_id: uuid.UUID, db: Session = Depends(get_db)) -> Response:
    """Deletes the account with its settings, updates and history."""
    acc = _get(db, account_id)
    if acc.is_default and len(AccountRepository(db).list()) > 1:
        raise HTTPException(status.HTTP_409_CONFLICT, "Make another account the default before deleting this one")
    if ExecutionRepository(db, acc.id).running() or account_lock_held(acc.id):
        raise HTTPException(status.HTTP_409_CONFLICT, "A job is running for this account. Try again when it has finished.")
    _forget_session(acc, db)
    db.delete(acc)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
