from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import DailyUpdate, UpdateStatus


class UpdateRepository:
    def __init__(self, db: Session):
        self.db = db

    def get(self, update_id: uuid.UUID, *, for_update: bool = False) -> DailyUpdate | None:
        stmt = select(DailyUpdate).where(DailyUpdate.id == update_id)
        if for_update:
            stmt = stmt.with_for_update()
        return self.db.execute(stmt).scalar_one_or_none()

    def get_by_date(self, d: date) -> DailyUpdate | None:
        return self.db.execute(select(DailyUpdate).where(DailyUpdate.update_date == d)).scalar_one_or_none()

    def list(
        self, *, status: UpdateStatus | None = None, limit: int = 50, offset: int = 0
    ) -> tuple[list[DailyUpdate], int]:
        stmt = select(DailyUpdate)
        count = select(func.count()).select_from(DailyUpdate)
        if status:
            stmt = stmt.where(DailyUpdate.status == status)
            count = count.where(DailyUpdate.status == status)
        items = self.db.execute(
            stmt.order_by(DailyUpdate.update_date.desc()).limit(limit).offset(offset)
        ).scalars().all()
        return list(items), int(self.db.execute(count).scalar_one())

    def last_submitted(self) -> DailyUpdate | None:
        return self.db.execute(
            select(DailyUpdate)
            .where(DailyUpdate.status == UpdateStatus.submitted)
            .order_by(DailyUpdate.submitted_at.desc())
            .limit(1)
        ).scalar_one_or_none()

    def add(self, update: DailyUpdate) -> DailyUpdate:
        self.db.add(update)
        self.db.flush()
        return update

    def delete(self, update: DailyUpdate) -> None:
        self.db.delete(update)
