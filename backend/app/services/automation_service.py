"""Runs ShiftTrack jobs: execution records, cross-process locking, status transitions, screenshots.

Each job talks to ShiftTrack through a backend chosen by SHIFTTRACK_MODE: the direct JSON API
(default) or a Playwright browser. Jobs are synchronous and are executed in a worker thread by the
API or directly by the scheduler process.
"""
from __future__ import annotations

import logging
import sys
import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

from sqlalchemy.orm import Session

from app.automation.api_client import ShiftTrackApiClient, api_token_store
from app.automation.browser_manager import BrowserSession, open_browser
from app.automation.errors import (
    AuthenticationError,
    AutomationError,
    ConfigurationError,
    DuplicateSubmissionError,
    ManualInterventionRequired,
    MinimumTimeNotReached,
    TrackerNotRunning,
)
from app.automation.form_filler import UpdateData
from app.automation.session_manager import SessionManager
from app.core.config import Settings, get_settings
from app.core.database import (
    BrowserBusyError,
    account_lock,
    account_lock_held,
    browser_lock,
    browser_lock_held,
    db_session,
)
from app.models import (
    LOCKED_STATUSES,
    AutomationExecution,
    DailyUpdate,
    ExecutionStatus,
    ExecutionType,
    UpdateStatus,
)
from app.repositories.account_repository import AccountRepository, resolve_account_id
from app.repositories.execution_repository import ExecutionRepository
from app.repositories.update_repository import UpdateRepository
from app.services.automation_service_errors import ConflictError
from app.services.settings_service import SettingsService
from app.services.shifttrack_service import ApiBackend, BrowserBackend, ShiftTrackService
from app.services.update_service import UpdateService
from app.utils.helpers import local_today, sanitize_error, utcnow

log = logging.getLogger(__name__)

BROWSER_TYPES = {ExecutionType.login, ExecutionType.inspect, ExecutionType.fill, ExecutionType.submit}
STALE_AFTER = timedelta(minutes=15)


@dataclass
class JobContext:
    execution_id: uuid.UUID
    cfg: Settings
    steps: list[dict] = field(default_factory=list)
    screenshots: list[str] = field(default_factory=list)
    clicked_submit: bool = False
    login_ok: bool | None = None
    update_id: uuid.UUID | None = None
    account_id: uuid.UUID | None = None

    def step(self, msg: str) -> None:
        msg = sanitize_error(msg)
        log.info("[exec %s] %s", str(self.execution_id)[:8], msg)
        self.steps.append({"t": utcnow().isoformat(), "msg": msg})
        with db_session() as db:
            ex = db.get(AutomationExecution, self.execution_id)
            if ex is not None:
                ex.details = {**(ex.details or {}), "steps": list(self.steps)}
                db.commit()

    def screenshot(self, sess: BrowserSession, label: str) -> str:
        self.cfg.screenshots_dir.mkdir(parents=True, exist_ok=True)
        name = f"{self.execution_id}-{len(self.screenshots) + 1:02d}-{label}.png"
        path = self.cfg.screenshots_dir / name
        sess.page.screenshot(path=str(path), full_page=True)
        self.screenshots.append(name)
        return name


@dataclass
class JobResult:
    status: ExecutionStatus
    message: str | None = None
    details: dict = field(default_factory=dict)


