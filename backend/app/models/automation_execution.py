from __future__ import annotations

import enum
import uuid
from datetime import datetime

from sqlalchemy import DateTime, Enum, ForeignKey, Index, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class ExecutionType(str, enum.Enum):
    login = "login"
    inspect = "inspect"
    fill = "fill"            # fill the form + screenshot, never submits
    submit = "submit"
    run = "run"              # manual end-to-end pipeline
    scheduled = "scheduled"  # scheduler-triggered end-of-day pipeline (update + End Session)
    tracker_start = "tracker_start"  # start the ShiftTrack Time Tracker
    tracker_check = "tracker_check"  # read-only: live tracker state
    tracker_pause = "tracker_pause"  # pause the tracker for a break
    tracker_resume = "tracker_resume"  # resume after a break


class ExecutionStatus(str, enum.Enum):
    running = "running"
    success = "success"
    failed = "failed"
    uncertain = "uncertain"
    manual_intervention_required = "manual_intervention_required"
    skipped = "skipped"


class AutomationExecution(Base):
    __tablename__ = "automation_executions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("shifttrack_accounts.id", ondelete="CASCADE")
    )
    daily_update_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("daily_updates.id", ondelete="SET NULL")
    )
    execution_type: Mapped[ExecutionType] = mapped_column(
        Enum(ExecutionType, name="execution_type", native_enum=False, length=32), nullable=False
    )
    execution_status: Mapped[ExecutionStatus] = mapped_column(
        Enum(ExecutionStatus, name="execution_status", native_enum=False, length=40),
        nullable=False,
        default=ExecutionStatus.running,
    )
    trigger: Mapped[str] = mapped_column(String(32), nullable=False, default="manual")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_message: Mapped[str | None] = mapped_column(Text)
    screenshot_path: Mapped[str | None] = mapped_column(String(512))
    # Step log, inspection results, verification evidence (never credentials or cookies)
    details: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    daily_update = relationship("DailyUpdate", back_populates="executions")

    __table_args__ = (
        Index("ix_automation_executions_update", "daily_update_id"),
        Index("ix_automation_executions_started_at", "started_at"),
        Index("ix_automation_executions_status", "execution_status"),
        Index("ix_automation_executions_account_status", "account_id", "execution_status"),
    )
