"""ShiftTrack web Time Tracker: read the live state and start a session.

The live state comes from the same request the ShiftTrack UI makes on every page load
(GET /v2/work-update/web-tracker), so "tracked time" is exactly what ShiftTrack's own timer shows:
completed hours (trackerData.totalTime) + the running segment since startTime.
"""
from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urljoin, urlparse

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page, Response

from app.automation.authentication import settle
from app.automation.errors import AutomationError, FormValidationError
from app.automation.locators import find_visible, resolve
from app.automation.mapping import TrackerSpec

StepLogger = Callable[[str], None]


class TrackerStateUnavailable(AutomationError):
    pass


@dataclass
class TrackerState:
    is_running: bool
    is_paused: bool
    status: str
    started_at: str | None          # ISO timestamp of the current running segment
    first_start_at: str | None      # first log entry of the session (for display)
    tracked_minutes: int
    project_id: str | None
    billing_type: str | None
    checked_at: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _to_dt(v: Any) -> datetime | None:
    if v in (None, "", 0):
        return None
    try:
        if isinstance(v, (int, float)):
            return datetime.fromtimestamp(v / 1000 if v > 1e11 else v, tz=timezone.utc)
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except (ValueError, OSError):
        return None


def parse_state(payload: dict, now: datetime | None = None) -> TrackerState:
    now = now or datetime.now(timezone.utc)
    data = (payload or {}).get("data") or {}
    tracker = data.get("trackerData") or {}
    running, paused = bool(data.get("isRunning")), bool(data.get("isPaused"))
    started = _to_dt(data.get("startTime"))
    seconds = float(tracker.get("totalTime") or 0) * 3600
    if running and not paused and started:
        seconds += max(0.0, (now - started).total_seconds())
    logs = tracker.get("trackerLogs") or []
    first = _to_dt(logs[0].get("startTime")) if logs and isinstance(logs[0], dict) else started
    return TrackerState(
        is_running=running,
        is_paused=paused,
        status=str(data.get("status") or ("WORKING" if running else "NOT STARTED")).upper(),
        started_at=started.isoformat() if started else None,
        first_start_at=first.isoformat() if first else None,
        tracked_minutes=int(seconds // 60),
        project_id=data.get("project") if isinstance(data.get("project"), str) else None,
        billing_type=data.get("type"),
        checked_at=now.isoformat(),
    )


def _is_status_response(r: Response, spec: TrackerSpec) -> bool:
    return r.request.method == "GET" and urlparse(r.url).path.endswith(spec.status_path_suffix)


def read_state(page: Page, base_url: str, spec: TrackerSpec, timeout_ms: int) -> TrackerState:
    """Load the dashboard and capture ShiftTrack's own tracker-status response."""
    captured: list[dict] = []

    def on_response(r: Response) -> None:
        if _is_status_response(r, spec) and r.ok:
            try:
                captured.append(r.json())
            except Exception:  # noqa: BLE001
                pass

    page.on("response", on_response)
    try:
        page.goto(urljoin(base_url, ""), wait_until="domcontentloaded")
        deadline = time.monotonic() + timeout_ms / 1000
        while not captured and time.monotonic() < deadline:
            page.wait_for_timeout(250)
    finally:
        page.remove_listener("response", on_response)
    if not captured:
        raise TrackerStateUnavailable("Could not read the ShiftTrack tracker status")
    settle(page, 5000)
    return parse_state(captured[-1])


def start_session(page: Page, base_url: str, spec: TrackerSpec, *, project: str, billing_type: str,
                  reason: str, timeout_ms: int, step: StepLogger) -> dict:
    """Open the drawer, press Play, choose project + Billable/Non-Billable, press Start Tracker.

    Success is decided from ShiftTrack's POST response, then re-checked from the live status.
    """
    state = read_state(page, base_url, spec, timeout_ms)
    if state.is_running:
        raise FormValidationError(f"The tracker is already running (status {state.status}); not starting again")
    if state.status in {s.upper() for s in spec.finished_statuses}:
        raise FormValidationError(f"Today's session is already {state.status}; not starting a new one")

    resolve(page, spec.open_drawer, timeout_ms, "Time Tracker button")[0].click()
    play, _ = resolve(page, spec.start_button, timeout_ms, "Start (play) button")
    if play.is_disabled():
        raise FormValidationError("The Start button is disabled in ShiftTrack")
    play.click()
    step("Opened the Start Tracker form")
    area, _ = resolve(page, spec.action_area, timeout_ms, "tracker form")

    # Project (MUI Select). When only one project is allowed, ShiftTrack pre-selects it.
    select = find_visible(page, spec.project_select)
    if select and project:
        current = (select[0].inner_text() or "").strip()
        if project.lower() not in current.lower():
            select[0].click()
            opt = page.get_by_role("option").filter(has_text=re.compile(re.escape(project), re.I)).first
            try:
                opt.wait_for(state="visible", timeout=8000)
            except PlaywrightError as exc:
                names = page.get_by_role("option").all_inner_texts()
                page.keyboard.press("Escape")
                raise FormValidationError(f"No project matching '{project}'. Available: {names}") from exc
            opt.click()
        step(f"Project: {(select[0].inner_text() or '').strip()}")
    elif select and re.fullmatch(r"(select\b.*)?", (select[0].inner_text() or "").strip(), re.I):
        # Nothing chosen (empty or a "Select Project" placeholder) and no default project to pick.
        names = []
        try:
            select[0].click()
            names = page.get_by_role("option").all_inner_texts()
            page.keyboard.press("Escape")
        except PlaywrightError:
            pass
        raise FormValidationError(f"Set a default project in Settings (Sync the account's projects). Available: {names}")
    elif select is None:
        step("No project selector shown (single project pre-selected)")

    btn = area.get_by_role("button", name=billing_type, exact=True)
    try:
        btn.wait_for(state="visible", timeout=5000)
        if btn.is_disabled():
            raise FormValidationError(f"'{billing_type}' is not allowed for this project")
        btn.click()
        step(f"Work type: {billing_type}")
    except PlaywrightError:
        step(f"No '{billing_type}' button shown; keeping ShiftTrack's default")

    reason_box = find_visible(page, spec.reason)
    if reason_box and reason.strip():
        reason_box[0].fill(reason)
        step("Filled the non-billable reason")
    elif reason_box:
        step("Left 'Reason for Non-Billable' empty (as configured)")

    confirm, _ = resolve(page, spec.confirm_start, timeout_ms, "Start Tracker button")
    responses: list[int] = []

    def on_response(r: Response) -> None:
        if r.request.method == "POST" and urlparse(r.url).path.endswith(spec.start_path_suffix):
            responses.append(r.status)

    page.on("response", on_response)
    try:
        confirm.click()
        deadline = time.monotonic() + timeout_ms / 1000
        while not responses and time.monotonic() < deadline:
            page.wait_for_timeout(250)
    finally:
        page.remove_listener("response", on_response)
    if not responses:
        hint = " ShiftTrack may require a 'Reason for Non-Billable' for this project (Settings -> default form values)." if reason_box and not reason.strip() else ""
        raise AutomationError("ShiftTrack did not start the tracker after 'Start Tracker' - nothing was sent." + hint)
    if not 200 <= responses[-1] < 300:
        raise AutomationError(f"ShiftTrack rejected the start (HTTP {responses[-1]})")
    after = read_state(page, base_url, spec, timeout_ms)
    if not after.is_running:
        raise AutomationError("ShiftTrack answered OK but the tracker is not running")
    step(f"Tracker started (status {after.status})")
    return after.as_dict()
