"""Month calendar: which days the tracker is started / ended, plus updates written in advance."""
from __future__ import annotations

import uuid

import calendar as pycal
import re
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_account, current_user
from app.core.config import get_settings
from app.core.database import get_db
from app.models import DailyUpdate
from app.repositories.update_repository import UpdateRepository
from app.services.settings_service import SettingsService
from app.utils.helpers import local_today

router = APIRouter(prefix="/calendar", tags=["calendar"], dependencies=[Depends(current_user)])


class DayOverride(BaseModel):
    start: bool | None = None
    end: bool | None = None
    reset: bool = False  # back to the standing rule


def _nth_saturday(d: date) -> int | None:
    return (d.day - 1) // 7 + 1 if d.isoweekday() == 6 else None


@router.get("")
def month(month: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}$"), db: Session = Depends(get_db), account_id: uuid.UUID | None = Depends(current_account)) -> dict:
    today = local_today()
    y, m = (int(month[:4]), int(month[5:])) if month else (today.year, today.month)
    if not 1 <= m <= 12:
        raise HTTPException(422, "Invalid month")
    s = SettingsService(db, account_id=account_id)
    overrides = s.day_overrides()
    first, last = date(y, m, 1), date(y, m, pycal.monthrange(y, m)[1])
    updates = {
        u.update_date: u
        for u in db.execute(
            select(DailyUpdate).where(DailyUpdate.update_date >= first, DailyUpdate.update_date <= last,
                                      UpdateRepository(db, s.account_id).scope)
        ).scalars()
    }
    days = []
    for n in range(1, last.day + 1):
        d = date(y, m, n)
        plan = s.day_plan(d, overrides=overrides)
        u = updates.get(d)
        days.append({
            "date": d.isoformat(),
            "weekday": d.isoweekday(),
            "nth_saturday": _nth_saturday(d),
            "default_working": s.default_working(d),
            **plan,
            "update": None if u is None else {
                "id": str(u.id), "status": u.status.value, "final_content": u.final_content or "",
                "length": len((u.final_content or "").strip()), "submitted_at": u.submitted_at,
                "auto": (u.form_values or {}).get("source") == "pool",
            },
        })
    return {
        "month": f"{y:04d}-{m:02d}",
        "today": today.isoformat(),
        "timezone": get_settings().app_timezone,
        "work_days": s.work_days(),
        "saturday_weeks": s.saturday_weeks(),
        "start_window": s.start_window(),
        "end_window": s.end_window(),
        "automation_enabled": s.automation_enabled(),
        "pool_size": len(s.update_pool()),
        "days": days,
    }


@router.put("/{day}")
def set_day(day: str, body: DayOverride, db: Session = Depends(get_db), account_id: uuid.UUID | None = Depends(current_account)) -> dict:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise HTTPException(422, "Date must be YYYY-MM-DD")
    d = date.fromisoformat(day)
    s = SettingsService(db, account_id=account_id)
    if body.reset:
        s.set_day_override(d, None, None)
        # also drop a legacy "skip date" for this day
        if d.isoformat() in s.skip_dates():
            s.update({"tracker_skip_dates": [x for x in s.skip_dates() if x != d.isoformat()]})
    else:
        s.set_day_override(d, body.start, body.end)
    db.commit()
    return {"date": d.isoformat(), **s.day_plan(d)}
