# ShiftTrack Daily Update Automation

A self-hosted tool that runs your [ShiftTrack](https://shifttrack.in/) day:

* **starts the Time Tracker** at a random moment between **09:50 and 10:00 IST** (your project, Non-Billable)
* turns your rough notes into a clean **work update**
* **ends the session** (submits the work update) at a random moment between **18:00 and 18:30 IST**, but
  **never before 8h 30m is tracked**. If it isn't reached yet, the end waits until it is.
* optionally **pauses the tracker for a daily break** (API mode): at a random moment in the break window
  (default 13:30-13:45) for 25-60 minutes (default 30). Break time is not tracked, and with the break
  taken **8h tracked is enough** instead of 8h 30m.

Success is reported only when ShiftTrack confirms it.

```
 Next.js dashboard ──► FastAPI backend ──► PostgreSQL
   (port 3000)          (port 8000)          (internal only)
                            │
                            ├── Playwright/Chromium ──► ShiftTrack
                            │
 APScheduler worker ────────┘ (same image and code, separate process)
```

| Service     | What it does                                                                  |
|-------------|-------------------------------------------------------------------------------|
| `frontend`  | Next.js (App Router, TypeScript, Tailwind) dashboard                          |
| `backend`   | FastAPI REST API under `/api/v1`. Runs the Alembic migrations on start         |
| `scheduler` | APScheduler worker: the weekday daily pipeline                                 |
| `postgres`  | PostgreSQL 16 with a persistent volume. Not published to the host             |
| `mock-shifttrack` | Optional (`--profile mock`): a local ShiftTrack stand-in for safe trials |

---

## 1. How ShiftTrack works (verified on the live site)

* **Login:** `#email` ("Email or Employee ID"), `#password`, "Keep me signed in", "Sign In".
* **Daily work update = End Session.** Click the timer icon in the header to open the **Time Tracker**
  drawer, click **■ Stop**, and the **End Session** form appears: "Work Update (min 50 chars)" and
  "Client Chat", plus "Billable Hours" for billable sessions. **Submit sends the update and ends the
  tracker session (clock-out)**. API: `POST /v2/work-update/web-tracker-update`.
* **Pause / Resume (break):** both buttons call the same toggle,
  `POST /v2/work-update/web-tracker/status?trackerId=<trackerData._id>&workUpdateId=<_id>` with `{}`.
  While paused ShiftTrack shows `isPaused: true`, status `BREAK`, and the break is not counted as worked
  time. The Stop button is disabled while paused, so the automation never ends a session during its break.
* **Start:** in the same drawer, click **▶**, pick the project, choose Billable or Non-Billable (with a
  "Reason for Non-Billable" if ShiftTrack asks), then click **Start Tracker**.
  API: `POST /v2/work-update/web-tracker`.
* **Live state:** `GET /v2/work-update/web-tracker`, the same request ShiftTrack's own timer uses.
  "Tracked time" is computed exactly the way ShiftTrack's timer computes it.

Everything above is held in the editable **field mapping** (Settings), so a ShiftTrack UI change
means editing JSON, not code.

### API mode vs browser mode (`SHIFTTRACK_MODE`)

Pick the mode in **Settings → ShiftTrack connection mode**; it applies from the next job.
`SHIFTTRACK_MODE` in `.env` is only the default until a mode is chosen there.

* **`api` (default):** no browser. The app sends the same JSON requests the ShiftTrack web app sends:
  `POST /v2/auth/login` (bearer token, stored encrypted and reused), `GET /v2/project/employee/{id}`
  (your projects), and the three tracker calls above, with the web app's `x-api-key` header.
  "Inspect form" lists your projects and the live tracker. "Fill form" / "Preview End Session" is a
  **dry run** that shows the exact request body and sends nothing. Submissions unlock after one
  successful **Test connection / login** for the configured account (no field-mapping step).
  A 5xx error or timeout on End Session is recorded as *uncertain* (check ShiftTrack, then Verify).
* **`browser`:** the original Playwright flow driven by the field mapping, with screenshots. Use it as
  a fallback if ShiftTrack changes its API.

### Daily break (API mode)

**Settings → Tracker → Break** (per account): switch it on, set the window the break starts in and its
length (25-60 min; 25-30 is typical).

| Break | Tracked time needed before End Session |
|---|---|
| off | the configured minimum (default **8h 30m**) |
| on, and today's break was taken (25 or 30 min, …) | the minimum minus 30 min (default **8h**) |

* The break must start after the start window and be over (window end + length) before the end window.
* If the pause fails or is skipped (tracker not running, already paused), no break is counted and the
  full 8h 30m applies. A late pause (e.g. after a restart, within 5 min) still gets the full break length.
* The resume is retried every 2 minutes until it works, even if the break or the automation is switched
  off meanwhile, and the end is never planned before the break is over.
* The dashboard shows today's break and has **Pause (break)** / **Resume** buttons for a manual break.
* Browser mode cannot pause: the break stays inactive there and 8h 30m applies.

### Multiple ShiftTrack accounts

One dashboard login (the admin) can run the automation for **several ShiftTrack accounts**,
for example a few colleagues. This works in **API mode only**:

* **Settings → ShiftTrack accounts:** add, edit, test, disable, delete accounts and pick the *default*.
  Passwords are write-only, encrypted at rest with a key derived from `APP_SECRET_KEY`, and never returned.
  Each account keeps its own encrypted API token (`<DATA_DIR>/browser/accounts/<id>/api_token.enc`).
* **The Account selector in the header** (shown in API mode once there are two or more accounts) picks which
  account the dashboard shows and changes: its tracker, calendar, update list, windows, minimum hours,
  project defaults, updates and history. The dashboard also has an **All accounts today** overview.
* **Per account:** automation on/off, start/end windows, minimum work time, daily break, work days, Saturdays, calendar
  overrides, update list, fallback text, default form values (project), today's plan, API verification.
  **Global:** connection mode, AI consent and the browser field mapping.
* **Scheduler:** every active account gets its own random start/end moments and jobs. Jobs of different
  accounts run **in parallel**; jobs of the same account never overlap (a PostgreSQL advisory lock per account).
* **Browser mode is single-account:** only the default account is automated, and jobs for other accounts
  are refused. The Account selector is hidden.
* **Upgrading:** `SHIFTTRACK_USERNAME`/`SHIFTTRACK_PASSWORD` from `.env` become the *default* account on the
  first start (migration `0002_accounts`), and all existing settings, updates and history are moved onto it.
  After that the `.env` credentials are not read again; manage accounts in the dashboard. Each account needs
  one successful **Test login** before it can submit.

API calls choose the account with the `X-Account-Id: <account id>` header. Without the header, the default
account is used.

## 2. Prerequisites

* Docker Engine 24+ with the Compose v2 plugin (`docker compose version`).
  Install: <https://docs.docker.com/engine/install/>. On Linux, add your user to the `docker` group.
* About 3 GB of disk space (the backend image includes Chromium).
* A ShiftTrack account.

## 3. Setup

```bash
cp .env.example .env
chmod 600 .env
python3 -c "import secrets; print(secrets.token_urlsafe(48))"   # paste as APP_SECRET_KEY
```

Edit `.env`:

| Variable | Notes |
|---|---|
| `APP_SECRET_KEY` | **Required**, 32+ random characters. It signs dashboard sessions and encrypts the stored ShiftTrack browser session. If you change it, you have to log in again. |
| `ADMIN_USERNAME` / `ADMIN_PASSWORD` | The dashboard login, created on first start and stored as an Argon2 hash. Change it later under Settings. |
| `SHIFTTRACK_USERNAME` / `SHIFTTRACK_PASSWORD` | Your ShiftTrack email or employee ID, and password. They are read only from `.env`, never written to the database, logs or API responses. |
| `POSTGRES_PASSWORD` + `DATABASE_URL` | Use the same password in both. |
| `AUTO_SUBMIT` | `true` means End Session happens automatically. `false` means the end time only prepares a preview and waits for your approval. |
| `TRACKER_START_WINDOW` / `TRACKER_END_WINDOW` | The random daily windows, by default `09:50-10:00` and `18:00-18:30`. You can change them in the dashboard. |
| `TRACKER_MIN_WORK_MINUTES` | Default `510` (8h 30m). The session is never ended before this much time is tracked. |
| `NEXT_PUBLIC_API_URL`, `CORS_ORIGINS` | Default `/api/v1` (same origin as the dashboard) and `http://shifttrack.test,http://localhost:3000`. Change these only if the API lives on a different host. The API URL is built into the frontend, so rebuild after changing it. |
| `AI_*` | Optional, see section 7. |

`.env` is git-ignored. Never commit it.

## 4. Start, logs, stop

### Quick start (single command)

```bash
./run.sh                     # build if needed, start everything, wait until healthy
./run.sh status              # service status
./run.sh logs scheduler      # follow logs (omit the service for all)
./run.sh stop                # stop (containers and data are kept)
./run.sh mock                # safe trial against the local mock ShiftTrack
./run.sh help                # all commands
```

**Start automatically on boot** (installs a systemd service, asks for sudo once):

```bash
./run.sh install-autostart
systemctl status shifttrack-automation     # check it
./run.sh uninstall-autostart               # undo
```

**Custom domain** `http://shifttrack.test` (no port), sudo once:

```bash
./run.sh install-domain      # adds "127.0.0.1 shifttrack.test" to /etc/hosts + an Apache reverse-proxy site
./run.sh uninstall-domain    # undo
```

Apache (already on port 80) sends `/api` and `/health` to the backend and everything else to the
dashboard. The dashboard calls the API at the relative path `/api/v1`, so it works the same at
`http://shifttrack.test` and `http://localhost:3000`, where Next.js forwards `/api` to the backend.
The site file is `deploy/apache/shifttrack.test.conf`.

The service runs `./run.sh start --no-build` at every boot, before you log in. The machine still
has to be on by the tracker start window (09:50). A start missed by more than 45 minutes is not
done late.

### Plain Docker Compose

```bash
docker compose up -d --build        # first start: builds images, runs migrations, seeds the admin user
docker compose ps                   # all services should be "Up" and backend "healthy"
docker compose logs -f              # every service
docker compose logs -f backend scheduler
docker compose down                 # stop (data is kept in volumes)
```

Open **http://localhost:3000** and sign in with `ADMIN_USERNAME` / `ADMIN_PASSWORD`.

Ports are bound to `127.0.0.1` only. For remote access, put a TLS reverse proxy (Caddy, nginx) in
front. Then set `COOKIE_SECURE=true`, `CORS_ORIGINS` and `NEXT_PUBLIC_API_URL` to the public URLs, and
rebuild the frontend.

### Database and migrations

The backend runs `alembic upgrade head` on every start. To run it by hand:

```bash
docker compose exec backend alembic upgrade head
docker compose exec backend alembic current
docker compose exec backend alembic revision --autogenerate -m "describe change"   # after model changes
```

Tables: `daily_updates` (one per date, enforced by a unique index), `automation_executions`
(the full history, with step logs and screenshots), `application_settings` (non-secret settings
only) and `users`.

---

## 5. Try it safely first (mock ShiftTrack)

Run the whole flow against a local copy of the ShiftTrack login and work-update form before you
touch the real site:

```bash
docker compose -f docker-compose.yml -f docker-compose.mock.yml --profile mock up -d --build
```

The backend and scheduler now use `http://mock-shifttrack:8080/` (mock login:
`employee@example.com` / `mock-password`). Go back to the real site with:

```bash
docker compose -f docker-compose.yml -f docker-compose.mock.yml --profile mock down
docker compose up -d
```

> Settings such as "mapping verified" are stored in the database. If you verified the mapping
> against the mock, use **Settings → Field mapping → Revoke** (or **Reset to defaults**) before
> pointing at the real ShiftTrack. To start completely clean, run `docker compose down -v`, which
> **deletes all data**.

## 6. First-time setup in the dashboard

1. Sign in at http://localhost:3000.
2. **Dashboard → Diagnostics → Test connection / login.** This should show *connected*.
3. **Settings → Default ShiftTrack form values:**
   * `project`: part of your project's name as shown in the tracker's project list, for example `Manoj`
   * `billing_type`: `Non-Billable` or `Billable`
   * `non_billable_reason`: optional. If it's empty, the reason field is left blank.
4. **Settings → Tracker automation:** check the windows, the minimum hours, your work days and any
   leave dates. Then tick **Start and end my ShiftTrack tracker automatically**. You can also flip this
   on the dashboard ("Daily automation ON").
5. Optional: set a **fallback update text** (your own words). It is used only on days when you didn't
   write an update. If it's empty and there's no update, the session is **not** ended and the dashboard
   warns you.

The field mapping already matches the verified live flow. While the tracker is running, you can
check it at any time with **Preview End Session form** on an update. That fills the real form, takes
a screenshot, and never submits.

## 7. Daily use

* **Morning (automatic):** at a random moment in 09:50–10:00 the tracker is started. If you already
  started it yourself, or from the desktop app, nothing happens. A start missed by more than 45 minutes
  (for example, the machine was off) is *not* done late.
* **During the day:** open **Updates → New update** (or the dashboard's *Write today's update*). Write
  rough notes, click **Generate update**, and edit the final text (at least 50 characters).
  **Approve** it, or leave it. With `AUTO_SUBMIT=true` the scheduler approves it at the end time.
* **Evening (automatic):** at a random moment in 18:00–18:30 the scheduler:
  1. reads the live tracker. If **less than 8h 30m** is tracked, nothing is clicked, and the end is
     re-planned for when it will be reached, plus 1–4 random minutes. Retries stop at 23:30.
  2. opens End Session, fills the work update, reads it back and takes a screenshot
  3. clicks Submit. It reports success only on ShiftTrack's HTTP 2xx for `/web-tracker-update`.
     A server error counts as failed, and no evidence counts as **needs verification**, which blocks
     retries until you check ShiftTrack and click **Record result**.
* **Manually:** the update page has **Approve & end session**, with the same 8h 30m rule. The dashboard
  has **Check now**, **Start tracker now** and **Skip today (leave)**.
* **Calendar page:** the month view shows, for every day, whether the tracker will **▶ start** and
  **■ end**. The default rule is Mon–Fri plus the **2nd and 4th Saturdays**; the 1st, 3rd and 5th
  Saturdays and all Sundays are off (toggle which Saturdays at the top of the page). Click a day to set
  start only, end only, both (working day) or neither (leave), or reset it to the default. You can also
  **write that day's update in advance**: it is used automatically when the session ends that day.
* **My update list (Settings):** your own ready-made update texts, one per line. Every working day
  that has no update you wrote yourself gets one of them **at random** in the morning (never one used in
  the previous 10 days). It shows as "✎ auto" on the Calendar and you can still edit it. **Random from my
  list** on a calendar day re-rolls it.
* **Leave / holidays:** click the day on the Calendar and choose **Day off / leave**, or use **Skip
  today** on the dashboard. Choose your work
  days in Settings (Mon–Fri by default; add Saturday if you work alternate Saturdays and skip the off
  ones).

Everything is recorded in **History** (steps, screenshots, verification evidence), and the dashboard's
**ShiftTrack tracker** card shows the live tracked time, today's plan and any notes.

## 8. Safety rules (enforced in code)

* The session is never ended with less than the minimum tracked time.
* Only today's update can be submitted, and only once (unique per date, plus a row lock). One browser
  session at a time, through a PostgreSQL advisory lock shared by the API and the scheduler.
* No update and no fallback text means the session is not ended.
* An uncertain outcome blocks any retry until you record what ShiftTrack shows.
* The tracker is never started twice, and never started after today's session is already COMPLETED.

## 9. API

Every endpoint except health needs a session cookie (from `POST /api/v1/auth/login`) or a
`Authorization: Bearer` header. Cookie-authenticated writes must also send `X-Requested-With`
(CSRF protection).

```
GET  /health                      GET  /api/v1/health
POST /api/v1/auth/login | /logout | /change-password      GET /api/v1/auth/me
POST /api/v1/updates              GET  /api/v1/updates[?status=&limit=&offset=]
GET  /api/v1/updates/today        GET|PUT|DELETE /api/v1/updates/{id}
POST /api/v1/updates/generate     POST /api/v1/updates/{id}/approve | /revoke-approval
POST /api/v1/automation/login | /inspect-form | /fill | /run | /clear-session
POST /api/v1/automation/tracker/check | /tracker/start | /tracker/pause | /tracker/resume | /tracker/skip-today {"skip": bool}
GET  /api/v1/calendar?month=YYYY-MM     PUT /api/v1/calendar/{YYYY-MM-DD} {"start"?: bool, "end"?: bool, "reset"?: bool}
POST /api/v1/automation/submit/{update_id}
POST /api/v1/automation/verify/{update_id}   {"submitted": true|false}
GET  /api/v1/automation/status
GET  /api/v1/history[?execution_type=&status=&update_id=]   GET /api/v1/history/{id}[/screenshot?name=]
GET|PUT /api/v1/settings          GET /api/v1/shifttrack/config   POST /api/v1/shifttrack/test-connection
GET|POST /api/v1/accounts         GET|PUT|DELETE /api/v1/accounts/{id}   POST /api/v1/accounts/{id}/default
```

Account-scoped endpoints (updates, calendar, automation, history, settings, shifttrack) act on the account in
the `X-Account-Id` header, or on the default account when it is missing.

Browser jobs return `202 {execution_id}`. Poll `GET /api/v1/history/{execution_id}` until it is no
longer `running`. In `APP_ENV=development`, interactive docs are at `http://localhost:8000/docs`.

## 10. Tests

The tests run inside the backend image against a separate `<POSTGRES_DB>_test` database, and against
the **mock** ShiftTrack only. No real update is ever submitted.

```bash
docker compose up -d postgres
docker compose run --rm --no-deps backend pytest -q              # everything (~2 min)
docker compose run --rm --no-deps backend pytest -q -m "not browser"   # skip the Chromium tests
```

The suite covers:

* the generator (deterministic and AI with a mocked HTTP transport)
* security and config validation
* the API (auth, CSRF, CRUD, approval rules, submit preconditions, settings that must not leak secrets)
* database integration (migrations, unique date, advisory lock)
* Playwright end-to-end against a mock of the real Time Tracker drawer: login, session reuse, wrong
  password, OTP pause, inspection, a preview that never submits, verified End Session, duplicate
  blocking, server rejection, the uncertain outcome, billable hours
* the tracker (live-state parsing, start with project and type, non-billable reason)
* the 8h 30m rule (refused and re-planned, then ends once reached)
* the scheduler (random times inside the windows, stable plan, weekends and skipped dates, missed starts, full day)

## 11. Security notes

* Secrets live only in `.env`. They are validated at startup; production refuses placeholder or short
  secret keys.
* Every log line passes through a redaction filter that masks the configured secrets. Error messages
  are sanitised before they are stored.
* The ShiftTrack browser session (cookies) is encrypted with a key derived from `APP_SECRET_KEY`. It is
  never returned by the API, and **Settings → Clear stored ShiftTrack session** wipes it.
* Dashboard passwords use Argon2. Sessions are httpOnly, SameSite=Lax JWT cookies. Logins are
  rate-limited, CORS is limited to `CORS_ORIGINS`, and `X-Requested-With` is required on writes.
* PostgreSQL has no published port. Chromium is controlled over a pipe, with no remote-debugging port.
  Containers run as non-root.
* Navigation steps in the mapping can only use site-relative paths on `SHIFTTRACK_URL`.

## 12. Troubleshooting

| Symptom | Fix |
|---|---|
| Backend exits at start with a validation error | Read `docker compose logs backend`. It is usually `APP_SECRET_KEY` or `ADMIN_PASSWORD` (12+ characters), or an invalid `TRACKER_*_WINDOW`. |
| `password authentication failed` | `POSTGRES_PASSWORD` and `DATABASE_URL` don't match. If the volume was created with an old password, update `DATABASE_URL` or run `docker compose down -v` (this **deletes data**). |
| Dashboard shows network errors | `NEXT_PUBLIC_API_URL` must be reachable **from your browser**, and `CORS_ORIGINS` must contain the dashboard origin. Rebuild the frontend after changing them. |
| `Could not find … (tried: …)` | The ShiftTrack UI changed or the mapping is wrong. Run **Inspect form** and update the locators. |
| Start failed: "requires a Reason for Non-Billable" | Set `non_billable_reason` in Settings → Default form values. |
| End keeps being re-planned | Less than the minimum is tracked (breaks/pauses don't count). See the notes on the dashboard tracker card. |
| `manual_intervention_required` | ShiftTrack wants a CAPTCHA or OTP. Sign in by hand once with "Keep me signed in", or wait, then retry. |
| Login keeps failing after a password change | Update `.env`, run `docker compose up -d`, then **Clear stored ShiftTrack session**. |
| Status `needs_verification` | Check ShiftTrack, then open the update and click **Record result**. |
| `Another automation job is already running` | Only one browser session runs at a time. Wait, or check History. Jobs interrupted by a restart are marked failed after 15 minutes. |
| Chromium crashes | Make sure `shm_size` in `docker-compose.yml` is still set (1 GB). |
| Debug with a visible browser | Not possible inside Docker, which has no display. Run the backend on a desktop host with `BROWSER_HEADLESS=false`. |

## 13. Backups and restore

```bash
# Database
docker compose exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > backups/shifttrack-$(date +%F).dump
docker compose exec -T postgres sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists' < backups/shifttrack-YYYY-MM-DD.dump

# Screenshots + encrypted browser session (the appdata volume)
docker run --rm -v shifttrack-automation_appdata:/data -v "$PWD/backups":/b alpine tar czf /b/appdata-$(date +%F).tgz -C /data .
docker run --rm -v shifttrack-automation_appdata:/data -v "$PWD/backups":/b alpine tar xzf /b/appdata-YYYY-MM-DD.tgz -C /data
```

Keep `.env` (especially `APP_SECRET_KEY`) with your backups. Without it, the stored browser session
can't be decrypted, though you can simply log in again.

## 14. Project layout

```
backend/app/
  core/          config (validated .env), security, logging (redaction), database (+ advisory lock)
  api/v1/        endpoints: health, auth, updates, automation, shifttrack, history, settings
  models/ schemas/ repositories/
  services/      update_generator, update_service, shifttrack_service, automation_service,
                 history_service, settings_service
  automation/    mapping (field-mapping schema + defaults), browser_manager, session_manager,
                 authentication, navigation, form_detector, form_filler, submission, locators
  scheduler/     scheduler (worker process), jobs
backend/migrations/   Alembic
backend/tests/        pytest suite + mock_shifttrack/
frontend/             Next.js App Router: app/, components/, services/api.ts, hooks/, types/
```
