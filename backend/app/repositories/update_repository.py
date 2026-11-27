from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import DailyUpdate, UpdateStatus


class UpdateRepository:
    """Daily updates of one ShiftTrack account (account_id None = rows from before any account existed)."""

    def __init__(self, db: Session, account_id: uuid.UUID | None = None):
        self.db = db
        self.account_id = account_id

    @property
    def scope(self):  # noqa: ANN201
        col = DailyUpdate.account_id
        return col.is_(None) if self.account_id is None else col == self.account_id

    def get(self, update_id: uuid.UUID, *, for_update: bool = False) -> DailyUpdate | None:
        stmt = select(DailyUpdate).where(DailyUpdate.id == update_id, self.scope)
        if for_update:
            stmt = stmt.with_for_update()
        return self.db.execute(stmt).scalar_one_or_none()

    def get_by_date(self, d: date) -> DailyUpdate | None:
        return self.db.execute(select(DailyUpdate).where(DailyUpdate.update_date == d, self.scope)).scalar_one_or_none()

    def list(
        self, *, status: UpdateStatus | None = None, limit: int = 50, offset: int = 0
    ) -> tuple[list[DailyUpdate], int]:
        stmt = select(DailyUpdate).where(self.scope)
        count = select(func.count()).select_from(DailyUpdate).where(self.scope)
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
            .where(DailyUpdate.status == UpdateStatus.submitted, self.scope)
            .order_by(DailyUpdate.submitted_at.desc())
            .limit(1)
        ).scalar_one_or_none()

    def add(self, update: DailyUpdate) -> DailyUpdate:
        update.account_id = self.account_id
        self.db.add(update)
        self.db.flush()
        return update

    def delete(self, update: DailyUpdate) -> None:
        self.db.delete(update)
