"""Daily update CRUD, generation and approval rules."""
from __future__ import annotations

import random
import uuid
from datetime import date

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.models import LOCKED_STATUSES, DailyUpdate, UpdateStatus
from app.repositories.update_repository import UpdateRepository
from app.services.automation_service_errors import ConflictError
from app.services.settings_service import SettingsService
from app.services.update_generator import GeneratedUpdate, UpdateGenerator
from app.utils.helpers import utcnow

NOTE_FIELDS = ("yesterday_work", "today_plan", "blockers")


class UpdateService:
    def __init__(self, db: Session, cfg: Settings | None = None, *, account_id: uuid.UUID | None = None):
        self.db = db
        self.cfg = cfg or get_settings()
        self.settings = SettingsService(db, self.cfg, account_id=account_id)
        self.account_id = self.settings.account_id  # resolved (default account when None)
        self.repo = UpdateRepository(db, self.account_id)

    def generator(self) -> UpdateGenerator:
        return UpdateGenerator(self.cfg, ai_active=self.settings.ai_active())

    # ------------------------------------------------------------------ CRUD
    def create(self, *, update_date: date, yesterday_work: str, today_plan: str, blockers: str,
               final_content: str | None, form_values: dict) -> DailyUpdate:
        if self.repo.get_by_date(update_date):
            raise ConflictError(f"An update for {update_date.isoformat()} already exists. Edit it instead.")
        upd = DailyUpdate(
            update_date=update_date,
            yesterday_work=yesterday_work,
            today_plan=today_plan,
            blockers=blockers,
            final_content=final_content,
            form_values=form_values,
            status=UpdateStatus.draft,
        )
        try:
            self.repo.add(upd)
            self.db.commit()
        except IntegrityError as exc:  # concurrent create for the same date
            self.db.rollback()
            raise ConflictError(f"An update for {update_date.isoformat()} already exists.") from exc
        return upd

    def get(self, update_id: uuid.UUID) -> DailyUpdate:
        upd = self.repo.get(update_id)
        if upd is None:
            raise LookupError("Update not found")
        return upd

    def update(self, update_id: uuid.UUID, changes: dict) -> DailyUpdate:
        upd = self.repo.get(update_id, for_update=True)
        if upd is None:
            raise LookupError("Update not found")
        if upd.status in LOCKED_STATUSES:
            raise ConflictError(f"Update is '{upd.status.value}' and can no longer be edited.")
        if "update_date" in changes and changes["update_date"] != upd.update_date:
            other = self.repo.get_by_date(changes["update_date"])
            if other and other.id != upd.id:
                raise ConflictError("Another update already exists for that date.")
        content_changed = False
        for k, v in changes.items():
            if getattr(upd, k) != v:
                setattr(upd, k, v)
                if k in ("final_content", "update_date", "form_values"):
                    content_changed = True
        # Approval covers exactly what was approved: any change to it revokes the approval.
        if content_changed and upd.status in (UpdateStatus.approved, UpdateStatus.pending_approval, UpdateStatus.failed):
            upd.status, upd.approved_at = UpdateStatus.draft, None
        self.db.commit()
        return upd

    def delete(self, update_id: uuid.UUID) -> None:
        upd = self.repo.get(update_id, for_update=True)
        if upd is None:
            raise LookupError("Update not found")
        if upd.status in LOCKED_STATUSES:
            raise ConflictError(f"Update is '{upd.status.value}' and cannot be deleted (kept for history).")
        self.repo.delete(upd)
        self.db.commit()

    # ------------------------------------------------------------------ generation / approval
    def generate_for(self, upd: DailyUpdate) -> GeneratedUpdate:
        if upd.status in LOCKED_STATUSES:
            raise ConflictError(f"Update is '{upd.status.value}' and can no longer be changed.")
        gen = self.generator().generate(upd.yesterday_work, upd.today_plan, upd.blockers)
        previous_generated = upd.generated_content
        upd.generated_content = gen.content
        # Only replace the final text if the user has not hand-edited it.
        final = (upd.final_content or "").strip()
        if not final or final == (previous_generated or "").strip():
            upd.final_content = gen.content
        if upd.status in (UpdateStatus.approved, UpdateStatus.failed):
            upd.status, upd.approved_at = UpdateStatus.draft, None
        return gen

    def approve(self, update_id: uuid.UUID) -> DailyUpdate:
        upd = self.repo.get(update_id, for_update=True)
        if upd is None:
            raise LookupError("Update not found")
        if upd.status in LOCKED_STATUSES:
            raise ConflictError(f"Update is '{upd.status.value}'.")
        content = (upd.final_content or "").strip()
        min_len = self.settings.mapping().content_min_length()
        if len(content) < max(min_len, 1):
            raise ConflictError(f"Final content must be at least {min_len} characters before approval.")
        upd.status, upd.approved_at = UpdateStatus.approved, utcnow()
        self.db.commit()
        return upd

    def revoke_approval(self, update_id: uuid.UUID) -> DailyUpdate:
        upd = self.repo.get(update_id, for_update=True)
        if upd is None:
            raise LookupError("Update not found")
        if upd.status != UpdateStatus.approved:
            raise ConflictError("Update is not approved.")
        upd.status, upd.approved_at = UpdateStatus.pending_approval, None
        self.db.commit()
        return upd

    # ------------------------------------------------------------------ update pool
    POOL_SOURCE = "pool"
    NO_REPEAT_DAYS = 10

    def pick_from_pool(self, day: date) -> str | None:
        """A random text from your pool, avoiding the texts used on the most recent days."""
        pool = self.settings.update_pool()
        if not pool:
            return None
        recent = set(
            self.db.execute(
                select(DailyUpdate.final_content)
                .where(DailyUpdate.update_date != day, DailyUpdate.final_content.is_not(None), self.repo.scope)
                .order_by(DailyUpdate.update_date.desc())
                .limit(min(self.NO_REPEAT_DAYS, max(0, len(pool) - 1)))
            ).scalars()
        )
        candidates = [t for t in pool if t not in recent] or pool
        return random.SystemRandom().choice(candidates)

    def ensure_from_pool(self, day: date) -> DailyUpdate | None:
        """Create the day's update from the pool if there is none. Never overwrites your own text."""
        upd = self.repo.get_by_date(day)
        if upd is not None:
            return upd
        text = self.pick_from_pool(day)
        if text is None:
            return None
        return self.create(update_date=day, yesterday_work="", today_plan="", blockers="", final_content=text,
                           form_values={"source": self.POOL_SOURCE})

    def randomize(self, day: date) -> DailyUpdate:
        """Replace (or create) the day's text with a random pool entry - used by the calendar button."""
        text = self.pick_from_pool(day)
        if text is None:
            raise ConflictError("Your update list is empty. Add updates in Settings first.")
        upd = self.repo.get_by_date(day)
        if upd is None:
            return self.create(update_date=day, yesterday_work="", today_plan="", blockers="", final_content=text,
                               form_values={"source": self.POOL_SOURCE})
        return self.update(upd.id, {"final_content": text, "form_values": {**(upd.form_values or {}), "source": self.POOL_SOURCE}})
