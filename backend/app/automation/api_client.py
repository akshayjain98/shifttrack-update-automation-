"""ShiftTrack over its own JSON API - the same requests the ShiftTrack web app makes, without a browser.

Endpoints (from the ShiftTrack frontend bundle; base = SHIFTTRACK_URL):
  POST /v2/auth/login                        {email, password, rememberMe} -> token (+ userData)
  GET  /v2/project/employee/{employeeId}     projects the employee can track time on
  GET  /v2/work-update/web-tracker           live tracker state
  POST /v2/work-update/web-tracker           start   {workType, project, type, nonBillableReason}
  POST /v2/work-update/web-tracker-update    end session + work update {update, clientChat, hours}
  POST /v2/work-update/web-tracker/status    pause / resume (a toggle; body {}), query
                                             ?trackerId=<trackerData._id>&workUpdateId=<data._id>.
                                             Paused = isPaused true, status "BREAK"; break time is not tracked.
Every call sends ``Authorization: Bearer <token>``; tracker calls also send ``x-api-key``.

Pure HTTP, no database access. AutomationService owns persistence, locking and status transitions.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

import httpx

from app.automation.errors import (
    AuthenticationError,
    AutomationError,
    ConfigurationError,
    FormValidationError,
    ManualInterventionRequired,
    TrackerNotRunning,
)
from app.automation.credentials import AccountCredentials
from app.automation.session_manager import SessionManager
from app.automation.submission import SubmissionResult
from app.automation.tracker import TrackerState, TrackerStateUnavailable, parse_state
from app.core.config import Settings

StepLogger = Callable[[str], None]

LOGIN_PATH = "v2/auth/login"
LOGOUT_PATH = "v2/auth/logout"
PROJECTS_PATH = "v2/project/employee/{employee_id}"
STATUS_PATH = "v2/work-update/web-tracker"
START_PATH = "v2/work-update/web-tracker"
END_PATH = "v2/work-update/web-tracker-update"
PAUSE_PATH = "v2/work-update/web-tracker/status"   # the web app's Pause and Resume buttons both call this

FINISHED_STATUSES = {"COMPLETED", "PARTIAL-DAY"}
# What the ShiftTrack web app sends when a non-billable-only user leaves the reason empty.
DEFAULT_NON_BILLABLE_REASON = "User don't have permission to work on a billable project"
_TOKEN_ERRORS = {"invalid token", "token expired", "jwt expired", "unauthorized"}


def _json(r: httpx.Response) -> dict:
    try:
        body = r.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {"data": body}


def _message(r: httpx.Response) -> str:
    body = _json(r)
    data = body.get("data") if isinstance(body.get("data"), dict) else {}
    msg = body.get("message") or body.get("error") or data.get("message")
    return str(msg or f"HTTP {r.status_code}")[:300]


def _project_name(p: dict) -> str:
    return str(p.get("title") or p.get("name") or p.get("projectName") or p.get("_id") or "")


def project_summary(p: dict) -> dict:
    """What the dashboard keeps about a ShiftTrack project (see SettingsService.projects_catalog)."""
    return {
        "id": str(p["_id"]),
        "name": _project_name(p),
        "can_billable": bool(p.get("canBillable")),
        "can_start_from_web": p.get("canStartFromWeb", True) is not False,
    }


def api_token_store(cfg: Settings, creds: AccountCredentials | None) -> SessionManager:
    """Each account keeps its own encrypted bearer token: <data>/browser/accounts/<id>/api_token.enc."""
    if creds is None:
        return SessionManager(cfg.browser_dir, "", name="api_token")
    return SessionManager(cfg.browser_dir / "accounts" / str(creds.id), creds.username, name="api_token")


class ShiftTrackApiClient:
    def __init__(self, cfg: Settings, step: StepLogger, creds: AccountCredentials | None, *,
                 transport: httpx.BaseTransport | None = None):
        self.cfg = cfg
        self.step = step
        self.creds = creds
        origin = "{0.scheme}://{0.netloc}".format(urlparse(cfg.shifttrack_url))
        self.http = httpx.Client(
            base_url=cfg.shifttrack_url,
            timeout=cfg.browser_timeout / 1000,
            # ShiftTrack only accepts tracker calls that come from its own web app's origin
            # ("Requests are only allowed from the specified URL."), as a browser would send them.
            headers={"Accept": "application/json", "Origin": origin, "Referer": origin + "/"},
            follow_redirects=False,
            transport=transport,
        )
        self.store = api_token_store(cfg, creds)
        self.token: str | None = None
        self.employee_id: str | None = None
        self.last_status: dict = {}

    # ------------------------------------------------------------------ plumbing
    def close(self) -> None:
        self.http.close()

    def __enter__(self) -> "ShiftTrackApiClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _headers(self, tracker: bool) -> dict[str, str]:
        h = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        if tracker:
            h["x-api-key"] = self.cfg.shifttrack_api_key.get_secret_value()
        return h

    def _send(self, method: str, path: str, *, tracker: bool = False, **kw: Any) -> httpx.Response:
        try:
            return self.http.request(method, path, headers=self._headers(tracker), **kw)
        except httpx.TimeoutException as exc:
            raise AutomationError(f"ShiftTrack did not answer {method} /{path} in time") from exc
        except httpx.HTTPError as exc:
            raise AutomationError(f"Could not reach ShiftTrack ({type(exc).__name__})") from exc

    @staticmethod
    def _token_rejected(r: httpx.Response) -> bool:
        return r.status_code in (401, 403) or (r.status_code >= 400 and _message(r).strip().lower() in _TOKEN_ERRORS)

    def _request(self, method: str, path: str, *, tracker: bool = False, **kw: Any) -> httpx.Response:
        """Authenticated request; if the token was rejected, sign in again once and retry."""
        r = self._send(method, path, tracker=tracker, **kw)
        if self._token_rejected(r):
            self.step("ShiftTrack rejected the stored token; signing in again")
            self._fresh_login()
            r = self._send(method, path, tracker=tracker, **kw)
        return r

    # ------------------------------------------------------------------ auth
    def login(self) -> dict:
        if self.creds is None or not self.creds.configured:
            raise ConfigurationError("No ShiftTrack account is configured. Add one in Settings → Accounts.")
        saved = self.store.load() or {}
        if saved.get("token"):
            self.token, self.employee_id = saved["token"], saved.get("employee_id")
            r = self._send("GET", STATUS_PATH, tracker=True)
            if r.is_success and _json(r).get("success", True):
                self.last_status = _json(r).get("data") or {}
                self.step("Existing API session is still valid")
                return {"reused": True}
            self.step("Stored API session is no longer valid; signing in again")
            self.token = None
        self._fresh_login()
        return {"reused": False}

    def _fresh_login(self) -> None:
        self.step("Signing in to ShiftTrack (API)")
        self.token = None
        r = self._send("POST", LOGIN_PATH, json={
            "email": self.creds.username if self.creds else "",
            "password": self.creds.password if self.creds else "",
            "rememberMe": True,
        })
        body = _json(r)
        data = body.get("data") if isinstance(body.get("data"), dict) else {}
        token = body.get("token") or data.get("token")
        if r.is_success and token:
            user = body.get("userData") or data.get("userData") or data.get("user") or {}
            self.token = str(token)
            self.employee_id = str(user.get("employeeId") or user.get("_id") or "") or None
            self.store.save({"token": self.token, "employee_id": self.employee_id})
            self.step("Signed in")
            return
        if r.is_success:
            # 2xx without a token: ShiftTrack wants something more (OTP / verification). Never bypassed.
            raise ManualInterventionRequired(
                "ShiftTrack asked for additional verification during sign-in. Sign in once in a browser, "
                "or switch to SHIFTTRACK_MODE=browser."
            )
        if 400 <= r.status_code < 500:
            raise AuthenticationError(f"ShiftTrack rejected the login: {_message(r)}")
        raise AutomationError(f"ShiftTrack login failed (HTTP {r.status_code})")

    def forget_token(self) -> None:
        self.store.clear()

    # ------------------------------------------------------------------ tracker
    def tracker_state(self) -> TrackerState:
        r = self._request("GET", STATUS_PATH, tracker=True)
        body = _json(r)
        if not r.is_success or body.get("success") is False:
            raise TrackerStateUnavailable(f"Could not read the ShiftTrack tracker status ({_message(r)})")
        self.last_status = body.get("data") or {}
        return parse_state(body)

    def all_projects(self) -> list[dict]:
        """Every project ShiftTrack lists for this employee, including ones that can't be started from the web."""
        if not self.employee_id:
            raise ConfigurationError("ShiftTrack did not return an employee id at sign-in; clear the session and retry")
        r = self._request("GET", PROJECTS_PATH.format(employee_id=self.employee_id))
        if not r.is_success:
            raise AutomationError(f"Could not load your ShiftTrack projects ({_message(r)})")
        data = _json(r).get("data")
        if isinstance(data, dict):  # tolerate {data: {projects: [...]}}
            data = next((v for v in data.values() if isinstance(v, list)), [])
        return [p for p in (data or []) if isinstance(p, dict) and p.get("_id")]

    def projects(self) -> list[dict]:
        """Projects the tracker can be started on from the web (what the web app's picker shows)."""
        return [p for p in self.all_projects() if p.get("canStartFromWeb", True) is not False]

    def resolve_project(self, wanted: str, project_id: str = "") -> dict:
        projects = self.projects()
        if not projects:
            raise FormValidationError("ShiftTrack lists no projects you can start from the web")
        rx = re.compile(re.escape(wanted), re.I) if wanted else None
        if project_id:
            # Picked from the synced list: use that exact project, unless 'project' was edited to another one.
            by_id = next((p for p in projects if str(p["_id"]) == project_id), None)
            if by_id is not None and (rx is None or rx.search(_project_name(by_id))):
                return by_id
        if not wanted:
            if len(projects) == 1:
                return projects[0]
            raise FormValidationError(f"Set a default project in Settings. Available: {[_project_name(p) for p in projects]}")
        hits = [p for p in projects if p["_id"] == wanted or rx.search(_project_name(p))]
        if not hits:
            raise FormValidationError(f"No project matching '{wanted}'. Available: {[_project_name(p) for p in projects]}")
        hits.sort(key=lambda p: _project_name(p).strip().lower() != wanted.strip().lower())  # exact name first
        return hits[0]

    def start_payload(self, *, project: str, billing_type: str, reason: str, project_id: str = "") -> dict:
        """Build (and validate) the exact start request the web app would send."""
        p = self.resolve_project(project, project_id)
        can_bill = bool(p.get("canBillable"))
        if billing_type == "Billable" and not can_bill:
            raise FormValidationError(f"'Billable' is not allowed for project '{_project_name(p)}'")
        reason = reason.strip()
        if billing_type == "Non-Billable" and not reason:
            if can_bill:
                raise FormValidationError(
                    f"ShiftTrack requires a 'Reason for Non-Billable' for '{_project_name(p)}' "
                    "(Settings -> default form values)."
                )
            reason = DEFAULT_NON_BILLABLE_REASON
        self.step(f"Project: {_project_name(p)}; work type: {billing_type}")
        return {"workType": "Project", "project": p["_id"], "type": billing_type, "nonBillableReason": reason}

    def start(self, *, project: str, billing_type: str, reason: str, project_id: str = "") -> dict:
        state = self.tracker_state()
        if state.is_running:
            raise FormValidationError(f"The tracker is already running (status {state.status}); not starting again")
        if state.status in FINISHED_STATUSES:
            raise FormValidationError(f"Today's session is already {state.status}; not starting a new one")
        body = self.start_payload(project=project, billing_type=billing_type, reason=reason, project_id=project_id)
        r = self._request("POST", START_PATH, tracker=True, json=body)
        if not r.is_success or _json(r).get("success") is False:
            raise AutomationError(f"ShiftTrack rejected the start (HTTP {r.status_code}: {_message(r)})")
        after = self.tracker_state()
        if not after.is_running:
            raise AutomationError("ShiftTrack answered OK but the tracker is not running")
        self.step(f"Tracker started (status {after.status})")
        return after.as_dict()

    def _toggle_pause(self, *, want_paused: bool) -> dict:
        """Pause or resume exactly like the web app's buttons, then confirm from the live status."""
        state = self.tracker_state()
        if not state.is_running:
            raise TrackerNotRunning(f"The ShiftTrack tracker is not running (status {state.status})")
        if state.is_paused == want_paused:
            raise FormValidationError("The tracker is already " + ("paused" if want_paused else "running (not paused)"))
        tracker_id = str((self.last_status.get("trackerData") or {}).get("_id") or "")
        work_update_id = str(self.last_status.get("_id") or "")
        if not tracker_id or not work_update_id:
            raise AutomationError("ShiftTrack did not return the tracker ids needed to pause/resume")
        r = self._request("POST", PAUSE_PATH, tracker=True, json={},
                          params={"trackerId": tracker_id, "workUpdateId": work_update_id})
        what = "pause" if want_paused else "resume"
        if not r.is_success or _json(r).get("success") is False:
            raise AutomationError(f"ShiftTrack rejected the {what} (HTTP {r.status_code}: {_message(r)})")
        after = self.tracker_state()
        if after.is_paused != want_paused:
            raise AutomationError(f"ShiftTrack answered OK but the tracker did not {what} (status {after.status})")
        self.step(f"Tracker {'paused for a break' if want_paused else 'resumed'} (status {after.status})")
        return after.as_dict()

    def pause(self) -> dict:
        return self._toggle_pause(want_paused=True)

    def resume(self) -> dict:
        return self._toggle_pause(want_paused=False)

    def end_payload(self, values: dict[str, Any]) -> tuple[dict, dict | None]:
        """(body, query) for the End Session request, from the resolved mapping values."""
        body = {
            "update": str(values.get("update") or "").strip(),
            "clientChat": str(values.get("client_chat") or ""),
            "hours": "" if values.get("hours") in (None, "") else str(values["hours"]),
        }
        if len(body["update"]) < 50:
            raise FormValidationError("The work update must be at least 50 characters for ShiftTrack")
        if self.last_status.get("type") == "Billable":
            try:
                h = float(body["hours"])
            except ValueError as exc:
                raise FormValidationError("This is a billable session: set 'Billable Hours' (0-16) on the update") from exc
            if not 0 <= h <= 16:
                raise FormValidationError("Billable Hours must be between 0 and 16")
        query = None
        if self.last_status.get("isPaused"):
            logs = (self.last_status.get("trackerData") or {})
            query = {"trackerId": logs.get("_id") or "", "workUpdateId": self.last_status.get("_id") or ""}
        return body, query

    def end_session(self, values: dict[str, Any], *, on_send: Callable[[], None]) -> SubmissionResult:
        """POST the work update, which ends the tracker session. ``on_send`` fires right before the request."""
        body, query = self.end_payload(values)
        on_send()
        evidence: dict[str, Any] = {"request": {"path": "/" + END_PATH, "fields": sorted(body), "query": bool(query)}}
        try:
            r = self._request("POST", END_PATH, tracker=True, json=body, params=query)
        except AutomationError as exc:
            evidence["error"] = str(exc)
            return SubmissionResult("uncertain", True, evidence,
                                    f"{exc} - the update may or may not have been saved; check ShiftTrack before retrying")
        evidence["response"] = {"status": r.status_code, "message": _message(r) if not r.is_success else None}
        if r.is_success and _json(r).get("success", True) is not False:
            status = ((_json(r).get("data") or {}).get("status")) or "?"
            return SubmissionResult("success", True, evidence, f"ShiftTrack accepted the update (HTTP {r.status_code}, status {status})")
        if 400 <= r.status_code < 500:
            return SubmissionResult("failed", True, evidence, f"ShiftTrack rejected the update (HTTP {r.status_code}: {_message(r)})")
        return SubmissionResult("uncertain", True, evidence,
                                f"ShiftTrack answered HTTP {r.status_code}; check ShiftTrack manually before retrying")
