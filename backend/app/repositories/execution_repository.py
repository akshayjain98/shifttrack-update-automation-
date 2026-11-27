from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AutomationExecution, ExecutionStatus, ExecutionType


class ExecutionRepository:
    """Executions of one ShiftTrack account. all_accounts=True reads across every account (recovery)."""

    def __init__(self, db: Session, account_id: uuid.UUID | None = None, *, all_accounts: bool = False):
        self.db = db
        self.account_id = account_id
        self.all_accounts = all_accounts

    def _scoped(self, stmt):  # noqa: ANN001, ANN202
        if self.all_accounts:
            return stmt
        col = AutomationExecution.account_id
        return stmt.where(col.is_(None) if self.account_id is None else col == self.account_id)

    def create(
        self,
        execution_type: ExecutionType,
        *,
        daily_update_id: uuid.UUID | None = None,
        trigger: str = "manual",
    ) -> AutomationExecution:
        ex = AutomationExecution(
            account_id=self.account_id,
            execution_type=execution_type,
            execution_status=ExecutionStatus.running,
            daily_update_id=daily_update_id,
            trigger=trigger,
            started_at=datetime.now(timezone.utc),
            details={"steps": []},
        )
        self.db.add(ex)
        self.db.flush()
        return ex

    def get(self, execution_id: uuid.UUID) -> AutomationExecution | None:
        ex = self.db.get(AutomationExecution, execution_id)
        if ex is None or self.all_accounts or ex.account_id == self.account_id:
            return ex
        return None

    def list(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        daily_update_id: uuid.UUID | None = None,
        execution_type: ExecutionType | None = None,
        status: ExecutionStatus | None = None,
    ) -> tuple[list[AutomationExecution], int]:
        stmt = self._scoped(select(AutomationExecution))
        count = self._scoped(select(func.count()).select_from(AutomationExecution))
        conds = []
        if daily_update_id:
            conds.append(AutomationExecution.daily_update_id == daily_update_id)
        if execution_type:
            conds.append(AutomationExecution.execution_type == execution_type)
        if status:
            conds.append(AutomationExecution.execution_status == status)
        for c in conds:
            stmt, count = stmt.where(c), count.where(c)
        items = self.db.execute(
            stmt.order_by(AutomationExecution.started_at.desc()).limit(limit).offset(offset)
        ).scalars().all()
        return list(items), int(self.db.execute(count).scalar_one())

    def running(self) -> list[AutomationExecution]:
        return list(
            self.db.execute(
                self._scoped(select(AutomationExecution))
                .where(AutomationExecution.execution_status == ExecutionStatus.running)
            ).scalars()
        )

    def latest(self, *types: ExecutionType) -> AutomationExecution | None:
        stmt = self._scoped(select(AutomationExecution)).order_by(AutomationExecution.started_at.desc()).limit(1)
        if types:
            stmt = stmt.where(AutomationExecution.execution_type.in_(types))
        return self.db.execute(stmt).scalar_one_or_none()

    def latest_login_outcome(self) -> AutomationExecution | None:
        """Most recent finished execution that exercised the ShiftTrack login."""
        return self.db.execute(
            self._scoped(select(AutomationExecution))
            .where(AutomationExecution.execution_status != ExecutionStatus.running)
            .where(AutomationExecution.execution_status != ExecutionStatus.skipped)
            .order_by(AutomationExecution.started_at.desc())
            .limit(1)
        ).scalar_one_or_none()

    def stale_running(self, older_than: timedelta) -> list[AutomationExecution]:
        cutoff = datetime.now(timezone.utc) - older_than
        return list(
            self.db.execute(
                self._scoped(select(AutomationExecution))
                .where(AutomationExecution.execution_status == ExecutionStatus.running)
                .where(AutomationExecution.started_at < cutoff)
            ).scalars()
        )
