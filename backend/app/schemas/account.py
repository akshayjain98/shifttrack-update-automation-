from __future__ import annotations

from datetime import datetime

from typing import Literal

from pydantic import BaseModel, Field, field_validator


class AccountCreate(BaseModel):
    label: str = Field(min_length=1, max_length=80)
    username: str = Field(min_length=1, max_length=255)   # ShiftTrack email or employee id
    password: str = Field(min_length=1, max_length=256)
    is_active: bool = True

    @field_validator("label", "username")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("must not be blank")
        return v


class AccountUpdate(BaseModel):
    label: str | None = Field(default=None, min_length=1, max_length=80)
    username: str | None = Field(default=None, min_length=1, max_length=255)
    password: str | None = Field(default=None, min_length=1, max_length=256)  # write-only
    is_active: bool | None = None


class AccountToday(BaseModel):
    date: str | None = None
    start_at: str | None = None
    end_at: str | None = None
    start_status: str | None = None
    end_status: str | None = None


class ProjectOut(BaseModel):
    id: str
    name: str
    can_billable: bool              # Billable allowed (Non-Billable then needs a reason)
    can_start_from_web: bool = True  # False: ShiftTrack's web tracker doesn't offer it


class DefaultProjectOut(BaseModel):
    project_id: str | None = None   # None: not one of the synced projects
    project: str = ""               # the stored name ("contains" match)
    billing_type: str = "Non-Billable"
    non_billable_reason: str = ""


class AccountProjects(BaseModel):
    synced_at: str | None = None
    projects: list[ProjectOut] = []
    default: DefaultProjectOut = DefaultProjectOut()


class DefaultProjectIn(BaseModel):
    project_id: str = Field(min_length=1, max_length=100)
    billing_type: Literal["Billable", "Non-Billable"] = "Non-Billable"
    non_billable_reason: str = Field(default="", max_length=500)


class AccountOut(BaseModel):
    """Never contains the password."""

    id: str
    label: str
    username_hint: str
    is_active: bool
    is_default: bool
    automation_enabled: bool
    api_verified: bool
    busy: bool = False
    today: AccountToday = AccountToday()
    projects: AccountProjects = AccountProjects()
    created_at: datetime
