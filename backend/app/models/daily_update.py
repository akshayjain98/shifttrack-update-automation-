from __future__ import annotations

import enum
import uuid
from datetime import date, datetime

from sqlalchemy import Date, DateTime, Enum, ForeignKey, Index, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class UpdateStatus(str, enum.Enum):
    draft = "draft"                          # notes entered / being edited
    pending_approval = "pending_approval"    # content ready (and possibly previewed), waiting for the user
    approved = "approved"                    # user approved the exact final_content
    submitting = "submitting"                # a browser submission is in progress
    submitted = "submitted"                  # submission verified on ShiftTrack
    failed = "failed"                        # submission definitively failed; may retry
    needs_verification = "needs_verification"  # outcome uncertain - must be checked manually before any retry


LOCKED_STATUSES = {UpdateStatus.submitting, UpdateStatus.submitted, UpdateStatus.needs_verification}


class DailyUpdate(Base):
    __tablename__ = "daily_updates"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # NULL only before the first ShiftTrack account exists (adopted when it is created).
    account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("shifttrack_accounts.id", ondelete="CASCADE")
    )
    update_date: Mapped[date] = mapped_column(Date, nullable=False)
    yesterday_work: Mapped[str] = mapped_column(Text, nullable=False, default="")
    today_plan: Mapped[str] = mapped_column(Text, nullable=False, default="")
    blockers: Mapped[str] = mapped_column(Text, nullable=False, default="")
    generated_content: Mapped[str | None] = mapped_column(Text)
    final_content: Mapped[str | None] = mapped_column(Text)
    # Extra ShiftTrack form values for this update (e.g. hours, project, work type)
    form_values: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    status: Mapped[UpdateStatus] = mapped_column(
        Enum(UpdateStatus, name="update_status", native_enum=False, length=32),
        nullable=False,
        default=UpdateStatus.draft,
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    executions = relationship("AutomationExecution", back_populates="daily_update", passive_deletes=True)

    __table_args__ = (
        # One update per account per day: the first line of defence against duplicate submissions.
        Index("uq_daily_updates_account_date", "account_id", "update_date", unique=True,
              postgresql_nulls_not_distinct=True),
        Index("ix_daily_updates_status", "status"),
    )
