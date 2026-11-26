from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import ApplicationSetting


class SettingsRepository:
    def __init__(self, db: Session):
        self.db = db

    def get(self, key: str, default: Any = None) -> Any:
        row = self.db.execute(
            select(ApplicationSetting.setting_value).where(ApplicationSetting.setting_key == key)
        ).first()
        return default if row is None or row[0] is None else row[0]

    def all(self) -> dict[str, Any]:
        rows = self.db.execute(select(ApplicationSetting.setting_key, ApplicationSetting.setting_value)).all()
        return {k: v for k, v in rows}

    def set(self, key: str, value: Any) -> None:
        stmt = insert(ApplicationSetting).values(setting_key=key, setting_value=value)
        stmt = stmt.on_conflict_do_update(
            index_elements=[ApplicationSetting.setting_key],
            set_={"setting_value": stmt.excluded.setting_value, "updated_at": func.now()},
        )
        self.db.execute(stmt)
