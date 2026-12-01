"""Typed access to runtime-editable settings (stored in application_settings, never secrets)."""
from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from sqlalchemy.orm import Session

from app.automation.mapping import DEFAULT_FIELD_MAPPING, DEFAULT_FORM_VALUES, FieldMapping, parse_mapping
from app.core.config import Settings, get_settings
from app.core.security import fingerprint
from app.repositories.account_repository import AccountRepository
from app.repositories.settings_repository import SettingsRepository
from app.utils.helpers import local_today
from app.utils.validators import validate_window, window_minutes

K_AUTOMATION_ENABLED = "automation_enabled"
K_AI_CONSENT = "ai_consent"
K_FIELD_MAPPING = "field_mapping"
K_MAPPING_VERIFIED = "field_mapping_verified"
K_DEFAULT_FORM_VALUES = "default_form_values"
K_START_WINDOW = "tracker_start_window"
K_END_WINDOW = "tracker_end_window"
K_MIN_MINUTES = "tracker_min_work_minutes"
K_WORK_DAYS = "tracker_work_days"
K_SKIP_DATES = "tracker_skip_dates"
K_FALLBACK_TEXT = "fallback_update_text"
K_SATURDAY_WEEKS = "tracker_saturday_weeks"   # which Saturdays of the month are working (1..5)
K_DAY_OVERRIDES = "tracker_day_overrides"     # {"YYYY-MM-DD": {"start": bool, "end": bool}}
K_UPDATE_POOL = "update_pool"                 # your own update texts; one is picked at random per day
K_BREAK_ENABLED = "tracker_break_enabled"     # pause the tracker for a daily break (API mode)
K_BREAK_WINDOW = "tracker_break_window"       # the break starts at a random moment in this window
K_BREAK_MINUTES = "tracker_break_minutes"     # how long the tracker stays paused
# written by the scheduler / automation (read-only for the API)
K_SCHEDULER_STATE = "scheduler_state"
K_TRACKER_PLAN = "tracker_plan"
K_TRACKER_STATE = "tracker_state"
K_SHIFTTRACK_MODE = "shifttrack_mode"          # "api" | "browser"; overrides SHIFTTRACK_MODE from .env
K_API_VERIFIED = "api_verified"  # account fingerprint of the last successful API-mode tracker read
K_PROJECTS = "shifttrack_projects"  # projects synced from ShiftTrack: {synced_at, projects: [...]}

# Settings that belong to one ShiftTrack account; everything else is global (mode, AI consent,
# browser field mapping). Keep in sync with migrations/versions/0002_accounts.py.
ACCOUNT_KEYS = {
    K_AUTOMATION_ENABLED,
    K_BREAK_ENABLED,
    K_BREAK_WINDOW,
    K_BREAK_MINUTES,
    K_DEFAULT_FORM_VALUES,
    K_START_WINDOW,
    K_END_WINDOW,
    K_MIN_MINUTES,
    K_WORK_DAYS,
    K_SKIP_DATES,
    K_FALLBACK_TEXT,
    K_SATURDAY_WEEKS,
    K_DAY_OVERRIDES,
    K_UPDATE_POOL,
    K_SCHEDULER_STATE,
    K_TRACKER_PLAN,
    K_TRACKER_STATE,
    K_API_VERIFIED,
    K_PROJECTS,
}

EDITABLE_KEYS = {
    K_AUTOMATION_ENABLED,
    K_BREAK_ENABLED,
    K_BREAK_WINDOW,
    K_BREAK_MINUTES,
    K_AI_CONSENT,
    K_FIELD_MAPPING,
    K_MAPPING_VERIFIED,
    K_DEFAULT_FORM_VALUES,
    K_START_WINDOW,
    K_END_WINDOW,
    K_MIN_MINUTES,
    K_WORK_DAYS,
    K_SKIP_DATES,
    K_FALLBACK_TEXT,
    K_SATURDAY_WEEKS,
    K_DAY_OVERRIDES,
    K_UPDATE_POOL,
    K_SHIFTTRACK_MODE,
}

