from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.models import ExecutionStatus, ExecutionType


class ExecutionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    daily_update_id: uuid.UUID | None
    execution_type: ExecutionType
    execution_status: ExecutionStatus
    trigger: str
    started_at: datetime
    completed_at: datetime | None
    error_message: str | None
    screenshot_path: str | None
    created_at: datetime


class ExecutionDetail(ExecutionOut):
    details: dict
    update_date: str | None = None
    update_summary: str | None = None


class ExecutionList(BaseModel):
    items: list[ExecutionDetail]
    total: int


class FillRequest(BaseModel):
    update_id: uuid.UUID


class JobStarted(BaseModel):
    execution_id: uuid.UUID
    status: ExecutionStatus
    message: str


class AutomationStatus(BaseModel):
    busy: bool
    running_execution: ExecutionOut | None
    shifttrack_configured: bool
    connection: str  # unknown | connected | auth_failed | manual_intervention_required
    connection_checked_at: datetime | None
    connection_message: str | None
    session_stored: bool
    auto_submit_env: bool
    auto_submit_effective: bool
    mapping_verified: bool
    shifttrack_mode: str = "api"   # api | browser
    api_verified: bool = False
    automation_enabled: bool
    workday_today: bool
    start_window: str
    end_window: str
    min_work_minutes: int          # required today (8h with today's break taken, else the configured minimum)
    base_min_work_minutes: int = 0  # the configured minimum without a break (default 8h30m)
    break_enabled: bool = False
    break_window: str = ""
    break_minutes: int = 0
    timezone: str
    tracker: dict          # last known live ShiftTrack tracker state
    plan: dict             # today's planned start / end
    next_scheduled_run: str | None
    scheduler_heartbeat: str | None
    scheduler_alive: bool


class SkipTodayRequest(BaseModel):
    skip: bool
