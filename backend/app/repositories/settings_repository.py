from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import ApplicationSetting


def _scope(account_id: uuid.UUID | None):  # noqa: ANN202
    col = ApplicationSetting.account_id
    return col.is_(None) if account_id is None else col == account_id


class SettingsRepository:
    """Key/value settings. account_id=None is the global scope."""

    def __init__(self, db: Session):
        self.db = db

    def get(self, key: str, default: Any = None, *, account_id: uuid.UUID | None = None) -> Any:
        row = self.db.execute(
            select(ApplicationSetting.setting_value)
            .where(ApplicationSetting.setting_key == key, _scope(account_id))
        ).first()
        return default if row is None or row[0] is None else row[0]

    def all(self, *, account_id: uuid.UUID | None = None) -> dict[str, Any]:
        rows = self.db.execute(
            select(ApplicationSetting.setting_key, ApplicationSetting.setting_value).where(_scope(account_id))
        ).all()
        return {k: v for k, v in rows}

    def set(self, key: str, value: Any, *, account_id: uuid.UUID | None = None) -> None:
        stmt = insert(ApplicationSetting).values(setting_key=key, setting_value=value, account_id=account_id)
        stmt = stmt.on_conflict_do_update(
            index_elements=[ApplicationSetting.account_id, ApplicationSetting.setting_key],
            set_={"setting_value": stmt.excluded.setting_value, "updated_at": func.now()},
        )
        self.db.execute(stmt)
