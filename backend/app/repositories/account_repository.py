"""ShiftTrack accounts and their (encrypted) credentials."""
from __future__ import annotations

import uuid
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.automation.credentials import AccountCredentials
from app.core.logging import register_secret
from app.core.security import decrypt_bytes, encrypt_bytes
from app.models import ApplicationSetting, AutomationExecution, DailyUpdate, ShiftTrackAccount


class AccountRepository:
    def __init__(self, db: Session):
        self.db = db

    # ------------------------------------------------------------------ reads
    def get(self, account_id: uuid.UUID) -> ShiftTrackAccount | None:
        return self.db.get(ShiftTrackAccount, account_id)

    def list(self, *, active_only: bool = False) -> list[ShiftTrackAccount]:
        stmt = select(ShiftTrackAccount).order_by(ShiftTrackAccount.is_default.desc(), ShiftTrackAccount.created_at)
        if active_only:
            stmt = stmt.where(ShiftTrackAccount.is_active.is_(True))
        return list(self.db.execute(stmt).scalars())

    def default(self) -> ShiftTrackAccount | None:
        return self.db.execute(
            select(ShiftTrackAccount).where(ShiftTrackAccount.is_default.is_(True))
        ).scalar_one_or_none()

    def default_id(self) -> uuid.UUID | None:
        acc = self.default()
        return acc.id if acc else None

    def by_username(self, username: str) -> ShiftTrackAccount | None:
        return self.db.execute(
            select(ShiftTrackAccount).where(ShiftTrackAccount.username == username)
        ).scalar_one_or_none()

    def credentials(self, account_id: uuid.UUID | None) -> AccountCredentials | None:
        acc = self.get(account_id) if account_id else None
        if acc is None:
            return None
        raw = decrypt_bytes(acc.password_enc)
        password = raw.decode() if raw is not None else ""
        register_secret(password)
        return AccountCredentials(acc.id, acc.username, password)

    # ------------------------------------------------------------------ writes
    def create(self, *, label: str, username: str, password: str, is_active: bool = True) -> ShiftTrackAccount:
        first = self.default() is None
        acc = ShiftTrackAccount(label=label, username=username, password_enc=encrypt_bytes(password.encode()),
                                is_active=is_active, is_default=first)
        self.db.add(acc)
        self.db.flush()
        if first:
            self.adopt_orphans(acc.id)
        return acc

    def set_password(self, acc: ShiftTrackAccount, password: str) -> None:
        acc.password_enc = encrypt_bytes(password.encode())

    def make_default(self, acc: ShiftTrackAccount) -> None:
        self.db.execute(update(ShiftTrackAccount).where(ShiftTrackAccount.is_default.is_(True)).values(is_default=False))
        self.db.flush()
        acc.is_default = True
        self.db.flush()

    def adopt_orphans(self, account_id: uuid.UUID) -> None:
        """Rows written before any account existed belong to the first account."""
        from app.services.settings_service import ACCOUNT_KEYS

        for model in (DailyUpdate, AutomationExecution):
            self.db.execute(update(model).where(model.account_id.is_(None)).values(account_id=account_id))
        self.db.execute(
            update(ApplicationSetting)
            .where(ApplicationSetting.account_id.is_(None), ApplicationSetting.setting_key.in_(ACCOUNT_KEYS))
            .values(account_id=account_id)
        )


def resolve_account_id(db: Session, account_id: uuid.UUID | None) -> uuid.UUID | None:
    """The given account, else the default one (None only while no account exists)."""
    return account_id or AccountRepository(db).default_id()
