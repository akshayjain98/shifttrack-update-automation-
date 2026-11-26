from __future__ import annotations

import uuid
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models import UpdateStatus

MAX_NOTES = 10_000


def _clean_form_values(v: dict | None) -> dict:
    if v is None:
        return {}
    if len(v) > 30:
        raise ValueError("too many form values")
    out = {}
    for k, val in v.items():
        if not isinstance(k, str) or not k.replace("_", "").isalnum() or len(k) > 50:
            raise ValueError(f"invalid form value key: {k!r}")
        if val is None:
            continue
        if not isinstance(val, (str, int, float, bool)):
            raise ValueError(f"form value '{k}' must be a scalar")
        out[k] = str(val)[:500]
    return out


class UpdateBase(BaseModel):
    yesterday_work: str = Field(default="", max_length=MAX_NOTES)
    today_plan: str = Field(default="", max_length=MAX_NOTES)
    blockers: str = Field(default="", max_length=MAX_NOTES)


class UpdateCreate(UpdateBase):
    update_date: date | None = None  # defaults to today in APP_TIMEZONE
    final_content: str | None = Field(default=None, max_length=MAX_NOTES)
    form_values: dict = Field(default_factory=dict)
    generate: bool = False

    @field_validator("form_values")
    @classmethod
    def _check_form_values(cls, v: dict | None) -> dict:
        return _clean_form_values(v)


class UpdateUpdate(BaseModel):
    update_date: date | None = None
    yesterday_work: str | None = Field(default=None, max_length=MAX_NOTES)
    today_plan: str | None = Field(default=None, max_length=MAX_NOTES)
    blockers: str | None = Field(default=None, max_length=MAX_NOTES)
    final_content: str | None = Field(default=None, max_length=MAX_NOTES)
    form_values: dict | None = None

    @field_validator("form_values")
    @classmethod
    def _check_form_values(cls, v: dict | None) -> dict | None:
        return None if v is None else _clean_form_values(v)


class UpdateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    update_date: date
    yesterday_work: str
    today_plan: str
    blockers: str
    generated_content: str | None
    final_content: str | None
    form_values: dict
    status: UpdateStatus
    approved_at: datetime | None
    submitted_at: datetime | None
    created_at: datetime
    updated_at: datetime


class UpdateList(BaseModel):
    items: list[UpdateOut]
    total: int


class GenerateRequest(UpdateBase):
    update_id: uuid.UUID | None = None  # if set, stores the result on that update


class GenerateResponse(BaseModel):
    content: str
    method: str
    warnings: list[str]
    ai_used: bool
    update: UpdateOut | None = None


class VerifyRequest(BaseModel):
    submitted: bool
    note: str | None = Field(default=None, max_length=500)
