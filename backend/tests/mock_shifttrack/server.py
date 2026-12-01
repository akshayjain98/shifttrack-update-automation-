"""A local stand-in for ShiftTrack, used by the Playwright tests and for safe manual trials.

The login page reproduces the DOM observed on https://shifttrack.in/login (#email, #password,
"Keep me signed in", "Sign In"). The work-update dialog reproduces the fields found in the
ShiftTrack JS bundle (Work: Project/Learning, Type: Billable/Non-Billable, Project/Skill
selects, Hours, a 50-char-minimum update, Client Chat) and the success toast text.

Run standalone:  python -m tests.mock_shifttrack.server --port 8080
Credentials:     MOCK_SHIFTTRACK_USER / MOCK_SHIFTTRACK_PASSWORD (default employee@example.com / mock-password)

API mode (SHIFTTRACK_MODE=api) uses the JSON endpoints directly: POST /v2/auth/login returns a bearer
token; tracker calls with a bearer token must also send the x-api-key header.

Test-only control endpoints:
  GET  /__submissions                      -> ended sessions (work updates)
  POST /__config {"mode": ...}             -> none | reject (500) | invalid (422) | hang | otp | reset
  POST /__config {"running_minutes": N}    -> tracker running for N minutes
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import threading
import time
from datetime import datetime
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOGIN_HTML = """<!doctype html><html><head><meta charset="utf-8"><title>Kung Fu Panda</title></head>
<body><div id="root"><main>
<h1>Welcome back</h1><p>Sign in to your account to continue</p>
<form id="login-form" autocomplete="on">
  <label for="email">Email or Employee ID</label>
  <input type="text" id="email" placeholder="name@company.com or ID">
  <label for="password">Password</label>
  <input type="password" id="password" placeholder="Enter your password">
  <label><input type="checkbox" id="remember"> Keep me signed in</label>
  <div id="error" role="alert" style="color:red"></div>
  <div id="otp-box" style="display:none"><label for="otp">Enter OTP</label>
    <input id="otp" autocomplete="one-time-code"></div>
  <button type="submit">Sign In</button>