class AutomationService:
    def __init__(self, cfg: Settings | None = None):
        self.cfg = cfg or get_settings()

    # ------------------------------------------------------------------ per-account helpers
    def _settings(self, db: Session, account_id: uuid.UUID | None) -> SettingsService:
        return SettingsService(db, self.cfg, account_id=account_id)

    def _ensure_idle(self, db: Session, account_id: uuid.UUID | None) -> None:
        """API mode: one job per account (accounts run in parallel). Browser mode: one job overall."""
        settings = self._settings(db, account_id)
        if not settings.api_mode():
            if account_id is not None and account_id != settings.accounts.default_id():
                raise ConflictError("Multiple accounts work in API mode only. Switch to API mode in Settings, "
                                    "or use the default account.")
            if browser_lock_held() or ExecutionRepository(db, all_accounts=True).running():
                raise ConflictError("Another automation job is already running. Wait for it to finish.")
            return
        if (account_id is not None and account_lock_held(account_id)) or browser_lock_held() \
                or ExecutionRepository(db, account_id).running():
            raise ConflictError("Another automation job is already running for this account. Wait for it to finish.")

    # ================================================================== begin (synchronous, in request)
    def begin(self, db: Session, ex_type: ExecutionType, *, update_id: uuid.UUID | None = None,
              trigger: str = "manual", account_id: uuid.UUID | None = None) -> AutomationExecution:
        account_id = resolve_account_id(db, account_id)
        self._ensure_idle(db, account_id)
        if ex_type in (ExecutionType.fill,) and update_id:
            upd = UpdateRepository(db, account_id).get(update_id)
            if upd is None:
                raise LookupError("Update not found")
            if not (upd.final_content or "").strip():
                raise ConflictError("The update has no final content yet. Generate or write it first.")
        ex = ExecutionRepository(db, account_id).create(ex_type, daily_update_id=update_id, trigger=trigger)
        db.commit()
        return ex

    def begin_submission(self, db: Session, update_id: uuid.UUID, *, trigger: str = "manual",
                         account_id: uuid.UUID | None = None) -> AutomationExecution:
        account_id = resolve_account_id(db, account_id)
        self._ensure_idle(db, account_id)
        upd = UpdateRepository(db, account_id).get(update_id, for_update=True)
        if upd is None:
            raise LookupError("Update not found")
        settings = self._settings(db, account_id)
        self._check_submittable(upd, settings, auto=False)
        previous = upd.status.value
        upd.status = UpdateStatus.submitting
        ex = ExecutionRepository(db, account_id).create(ExecutionType.submit, daily_update_id=upd.id, trigger=trigger)
        ex.details = {**ex.details, "previous_status": previous}
        db.commit()
        return ex

    def _check_submittable(self, upd: DailyUpdate, settings: SettingsService, *, auto: bool) -> None:
        if upd.status == UpdateStatus.submitted:
            raise ConflictError("This update was already submitted to ShiftTrack (duplicate submission blocked).")
        if upd.status == UpdateStatus.submitting:
            raise ConflictError("A submission for this update is already in progress.")
        if upd.status == UpdateStatus.needs_verification:
            raise ConflictError(
                "The previous submission outcome is uncertain. Check ShiftTrack and record the result "
                "(Verify) before retrying."
            )
        if auto:
            if not settings.auto_submit_effective():
                raise ConflictError("Automatic submission is disabled.")
        elif upd.status not in (UpdateStatus.approved, UpdateStatus.failed) or upd.approved_at is None:
            raise ConflictError("Approve the update before submitting it.")
        creds = settings.accounts.credentials(settings.account_id)
        if creds is None or not creds.configured:
            raise ConflictError("No ShiftTrack account is configured. Add one in Settings → Accounts.")
        if not settings.backend_verified():
            if settings.api_mode():
                raise ConflictError(
                    "The ShiftTrack API connection is not verified yet. Run 'Check tracker' (or 'Login') "
                    "once so the app can confirm it can read your tracker."
                )
            raise ConflictError(
                "The ShiftTrack field mapping is not verified yet. Run 'Inspect form' and 'Fill form', "
                "check the preview, then mark the mapping as verified in Settings."
            )
        if upd.update_date != local_today():
            raise ConflictError(
                f"This update is for {upd.update_date.isoformat()} but today is {local_today().isoformat()} "
                f"({self.cfg.app_timezone}). ShiftTrack records updates for the current day only."
            )
        content = (upd.final_content or "").strip()
        min_len = settings.mapping().content_min_length()
        if len(content) < max(min_len, 1):
            raise ConflictError(f"Final content must be at least {min_len} characters for ShiftTrack.")

    # ================================================================== run (worker thread / scheduler)
    def run_job(self, execution_id: uuid.UUID) -> None:
        with db_session() as db:
            ex = ExecutionRepository(db, all_accounts=True).get(execution_id)
            if ex is None:
                return
            ex_type, update_id, account_id = ex.execution_type, ex.daily_update_id, ex.account_id
            previous_status = (ex.details or {}).get("previous_status")

        ctx = JobContext(execution_id, self.cfg, update_id=update_id, account_id=account_id)
        try:
            if ex_type in (ExecutionType.run, ExecutionType.scheduled):
                result = self._pipeline(ctx)
            else:
                result = self._with_backend(ctx, lambda be: self._dispatch(ctx, be, ex_type, update_id))
        except BrowserBusyError as exc:
            result = JobResult(ExecutionStatus.failed, str(exc))
            if ex_type == ExecutionType.submit and update_id:
                self._set_update_status(ctx, update_id, UpdateStatus(previous_status or "approved"))
        except MinimumTimeNotReached as exc:
            # Nothing was sent. Put the update back to 'approved' so the retry can submit it.
            result = JobResult(ExecutionStatus.skipped, str(exc), {"retry_after_minutes": exc.minutes_remaining})
            if ctx.update_id:
                self._revert_submitting(ctx, ctx.update_id, UpdateStatus(previous_status or "approved"))
        except ManualInterventionRequired as exc:
            result = JobResult(ExecutionStatus.manual_intervention_required, str(exc))
            self._after_submit_error(ctx, ex_type, ctx.update_id, exc)
        except DuplicateSubmissionError as exc:
            result = JobResult(ExecutionStatus.failed, str(exc))
            if update_id:
                self._set_update_status(ctx, update_id, UpdateStatus.needs_verification)
        except Exception as exc:  # noqa: BLE001
            if not isinstance(exc, AutomationError):
                log.exception("Unexpected automation error")
            result = JobResult(ExecutionStatus.failed, f"{type(exc).__name__}: {exc}")
            self._after_submit_error(ctx, ex_type, ctx.update_id, exc)
        self._finish(ctx, result)

    def _revert_submitting(self, ctx: JobContext, update_id: uuid.UUID, status: UpdateStatus) -> None:
        with db_session() as db:
            upd = UpdateRepository(db, ctx.account_id).get(update_id)
            if upd is not None and upd.status == UpdateStatus.submitting:
                upd.status = status if status != UpdateStatus.submitting else UpdateStatus.approved
                upd.approved_at = upd.approved_at or utcnow()
                db.commit()

    def _after_submit_error(self, ctx: JobContext, ex_type: ExecutionType, update_id: uuid.UUID | None, exc: Exception) -> None:
        """An error during a submission: if submit was clicked, the outcome is unknown."""
        if not update_id:
            return
        with db_session() as db:
            upd = UpdateRepository(db, ctx.account_id).get(update_id)
            if upd is None or upd.status != UpdateStatus.submitting:
                return
            upd.status = UpdateStatus.needs_verification if ctx.clicked_submit else UpdateStatus.failed
            db.commit()

    def _with_backend(self, ctx: JobContext, fn):  # noqa: ANN001, ANN202
        """Run fn(backend) under a cross-process lock with the backend chosen by SHIFTTRACK_MODE.

        API mode locks only this account, so different accounts run in parallel. Browser mode is
        single-account (the default one) and keeps the global browser lock.
        """
        with db_session() as db:
            s = self._settings(db, ctx.account_id)
            mapping, defaults, api_mode = s.mapping(), s.default_form_values(), s.api_mode()
            creds = s.accounts.credentials(ctx.account_id)
            is_default = ctx.account_id is None or ctx.account_id == s.accounts.default_id()
        ctx.step(f"Mode: {'direct API' if api_mode else 'browser'}")
        if api_mode:
            with account_lock(ctx.account_id), ShiftTrackApiClient(self.cfg, ctx.step, creds) as client:
                return fn(ApiBackend(client, mapping, defaults))
        if not is_default:
            raise ConfigurationError("Multiple accounts work in API mode only; browser mode runs the default account.")
        with browser_lock(), open_browser(self.cfg, creds) as sess:
            backend = BrowserBackend(ShiftTrackService(self.cfg, mapping, ctx.step, creds), sess, ctx.screenshot, defaults)
            try:
                return fn(backend)
            except Exception:
                try:
                    ctx.screenshot(sess, "error")
                except Exception:  # noqa: BLE001
                    pass
                raise

    @staticmethod
    def _shot(ctx: JobContext, be, label: str) -> None:  # noqa: ANN001
        """Best-effort screenshot (browser mode only; API mode has nothing to capture)."""
        try:
            be.screenshot(label)
        except Exception:  # noqa: BLE001
            pass

    def _login(self, ctx: JobContext, be) -> None:  # noqa: ANN001
        try:
            be.login()
        except (AuthenticationError, ConfigurationError, ManualInterventionRequired):
            ctx.login_ok = False
            raise
        ctx.login_ok = True

    def _read_tracker(self, ctx: JobContext, be):  # noqa: ANN001, ANN202
        state = be.tracker_state()
        self._cache_tracker_state(ctx, state.as_dict())
        if be.kind == "api":
            with db_session() as db:
                self._settings(db, ctx.account_id).set_api_verified()
                db.commit()
        return state

    def _dispatch(self, ctx: JobContext, be, ex_type: ExecutionType, update_id: uuid.UUID | None) -> JobResult:  # noqa: ANN001
        if ex_type == ExecutionType.login:
            self._login(ctx, be)
            if be.kind == "api":
                self._read_tracker(ctx, be)  # proves the token works for the tracker API too
                self._sync_projects(ctx, be)
            self._shot(ctx, be, "logged-in")
            return JobResult(ExecutionStatus.success, None, be.landing())
        if ex_type == ExecutionType.inspect:
            self._login(ctx, be)
            inspection = be.inspect()
            if be.kind == "api":
                self._cache_tracker_state(ctx, inspection["tracker"])
                self._sync_projects(ctx, be)
                with db_session() as db:
                    self._settings(db, ctx.account_id).set_api_verified()
                    db.commit()
            msg = None if inspection.get("form_found") else "Form not found with the current mapping - see inspection results"
            return JobResult(ExecutionStatus.success, msg, {"inspection": inspection})
        if ex_type == ExecutionType.tracker_check:
            self._login(ctx, be)
            state = self._read_tracker(ctx, be)
            ctx.step(f"Tracker {state.status}: {state.tracked_minutes // 60}h {state.tracked_minutes % 60:02d}m tracked")
            return JobResult(ExecutionStatus.success, None, {"tracker": state.as_dict()})
        if ex_type == ExecutionType.tracker_start:
            self._login(ctx, be)
            state = self._read_tracker(ctx, be)
            if state.is_running:
                ctx.step(f"Tracker already running since {state.first_start_at} - nothing to do")
                return JobResult(ExecutionStatus.skipped, "The tracker is already running", {"tracker": state.as_dict()})
            after = be.start_tracker()
            self._cache_tracker_state(ctx, after)
            self._shot(ctx, be, "tracker-started")
            return JobResult(ExecutionStatus.success, None, {"tracker": after})
        if ex_type in (ExecutionType.tracker_pause, ExecutionType.tracker_resume):
            return self._toggle_break(ctx, be, pause=ex_type == ExecutionType.tracker_pause)
        if ex_type == ExecutionType.fill:
            assert update_id
            return self._fill_preview(ctx, be, update_id)
        if ex_type == ExecutionType.submit:
            assert update_id
            return self._submit(ctx, be, update_id)
        raise ValueError(f"Unsupported execution type {ex_type}")

    def _toggle_break(self, ctx: JobContext, be, *, pause: bool) -> JobResult:  # noqa: ANN001
        """Pause the tracker for a break, or resume it. Skipped (not failed) when there is nothing to do."""
        self._login(ctx, be)
        state = self._read_tracker(ctx, be)
        if not state.is_running:
            ctx.step(f"Tracker is not running (status {state.status}) - nothing to {'pause' if pause else 'resume'}")
            return JobResult(ExecutionStatus.skipped, f"The tracker is not running (status {state.status})",
                             {"tracker": state.as_dict()})
        if state.is_paused == pause:
            msg = "The tracker is already paused" if pause else "The tracker is not paused"
            ctx.step(msg + " - nothing to do")
            return JobResult(ExecutionStatus.skipped, msg, {"tracker": state.as_dict()})
        after = be.pause_tracker() if pause else be.resume_tracker()
        self._cache_tracker_state(ctx, after)
        return JobResult(ExecutionStatus.success, None, {"tracker": after})

    @staticmethod
    def _sync_projects(ctx: JobContext, be) -> None:  # noqa: ANN001
        """Best effort: a successful API login also refreshes the account's project list."""
        from app.services.project_sync import store_catalog

        try:
            store_catalog(ctx.account_id, be.client, ctx.cfg)
        except AutomationError as exc:
            ctx.step(f"Could not sync the project list: {exc}")

    def _tracker_guard(self, ctx: JobContext, be, *, enforce_minimum: bool) -> None:  # noqa: ANN001
        """Ending the session requires a running tracker and (for real submissions) the minimum work time."""
        if not be.has_tracker:
            return
        state = self._read_tracker(ctx, be)
        h, m = divmod(state.tracked_minutes, 60)
        if not state.is_running:
            raise TrackerNotRunning(f"The ShiftTrack tracker is not running (status {state.status}); there is no session to end")
        with db_session() as db:
            need = self._settings(db, ctx.account_id).required_work_minutes()
        if enforce_minimum and state.tracked_minutes < need:
            remaining = need - state.tracked_minutes
            raise MinimumTimeNotReached(
                f"Only {h}h {m:02d}m tracked; at least {need // 60}h {need % 60:02d}m is required before ending the "
                f"session ({remaining} min to go). Nothing was submitted.",
                remaining,
            )
        ctx.step(f"Tracker running: {h}h {m:02d}m tracked (minimum {need // 60}h {need % 60:02d}m)")

    def _cache_tracker_state(self, ctx: JobContext, state: dict) -> None:
        with db_session() as db:
            self._settings(db, ctx.account_id).set_tracker_state(state)
            db.commit()

    def _update_data(self, ctx: JobContext, update_id: uuid.UUID) -> UpdateData:
        with db_session() as db:
            upd = UpdateRepository(db, ctx.account_id).get(update_id)
            if upd is None:
                raise ConfigurationError("Update no longer exists")
            return UpdateData(upd.update_date, (upd.final_content or "").strip(), dict(upd.form_values or {}))

    def _fill_preview(self, ctx: JobContext, be, update_id: uuid.UUID) -> JobResult:  # noqa: ANN001
        data = self._update_data(ctx, update_id)
        self._login(ctx, be)
        self._tracker_guard(ctx, be, enforce_minimum=False)
        values = be.prepare(data)
        self._shot(ctx, be, "filled-form-preview")
        ctx.step("Preview ready. Nothing was submitted.")
        with db_session() as db:
            upd = UpdateRepository(db, ctx.account_id).get(update_id)
            if upd and upd.status == UpdateStatus.draft:
                upd.status = UpdateStatus.pending_approval
                db.commit()
        details: dict = {"filled_values": values}
        if be.preview is not None:
            details["request_preview"] = be.preview
        return JobResult(ExecutionStatus.success, None, details)

    def _submit(self, ctx: JobContext, be, update_id: uuid.UUID) -> JobResult:  # noqa: ANN001
        data = self._update_data(ctx, update_id)
        if data.update_date != local_today():
            raise ConfigurationError("Update date is not today")
        self._login(ctx, be)
        self._tracker_guard(ctx, be, enforce_minimum=True)
        values = be.prepare(data)
        self._shot(ctx, be, "before-submit")

        def sent() -> None:
            ctx.clicked_submit = True  # from here on, any failure means "outcome unknown"

        result = be.submit(sent)
        self._shot(ctx, be, "after-submit")
        ctx.step(result.message)
        with db_session() as db:
            upd = UpdateRepository(db, ctx.account_id).get(update_id, for_update=True)
            assert upd is not None
            if result.outcome == "success":
                upd.status, upd.submitted_at = UpdateStatus.submitted, utcnow()
                status = ExecutionStatus.success
            elif result.outcome == "failed":
                upd.status = UpdateStatus.failed
                status = ExecutionStatus.failed
            else:
                upd.status = UpdateStatus.needs_verification
                status = ExecutionStatus.uncertain
            db.commit()
        msg = None if status == ExecutionStatus.success else result.message
        return JobResult(status, msg, {"verification": result.evidence, "filled_values": values})

    # ------------------------------------------------------------------ pipeline (manual "run" / scheduled)
    def _pipeline(self, ctx: JobContext) -> JobResult:
        today = local_today()
        with db_session() as db:
            settings = self._settings(db, ctx.account_id)
            updates = UpdateService(db, self.cfg, account_id=ctx.account_id)
            upd = updates.repo.get_by_date(today)
            fallback = settings.fallback_update_text()
            if upd is None:
                upd = updates.ensure_from_pool(today)
                if upd is not None:
                    ctx.step("No update written today: picked one at random from your update list")
            if upd is None:
                if not fallback:
                    ctx.step(f"No update exists for {today} and no fallback text is configured")
                    return JobResult(ExecutionStatus.failed, f"No update for {today}: write today's update, or add texts to "
                                     "your update list in Settings. The tracker was NOT stopped.")
                upd = updates.create(update_date=today, yesterday_work="", today_plan="", blockers="",
                                                        final_content=fallback, form_values={})
                ctx.step("No update written today: using your fallback update text")
            self._link_execution(ctx.execution_id, upd.id)
            ctx.update_id = upd.id
            if upd.status in LOCKED_STATUSES:
                return JobResult(ExecutionStatus.skipped, f"Today's update is '{upd.status.value}'; nothing to do")
            if not (upd.final_content or "").strip():
                svc = updates
                pooled = svc.pick_from_pool(today)
                if upd.yesterday_work.strip() or upd.today_plan.strip():
                    gen = svc.generate_for(upd)
                    ctx.step(f"Generated update content ({gen.method})")
                elif pooled:
                    upd.final_content = pooled
                    ctx.step("Today's update was empty: picked one at random from your update list")
                elif fallback:
                    upd.final_content = fallback
                    ctx.step("Today's update was empty: using your fallback update text")
                else:
                    return JobResult(ExecutionStatus.failed, "Today's update has no content and no fallback text is "
                                     "configured. The tracker was NOT stopped.")
                db.commit()
            auto = settings.auto_submit_effective()
            update_id = upd.id
            if auto:
                try:
                    self._check_submittable(upd, settings, auto=True)
                except ConflictError as exc:
                    db.rollback()
                    return JobResult(ExecutionStatus.skipped, f"Automatic submission not possible: {exc}")
                upd = updates.repo.get(update_id, for_update=True)
                assert upd is not None
                upd.status, upd.approved_at = UpdateStatus.submitting, upd.approved_at or utcnow()
                ctx.step("AUTO_SUBMIT is enabled and the mapping is verified: submitting automatically")
            db.commit()

        def job(be) -> JobResult:  # noqa: ANN001
            if auto:
                return self._submit(ctx, be, update_id)
            res = self._fill_preview(ctx, be, update_id)
            ctx.step("Waiting for your approval in the dashboard (AUTO_SUBMIT is off)")
            with db_session() as db2:
                u = UpdateRepository(db2, ctx.account_id).get(update_id)
                if u and u.status in (UpdateStatus.draft, UpdateStatus.failed):
                    u.status = UpdateStatus.pending_approval
                    db2.commit()
            return res

        try:
            return self._with_backend(ctx, job)
        except Exception:
            if auto:
                if not isinstance(sys.exc_info()[1], MinimumTimeNotReached):
                    self._after_submit_error(ctx, ExecutionType.submit, update_id, Exception())
            raise

    # ------------------------------------------------------------------ helpers
    def _link_execution(self, execution_id: uuid.UUID, update_id: uuid.UUID) -> None:
        with db_session() as db:
            ex = db.get(AutomationExecution, execution_id)
            if ex is not None:
                ex.daily_update_id = update_id
                db.commit()

    def _set_update_status(self, ctx: JobContext, update_id: uuid.UUID, status: UpdateStatus) -> None:
        with db_session() as db:
            upd = UpdateRepository(db, ctx.account_id).get(update_id)
            if upd is not None:
                upd.status = status
                db.commit()

    def _finish(self, ctx: JobContext, result: JobResult) -> None:
        with db_session() as db:
            ex = db.get(AutomationExecution, ctx.execution_id)
            if ex is None:
                return
            ex.execution_status = result.status
            ex.completed_at = utcnow()
            ex.error_message = sanitize_error(result.message) if result.message else None
            details = {**(ex.details or {}), **result.details, "steps": ctx.steps, "screenshots": ctx.screenshots}
            if ctx.login_ok is not None:
                details["login_ok"] = ctx.login_ok
            ex.details = details
            if ctx.screenshots:
                ex.screenshot_path = ctx.screenshots[-1]
            db.commit()
        log.info("[exec %s] finished: %s %s", str(ctx.execution_id)[:8], result.status.value, result.message or "")

    def clear_browser_session(self, db: Session, account_id: uuid.UUID | None = None) -> None:
        """Forget the account's stored ShiftTrack sessions (its API token; browser cookies for the default)."""
        accounts = AccountRepository(db)
        account_id = resolve_account_id(db, account_id)
        creds = accounts.credentials(account_id)
        api_token_store(self.cfg, creds).clear()
        if account_id is None or account_id == accounts.default_id():
            SessionManager(self.cfg.browser_dir, creds.username if creds else "").clear()

    # ------------------------------------------------------------------ verification & recovery
    def record_verification(self, db: Session, update_id: uuid.UUID, *, submitted: bool, note: str | None,
                            account_id: uuid.UUID | None = None) -> DailyUpdate:
        account_id = resolve_account_id(db, account_id)
        upd = UpdateRepository(db, account_id).get(update_id, for_update=True)
        if upd is None:
            raise LookupError("Update not found")
        if upd.status not in (UpdateStatus.needs_verification, UpdateStatus.failed):
            raise ConflictError("Only updates whose submission is uncertain or failed can be verified manually.")
        ex = ExecutionRepository(db, account_id).create(ExecutionType.submit, daily_update_id=upd.id, trigger="manual_verification")
        ex.completed_at = utcnow()
        if submitted:
            upd.status, upd.submitted_at = UpdateStatus.submitted, upd.submitted_at or utcnow()
            ex.execution_status = ExecutionStatus.success
        else:
            upd.status = UpdateStatus.failed
            ex.execution_status = ExecutionStatus.failed
            ex.error_message = "User confirmed the update is NOT on ShiftTrack"
        ex.details = {"steps": [{"t": utcnow().isoformat(), "msg": f"Manually verified by user: submitted={submitted}. {note or ''}".strip()}]}
        db.commit()
        return upd

    def recover_stale(self, db: Session) -> int:
        """Executions left 'running' by a crashed process. Submissions become 'needs verification'."""
        stale = ExecutionRepository(db, all_accounts=True).stale_running(STALE_AFTER)
        for ex in stale:
            ex.execution_status = ExecutionStatus.failed
            ex.completed_at = utcnow()
            ex.error_message = "Interrupted (process restarted before the job finished)"
            if ex.daily_update_id:
                upd = UpdateRepository(db, ex.account_id).get(ex.daily_update_id)
                if upd and upd.status == UpdateStatus.submitting:
                    upd.status = UpdateStatus.needs_verification
        db.commit()
        return len(stale)