DEFAULT_WORK_DAYS = [1, 2, 3, 4, 5]  # ISO weekdays, Monday = 1
DEFAULT_SATURDAY_WEEKS = [2, 4]     # 2nd and 4th Saturday of the month are working days
BREAK_MINUTES_RANGE = (25, 60)      # a break of 25 min or more counts as "break taken"
BREAK_CREDIT_MINUTES = 30           # with a break, 8h tracked is enough (default 8h30m - 30m)
BREAK_TAKEN_STATUSES = {"on_break", "done"}


class _ScopedRepo:
    """Routes each key to the account scope (ACCOUNT_KEYS) or the global scope."""

    def __init__(self, repo: SettingsRepository, account_id: uuid.UUID | None):
        self._repo, self.account_id = repo, account_id

    def _scope(self, key: str) -> uuid.UUID | None:
        return self.account_id if key in ACCOUNT_KEYS else None

    def get(self, key: str, default: Any = None) -> Any:
        return self._repo.get(key, default, account_id=self._scope(key))

    def set(self, key: str, value: Any) -> None:
        self._repo.set(key, value, account_id=self._scope(key))


class SettingsService:
    """Settings for one ShiftTrack account (default account when account_id is None) + global ones."""

    def __init__(self, db: Session, settings: Settings | None = None, *, account_id: uuid.UUID | None = None):
        self.db = db
        self.cfg = settings or get_settings()
        self.accounts = AccountRepository(db)
        self.account_id = account_id or self.accounts.default_id()
        self.repo = _ScopedRepo(SettingsRepository(db), self.account_id)

    def _account_username(self) -> str:
        acc = self.accounts.get(self.account_id) if self.account_id else None
        return acc.username if acc else ""

    # ------------------------------------------------------------------ getters
    def automation_enabled(self) -> bool:
        """Master switch for the daily tracker automation (start + end). Off until the user enables it."""
        return bool(self.repo.get(K_AUTOMATION_ENABLED, False))

    def ai_consent(self) -> bool:
        return bool(self.repo.get(K_AI_CONSENT, False))

    def ai_active(self) -> bool:
        """AI is used only when enabled in .env AND the user granted consent in the dashboard."""
        return self.cfg.ai_enabled and self.ai_consent()

    def mapping_raw(self) -> dict:
        raw = self.repo.get(K_FIELD_MAPPING)
        # Mappings saved before the tracker flow was verified (version 1) are replaced by the defaults.
        if not raw or raw.get("version", 1) < DEFAULT_FIELD_MAPPING["version"]:
            return DEFAULT_FIELD_MAPPING
        return raw

    def mapping(self) -> FieldMapping:
        return parse_mapping(self.mapping_raw())

    def mapping_verified(self) -> bool:
        return bool(self.repo.get(K_MAPPING_VERIFIED, False))

    def default_form_values(self) -> dict[str, Any]:
        return {**DEFAULT_FORM_VALUES, **(self.repo.get(K_DEFAULT_FORM_VALUES) or {})}

    def projects_catalog(self) -> dict:
        """The account's ShiftTrack projects from the last sync: {synced_at, projects: [{id, name, ...}]}."""
        return dict(self.repo.get(K_PROJECTS) or {})

    def default_project(self) -> dict | None:
        """The synced project the automation starts on, or None (not synced / no match / ambiguous)."""
        projects = [p for p in self.projects_catalog().get("projects", []) if p.get("can_start_from_web", True)]
        vals = self.default_form_values()
        pid, name = str(vals.get("project_id") or ""), str(vals.get("project") or "").strip().lower()
        if pid:
            hit = next((p for p in projects if p["id"] == pid), None)
            if hit and (not name or name in hit["name"].lower()):
                return hit
        if name:
            hits = sorted((p for p in projects if p["id"] == name or name in p["name"].lower()),
                          key=lambda p: p["name"].lower() != name)
            return hits[0] if hits else None
        return projects[0] if len(projects) == 1 else None

    def api_verified(self) -> bool:
        """API mode is verified once login + tracker status worked for this account."""
        user = self._account_username()
        return bool(user) and self.repo.get(K_API_VERIFIED) == fingerprint(user)

    def shifttrack_mode(self) -> str:
        """How jobs talk to ShiftTrack: chosen in the dashboard, else SHIFTTRACK_MODE from .env."""
        v = self.repo.get(K_SHIFTTRACK_MODE)
        return v if v in ("api", "browser") else self.cfg.shifttrack_mode

    def api_mode(self) -> bool:
        return self.shifttrack_mode() == "api"

    def backend_verified(self) -> bool:
        """The check that gates submissions: API contract in api mode, field mapping in browser mode."""
        return self.api_verified() if self.api_mode() else self.mapping_verified()

    def auto_submit_effective(self) -> bool:
        """Automatic submission needs AUTO_SUBMIT=true in .env AND a verified backend (see backend_verified)."""
        return self.cfg.auto_submit and self.backend_verified()

    def start_window(self) -> str:
        return self.repo.get(K_START_WINDOW) or self.cfg.tracker_start_window

    def end_window(self) -> str:
        return self.repo.get(K_END_WINDOW) or self.cfg.tracker_end_window

    def min_work_minutes(self) -> int:
        v = self.repo.get(K_MIN_MINUTES)
        return int(v) if v is not None else self.cfg.tracker_min_work_minutes

    def break_setting(self) -> bool:
        """The dashboard switch for the daily break, as saved."""
        return bool(self.repo.get(K_BREAK_ENABLED, False))

    def break_enabled(self) -> bool:
        """Break automation is active: switched on, and in API mode (only the API can pause the tracker)."""
        return self.break_setting() and self.api_mode()

    def break_window(self) -> str:
        return self.repo.get(K_BREAK_WINDOW) or self.cfg.tracker_break_window

    def break_minutes(self) -> int:
        v = self.repo.get(K_BREAK_MINUTES)
        return int(v) if v is not None else self.cfg.tracker_break_minutes

    def break_taken_today(self, today: date) -> bool:
        plan = self.tracker_plan()
        return plan.get("date") == today.isoformat() and plan.get("break_status") in BREAK_TAKEN_STATUSES

    def required_work_minutes(self, today: date | None = None) -> int:
        """Tracked time needed before the session may end today.

        No break: the configured minimum (default 8h30m). With break automation on and today's break
        taken (25-60 min, not tracked by ShiftTrack): 30 minutes less, i.e. 8h by default.
        """
        base = self.min_work_minutes()
        if self.break_enabled() and self.break_taken_today(today or local_today()):
            return max(0, base - BREAK_CREDIT_MINUTES)
        return base

    def work_days(self) -> list[int]:
        return list(self.repo.get(K_WORK_DAYS) or DEFAULT_WORK_DAYS)

    def skip_dates(self) -> list[str]:
        return list(self.repo.get(K_SKIP_DATES) or [])

    def fallback_update_text(self) -> str:
        return str(self.repo.get(K_FALLBACK_TEXT) or "")

    def saturday_weeks(self) -> list[int]:
        v = self.repo.get(K_SATURDAY_WEEKS)
        return list(DEFAULT_SATURDAY_WEEKS if v is None else v)

    def day_overrides(self) -> dict[str, dict]:
        return dict(self.repo.get(K_DAY_OVERRIDES) or {})

    def default_working(self, d: date) -> bool:
        """The standing rule: work days (Mon-Fri) + the configured Saturdays of the month."""
        if d.isoweekday() == 6 and 6 not in self.work_days():
            return ((d.day - 1) // 7 + 1) in self.saturday_weeks()
        return d.isoweekday() in self.work_days()

    def day_plan(self, d: date, *, overrides: dict | None = None) -> dict:
        """What the automation does on a date: {"start": bool, "end": bool, "source": ...}."""
        ov = (self.day_overrides() if overrides is None else overrides).get(d.isoformat())
        if ov is not None:
            return {"start": bool(ov.get("start")), "end": bool(ov.get("end")), "source": "override"}
        if d.isoformat() in self.skip_dates():
            return {"start": False, "end": False, "source": "skipped"}
        on = self.default_working(d)
        return {"start": on, "end": on, "source": "default"}

    def update_pool(self) -> list[str]:
        return list(self.repo.get(K_UPDATE_POOL) or [])

    def is_workday(self, d: date) -> bool:
        p = self.day_plan(d)
        return p["start"] or p["end"]

    def set_day_override(self, d: date, start: bool | None, end: bool | None) -> None:
        """start/end None -> remove the override (back to the standing rule)."""
        ov = self.day_overrides()
        if start is None and end is None:
            ov.pop(d.isoformat(), None)
        else:
            base = self.day_plan(d, overrides=ov)  # merge with what the day currently does
            ov[d.isoformat()] = {"start": base["start"] if start is None else start,
                                 "end": base["end"] if end is None else end}
        self.repo.set(K_DAY_OVERRIDES, ov)

    def scheduler_state(self) -> dict:
        return self.repo.get(K_SCHEDULER_STATE) or {}

    def tracker_plan(self) -> dict:
        return self.repo.get(K_TRACKER_PLAN) or {}

    def tracker_state(self) -> dict:
        return self.repo.get(K_TRACKER_STATE) or {}

    # ------------------------------------------------------------------ setters
    def update(self, changes: dict[str, Any]) -> None:
        unknown = set(changes) - EDITABLE_KEYS
        if unknown:
            raise ValueError(f"Unknown or read-only settings: {', '.join(sorted(unknown))}")
        for k in (K_START_WINDOW, K_END_WINDOW):
            if k in changes:
                changes[k] = validate_window(str(changes[k]))
        if K_MIN_MINUTES in changes:
            v = int(changes[K_MIN_MINUTES])
            if not 0 <= v <= 16 * 60:
                raise ValueError("Minimum work time must be between 0 and 960 minutes")
            changes[K_MIN_MINUTES] = v
        if K_BREAK_WINDOW in changes:
            changes[K_BREAK_WINDOW] = validate_window(str(changes[K_BREAK_WINDOW]))
        if K_BREAK_MINUTES in changes:
            v = int(changes[K_BREAK_MINUTES])
            lo, hi = BREAK_MINUTES_RANGE
            if not lo <= v <= hi:
                raise ValueError(f"Break length must be between {lo} and {hi} minutes")
            changes[K_BREAK_MINUTES] = v
        if K_BREAK_ENABLED in changes:
            changes[K_BREAK_ENABLED] = bool(changes[K_BREAK_ENABLED])
        self._check_break_fits(changes)
        if K_WORK_DAYS in changes:
            days = sorted({int(d) for d in changes[K_WORK_DAYS]})
            if any(d < 1 or d > 7 for d in days):
                raise ValueError("Work days are ISO weekdays 1 (Mon) .. 7 (Sun)")
            changes[K_WORK_DAYS] = days
        if K_UPDATE_POOL in changes:
            # Collapse spaces inside each line but keep line breaks, so bullet-point updates survive.
            items = ["\n".join(ln for ln in (" ".join(raw.split()) for raw in str(x).splitlines()) if ln)
                     for x in changes[K_UPDATE_POOL]]
            items = list(dict.fromkeys(x for x in items if x))  # drop blanks and duplicates, keep order
            short = [i + 1 for i, x in enumerate(items) if len(x) < 50]
            if short:
                raise ValueError(f"Every update needs at least 50 characters (too short: #{', #'.join(map(str, short))})")
            if len(items) > 300 or any(len(x) > 2000 for x in items):
                raise ValueError("At most 300 updates of up to 2000 characters each")
            changes[K_UPDATE_POOL] = items
        if K_SHIFTTRACK_MODE in changes and changes[K_SHIFTTRACK_MODE] not in ("api", "browser"):
            raise ValueError("shifttrack_mode must be 'api' or 'browser'")
        if K_SATURDAY_WEEKS in changes:
            weeks = sorted({int(w) for w in changes[K_SATURDAY_WEEKS]})
            if any(w < 1 or w > 5 for w in weeks):
                raise ValueError("Saturday weeks are 1..5")
            changes[K_SATURDAY_WEEKS] = weeks
        if K_DAY_OVERRIDES in changes:
            changes[K_DAY_OVERRIDES] = {date.fromisoformat(k).isoformat(): {"start": bool(v.get("start")), "end": bool(v.get("end"))}
                                        for k, v in dict(changes[K_DAY_OVERRIDES]).items()}
        if K_SKIP_DATES in changes:
            changes[K_SKIP_DATES] = sorted({date.fromisoformat(str(d)).isoformat() for d in changes[K_SKIP_DATES]})
        if K_FALLBACK_TEXT in changes:
            txt = str(changes[K_FALLBACK_TEXT]).strip()
            if txt and len(txt) < 50:
                raise ValueError("The fallback update text must be at least 50 characters (ShiftTrack minimum)")
            changes[K_FALLBACK_TEXT] = txt[:2000]
        if K_FIELD_MAPPING in changes:
            parse_mapping(changes[K_FIELD_MAPPING])  # raises on invalid
            if K_MAPPING_VERIFIED not in changes and changes[K_FIELD_MAPPING] != self.mapping_raw():
                changes[K_MAPPING_VERIFIED] = False  # any mapping change requires re-verification
        if K_DEFAULT_FORM_VALUES in changes:
            vals = changes[K_DEFAULT_FORM_VALUES]
            if not isinstance(vals, dict) or not all(isinstance(v, (str, int, float)) for v in vals.values()):
                raise ValueError("default_form_values must be an object of string/number values")
            changes[K_DEFAULT_FORM_VALUES] = {str(k): str(v) for k, v in vals.items()}
        for k, v in changes.items():
            self.repo.set(k, v)

    def _check_break_fits(self, changes: dict[str, Any]) -> None:
        """With the break on, it must start after the start window and end before the end window."""
        get = lambda k, cur: changes[k] if k in changes else cur()  # noqa: E731
        if not get(K_BREAK_ENABLED, self.break_setting):
            return
        start_end = window_minutes(get(K_START_WINDOW, self.start_window))[1]
        end_start = window_minutes(get(K_END_WINDOW, self.end_window))[0]
        b_start, b_end = window_minutes(get(K_BREAK_WINDOW, self.break_window))
        minutes = int(get(K_BREAK_MINUTES, self.break_minutes))
        if b_start <= start_end:
            raise ValueError("The break window must start after the tracker start window")
        if b_end + minutes > end_start:
            raise ValueError("The break (window end + break length) must be over before the end window starts")

    def set_scheduler_state(self, state: dict) -> None:
        self.repo.set(K_SCHEDULER_STATE, state)

    def set_tracker_plan(self, plan: dict) -> None:
        self.repo.set(K_TRACKER_PLAN, plan)

    def set_tracker_state(self, state: dict) -> None:
        self.repo.set(K_TRACKER_STATE, state)

    def set_api_verified(self) -> None:
        user = self._account_username()
        if user and not self.api_verified():
            self.repo.set(K_API_VERIFIED, fingerprint(user))

    def clear_api_verified(self) -> None:
        self.repo.set(K_API_VERIFIED, None)

    def set_projects_catalog(self, projects: list[dict], synced_at: str) -> None:
        """Store a fresh project list. With exactly one startable project and none chosen yet, it becomes the default."""
        self.repo.set(K_PROJECTS, {"synced_at": synced_at, "projects": projects})
        startable = [p for p in projects if p.get("can_start_from_web", True)]
        vals = self.default_form_values()
        if len(startable) == 1 and not vals.get("project") and not vals.get("project_id"):
            only = startable[0]
            billing = str(vals.get("billing_type") or "Non-Billable") if only.get("can_billable") else "Non-Billable"
            try:
                self.set_default_project(only["id"], billing_type=billing, reason=str(vals.get("non_billable_reason") or ""))
            except ValueError:
                pass  # needs a choice from the user (e.g. a Non-Billable reason); the dashboard asks for it

    def set_default_project(self, project_id: str, *, billing_type: str, reason: str = "") -> dict:
        """Make a synced project the one the automation starts on, validated like ShiftTrack's start form."""
        p = next((x for x in self.projects_catalog().get("projects", []) if x["id"] == project_id), None)
        if p is None:
            raise ValueError("Unknown project: sync the account's projects first")
        if not p.get("can_start_from_web", True):
            raise ValueError(f"'{p['name']}' can't be started from the web tracker")
        if billing_type not in ("Billable", "Non-Billable"):
            raise ValueError("billing_type must be 'Billable' or 'Non-Billable'")
        if billing_type == "Billable" and not p.get("can_billable"):
            raise ValueError(f"'Billable' is not allowed for project '{p['name']}'")
        reason = reason.strip()
        if billing_type == "Non-Billable" and p.get("can_billable") and not reason:
            raise ValueError(f"ShiftTrack requires a 'Reason for Non-Billable' for '{p['name']}'")
        stored = dict(self.repo.get(K_DEFAULT_FORM_VALUES) or {})
        stored.update({"project": p["name"], "project_id": p["id"], "billing_type": billing_type,
                       "non_billable_reason": reason if billing_type == "Non-Billable" else ""})
        self.repo.set(K_DEFAULT_FORM_VALUES, stored)
        return p