</form></main></div>
<script>
document.getElementById('login-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const r = await fetch('/auth/login', {method: 'POST', headers: {'content-type': 'application/json'},
    body: JSON.stringify({email: email.value, password: password.value})});
  const j = await r.json();
  if (r.ok && j.otp) { document.getElementById('otp-box').style.display = 'block'; return; }
  if (r.ok) { location.href = '/'; } else { document.getElementById('error').textContent = j.message; }
});
</script></body></html>"""

API_KEY = "19omsairaam21"
EMPLOYEE_ID = "EMP-007"
API_PROJECTS = [{"_id": "p1", "title": "Apollo Website", "canBillable": True, "canStartFromWeb": True},
                {"_id": "p2", "title": "(Manoj Mane and Dipali) Support", "canBillable": False, "canStartFromWeb": True},
                {"_id": "p3", "title": "Internal Tools", "canBillable": True, "canStartFromWeb": True},
                {"_id": "p4", "title": "Mobile Only", "canBillable": False, "canStartFromWeb": False}]

DASHBOARD_HTML = """<!doctype html><html><head><meta charset="utf-8"><title>Kung Fu Panda</title>
<style>
 .hidden{display:none} .tracker-drawer{position:fixed;right:0;top:0;width:360px;height:100vh;background:#fff;border-left:1px solid #ccc;padding:12px}
 [role=listbox]{border:1px solid #999;list-style:none;padding:0} [role=option]{padding:4px;cursor:pointer}
 .combo{border:1px solid #999;padding:6px;min-height:18px;cursor:pointer} .Mui-error{color:#c00}
 label{display:block;margin-top:8px}
</style></head><body>
<header class="MuiAppBar-root"><span>Greetings Employee</span> <span id="timer">00:00</span>
  <div id="chip" class="MuiChip-root"><span id="chip-label">NOT STARTED</span></div>
  <button class="MuiIconButton-root mob-drawer-toggle" id="toggle"><svg data-testid="AvTimerIcon" width="10" height="10"></svg></button>
</header>
<h2>Home</h2>
<div id="drawer" class="tracker-drawer hidden">
  <div class="drawer-header"><span class="drawer-title">Time Tracker</span>
    <div class="timer-container" id="dtimer">00:00</div>
    <div class="controls">
      <button class="stop--btn" id="stop">&#9632;</button><button class="pause--btn" id="pause">||</button><button class="play--btn" id="play">&#9654;</button>
    </div></div>
  <div class="drawer-action-area hidden" id="area"></div>
</div>
<script>
const $ = (id) => document.getElementById(id);
let st = null;
const PROJECTS = [{_id: 'p1', title: 'Apollo Website', canBillable: true},
                  {_id: 'p2', title: '(Manoj Mane and Dipali) Support', canBillable: false},
                  {_id: 'p3', title: 'Internal Tools', canBillable: true}];
function fmt(min) { return String(Math.floor(min / 60)).padStart(2, '0') + ':' + String(min % 60).padStart(2, '0'); }
async function load() {
  const r = await fetch('/v2/work-update/web-tracker'); st = (await r.json()).data;
  const running = st.isRunning, paused = st.isPaused;
  let min = Math.floor((st.trackerData.totalTime || 0) * 60);
  if (running && !paused && st.startTime) min += Math.floor((Date.now() - st.startTime) / 60000);
  $('timer').textContent = $('dtimer').textContent = fmt(min);
  $('chip-label').textContent = st.status;
  $('stop').disabled = !running || paused; $('pause').disabled = !running || paused; $('play').disabled = running && !paused;
}
load();
$('toggle').onclick = () => $('drawer').classList.remove('hidden');
$('play').onclick = () => {
  const area = $('area'); area.classList.remove('hidden');
  area.innerHTML = `<div><span>Project</span>
    <div id="proj" class="combo selectOption" role="combobox" aria-expanded="false" tabindex="0">Select Project</div>
    <ul id="proj-list" role="listbox" class="hidden">${PROJECTS.map(p => `<li role="option" data-id="${p._id}">${p.title}</li>`).join('')}</ul></div>
    <div id="wt" class="hidden"><span>Work Type</span>
    <button id="b-bill">Billable</button><button id="b-non">Non-Billable</button></div>
    <div id="reason-box" class="hidden"><label for="reason">Reason for Non-Billable</label><textarea id="reason"></textarea></div>
    <button id="startBtn">Start Tracker</button><button>Cancel</button>`;
  let sel = {project: '', type: ''};
  const refresh = () => { const p = PROJECTS.find(x => x._id === sel.project);
    $('wt').classList.toggle('hidden', !p); $('b-bill').disabled = !(p && p.canBillable);
    $('reason-box').classList.toggle('hidden', !(p && p.canBillable && sel.type === 'Non-Billable')); };
  $('proj').onclick = () => $('proj-list').classList.toggle('hidden');
  document.querySelectorAll('#proj-list [role=option]').forEach(o => o.onclick = () => {
    sel.project = o.dataset.id; sel.type = 'Non-Billable'; $('proj').textContent = o.textContent; $('proj-list').classList.add('hidden'); refresh(); });
  $('b-bill').onclick = () => { sel.type = 'Billable'; refresh(); };
  $('b-non').onclick = () => { sel.type = 'Non-Billable'; refresh(); };
  $('startBtn').onclick = async () => {
    const r = await fetch('/v2/work-update/web-tracker', {method: 'POST', headers: {'content-type': 'application/json'},
      body: JSON.stringify({...sel, nonBillableReason: ($('reason') || {}).value || ''})});
    if (r.ok) { area.classList.add('hidden'); load(); }
  };
};
$('stop').onclick = () => {
  const area = $('area'); area.classList.remove('hidden');
  const billable = st.type === 'Billable';
  area.innerHTML = `<p>End Session</p>
    ${billable ? '<label for="hrs">Billable Hours</label><input id="hrs">' : ''}
    <label for="upd">Work Update (min 50 chars)</label><textarea id="upd" rows="5"></textarea>
    <p id="upd-err" class="Mui-error hidden"></p>
    <label for="cc">Client Chat</label><textarea id="cc" rows="3"></textarea>
    <button id="cancelEnd">Cancel</button><button id="submitEnd">Submit</button>`;
  $('cancelEnd').onclick = () => area.classList.add('hidden');
  $('submitEnd').onclick = async () => {
    const v = $('upd').value;
    if (v.trim().length < 50) { $('upd-err').textContent = 'At least 50 characters required'; $('upd-err').classList.remove('hidden'); return; }
    const r = await fetch('/v2/work-update/web-tracker-update', {method: 'POST', headers: {'content-type': 'application/json'},
      body: JSON.stringify({update: v, clientChat: $('cc').value, hours: ($('hrs') || {}).value || ''})});
    if (r.ok) { area.classList.add('hidden'); load(); }
  };
};
</script></body></html>"""


class MockState:
    def __init__(self) -> None:
        self.user = os.environ.get("MOCK_SHIFTTRACK_USER", "employee@example.com")
        self.password = os.environ.get("MOCK_SHIFTTRACK_PASSWORD", "mock-password")
        self.sessions: set[str] = set()
        self.submissions: list[dict] = []   # ended sessions (work updates)
        self.starts: list[dict] = []
        self.api_logins = 0
        self.end_queries: list[dict] = []
        self.pause_queries: list[dict] = []
        self.mode = "none"
        self.lock = threading.Lock()
        self.tracker: dict = {}
        # Multi-account tests: more API users, a per-login delay and the peak of overlapping logins.
        self.extra_users: dict[str, str] = {}
        self.api_login_users: list[str] = []
        self.login_delay = 0.0
        self._in_login = 0
        self.max_parallel_logins = 0
        self.reset_tracker()

    def reset_tracker(self, running_minutes: int | None = None, billing_type: str = "Non-Billable") -> None:
        now_ms = int(time.time() * 1000)
        if running_minutes is None:
            self.tracker = {"isRunning": False, "isPaused": False, "startTime": 0, "status": "NOT STARTED",
                            "type": None, "project": None, "trackerData": {"totalTime": 0, "trackerLogs": []}}
        else:
            start = now_ms - running_minutes * 60_000
            self.tracker = {"_id": "wu-1", "isRunning": True, "isPaused": False, "startTime": start, "status": "WORKING",
                            "type": billing_type, "project": "p2",
                            "trackerData": {"_id": "tr-1", "totalTime": 0,
                                            "trackerLogs": [{"type": "WORKING", "startTime": start, "endTime": 0}]}}

    def tracked_hours(self) -> float:
        """Like ShiftTrack: completed hours (totalTime) + the running segment unless paused."""
        t = self.tracker
        hours = float(t["trackerData"].get("totalTime") or 0)
        if t["isRunning"] and not t["isPaused"] and t["startTime"]:
            hours += (time.time() * 1000 - t["startTime"]) / 3_600_000
        return hours

    def toggle_pause(self) -> None:
        """POST /v2/work-update/web-tracker/status: pause (status BREAK) or resume (status WORKING)."""
        t, now_ms = self.tracker, int(time.time() * 1000)
        logs = t["trackerData"].setdefault("trackerLogs", [])
        if logs and not logs[-1].get("endTime"):
            logs[-1]["endTime"] = now_ms
        if not t["isPaused"]:
            t["trackerData"]["totalTime"] = self.tracked_hours()
            t.update({"isPaused": True, "status": "BREAK", "startTime": 0})
            logs.append({"type": "BREAK", "startTime": now_ms, "endTime": 0})
        else:
            t.update({"isPaused": False, "status": "WORKING", "startTime": now_ms})
            logs.append({"type": "WORKING", "startTime": now_ms, "endTime": 0})

    def reset(self) -> None:
        with self.lock:
            self.sessions.clear()
            self.submissions.clear()
            self.starts.clear()
            self.end_queries.clear()
            self.pause_queries.clear()
            self.api_logins = 0
            self.mode = "none"
            self.extra_users.clear()
            self.api_login_users.clear()
            self.login_delay = 0.0
            self._in_login = self.max_parallel_logins = 0
            self.reset_tracker()

    def api_user_ok(self, email: str | None, password: str | None) -> bool:
        if email == self.user:
            return password == self.password
        return email in self.extra_users and self.extra_users[email] == password


def make_handler(state: MockState):  # noqa: ANN201
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args) -> None:  # noqa: ANN002
            pass

        def _bearer(self) -> str | None:
            auth = self.headers.get("Authorization", "")
            return auth[7:] if auth.startswith("Bearer ") else None

        def _authed(self) -> bool:
            if self._bearer() is not None:
                return self._bearer() in state.sessions
            c = SimpleCookie(self.headers.get("Cookie", ""))
            return "mock_session" in c and c["mock_session"].value in state.sessions

        def _tracker_denied(self) -> bool:
            """API clients (bearer token) must send the web app's x-api-key on tracker calls."""
            if not self._authed():
                self._json(401, {"message": "Invalid Token"})
                return True
            if self._bearer() is not None and self.headers.get("x-api-key") != API_KEY:
                self._json(403, {"message": "Forbidden: missing api key"})
                return True
            host = self.headers.get("Host", "")
            if self._bearer() is not None and self.headers.get("Origin") not in (f"http://{host}", f"https://{host}"):
                self._json(403, {"success": False, "message": "Requests are only allowed from the specified URL."})
                return True
            return False

        def _send(self, code: int, body: str | bytes, ctype: str = "text/html", headers: dict | None = None) -> None:
            data = body.encode() if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _json(self, code: int, obj, headers: dict | None = None) -> None:  # noqa: ANN001
            self._send(code, json.dumps(obj), "application/json", headers)

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            try:
                return json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                return {}

        def do_GET(self) -> None:  # noqa: N802
            path = self.path.split("?")[0]
            if path == "/__submissions":
                return self._json(200, state.submissions)
            if path == "/login":
                if self._authed():
                    return self._send(302, "", headers={"Location": "/"})
                return self._send(200, LOGIN_HTML)
            if path == "/v2/work-update/web-tracker":
                if self._tracker_denied():
                    return None
                return self._json(200, {"success": True, "data": state.tracker})
            if path == f"/v2/project/employee/{EMPLOYEE_ID}":
                if not self._authed():
                    return self._json(401, {"message": "Invalid Token"})
                return self._json(200, {"success": True, "data": API_PROJECTS})
            if path in ("/", "/tasks"):
                if not self._authed():
                    return self._send(302, "", headers={"Location": "/login"})
                return self._send(200, DASHBOARD_HTML)
            return self._send(404, "not found", "text/plain")

        def do_POST(self) -> None:  # noqa: N802
            path = self.path.split("?")[0]
            body = self._body()
            if path == "/__config":
                if body.get("mode") == "reset":
                    state.reset()
                elif "running_minutes" in body:
                    state.reset_tracker(body["running_minutes"], body.get("type", "Non-Billable"))
                else:
                    state.mode = body.get("mode", "none")
                return self._json(200, {"mode": state.mode})
            if path == "/auth/login":
                if body.get("email") == state.user and body.get("password") == state.password:
                    if state.mode == "otp":
                        return self._json(200, {"otp": True})
                    token = secrets.token_hex(16)
                    state.sessions.add(token)
                    return self._json(200, {"ok": True}, {"Set-Cookie": f"mock_session={token}; Path=/; HttpOnly; SameSite=Lax"})
                return self._json(401, {"message": "Invalid email or password"})
            if path == "/v2/auth/login":   # API login (bearer token)
                if state.login_delay:
                    with state.lock:
                        state._in_login += 1
                        state.max_parallel_logins = max(state.max_parallel_logins, state._in_login)
                    time.sleep(state.login_delay)
                    with state.lock:
                        state._in_login -= 1
                if state.api_user_ok(body.get("email"), body.get("password")):
                    if state.mode == "otp":
                        return self._json(200, {"success": True, "otpRequired": True})
                    token = secrets.token_hex(16)
                    with state.lock:
                        state.sessions.add(token)
                        state.api_logins += 1
                        state.api_login_users.append(body.get("email"))
                    return self._json(200, {"success": True, "token": token,
                                            "userData": {"employeeId": EMPLOYEE_ID, "name": "Mock Employee"}})
                return self._json(401, {"success": False, "message": "Invalid Username or Password"})
            if path == "/v2/work-update/web-tracker":   # start
                if self._tracker_denied():
                    return None
                with state.lock:
                    if state.tracker["isRunning"]:
                        return self._json(409, {"message": "Tracker already running"})
                    state.starts.append(body)
                    state.reset_tracker(0, body.get("type") or "Non-Billable")
                    state.tracker["project"] = body.get("project")
                return self._json(200, {"success": True, "data": state.tracker})
            if path == "/v2/work-update/web-tracker/status":   # pause / resume toggle
                if self._tracker_denied():
                    return None
                q = dict(x.split("=", 1) for x in self.path.split("?", 1)[1].split("&") if "=" in x) if "?" in self.path else {}
                if state.mode == "pause_fail":
                    return self._json(500, {"success": False, "message": "Internal server error"})
                with state.lock:
                    t = state.tracker
                    if not t["isRunning"]:
                        return self._json(409, {"success": False, "message": "No running tracker"})
                    if q.get("trackerId") != t["trackerData"].get("_id") or q.get("workUpdateId") != t.get("_id"):
                        return self._json(400, {"success": False, "message": "Invalid tracker"})
                    state.pause_queries.append(q)
                    state.toggle_pause()
                return self._json(200, {"success": True, "data": state.tracker})
            if path == "/v2/work-update/web-tracker-update":   # end session + work update
                if self._tracker_denied():
                    return None
                if "?" in self.path:
                    state.end_queries.append(dict(x.split("=", 1) for x in self.path.split("?", 1)[1].split("&") if "=" in x))
                if state.mode == "invalid":
                    return self._json(422, {"success": False, "message": "Work update must be at least 50 characters"})
                if state.mode == "hang":
                    time.sleep(60)
                    return self._json(504, {"message": "timeout"})
                if state.mode == "reject":
                    return self._json(500, {"message": "Internal server error"})
                with state.lock:
                    if not state.tracker["isRunning"]:
                        return self._json(409, {"message": "No running tracker"})
                    t = state.tracker
                    hours = state.tracked_hours()
                    state.submissions.append({**body, "date": datetime.now().date().isoformat(), "type": t["type"],
                                              "project": t["project"], "tracked_hours": round(hours, 2)})
                    t.update({"isRunning": False, "status": "COMPLETED", "startTime": 0})
                    t["trackerData"]["totalTime"] = round(hours, 4)
                return self._json(200, {"success": True, "data": state.tracker})
            return self._json(404, {"message": "not found"})

    return Handler


def start_server(host: str = "127.0.0.1", port: int = 0) -> tuple[ThreadingHTTPServer, MockState]:
    state = MockState()
    server = ThreadingHTTPServer((host, port), make_handler(state))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, state


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8080)
    a = ap.parse_args()
    srv = ThreadingHTTPServer((a.host, a.port), make_handler(MockState()))
    print(f"Mock ShiftTrack on http://{a.host}:{a.port}/", flush=True)
    srv.serve_forever()
