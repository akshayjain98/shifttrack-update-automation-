# ShiftTrack Daily Update Automation

A self-hosted tool that turns rough daily notes into a clean work update and fills it into
[ShiftTrack](https://shifttrack.in/). It submits only after you approve, and it reports success only
when ShiftTrack confirms it.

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

## 1. What was verified on the real ShiftTrack (and what wasn't)

ShiftTrack is a React (MUI) single-page app. Before writing any automation I checked the following:

* **Login page: checked on the live site.** I rendered `https://shifttrack.in/login` in Playwright.
  It has `input#email` ("Email or Employee ID"), `input#password`, a "Keep me signed in" checkbox and
  a "Sign In" submit button. The public bundle has no CAPTCHA or SSO on login.
* **Work-update form: taken from ShiftTrack's public JavaScript bundle.** It has these fields:
  *Work* = Project | Learning, *Type* = Billable | Non-Billable, Project / Skill selects, *Hours*, a
  free-text update with a **50-character minimum** (`#update`), optional *Client Chat*, the API path
  `/work-update`, and the success toast "Work update added Successfully".
* **Not verified: the page and button that open this form for an employee after login.** Seeing them
  needs real credentials. The default mapping guesses an "Add Work Update" button on the dashboard.

So the form **field mapping** is configuration, not code, and it ships **unverified**. While it is
unverified, **every submission (manual or automatic) is refused**. Section 6 covers the one-time
verification.

> ShiftTrack's update is one free-text field, not separate Yesterday/Today/Blockers fields. The
> dashboard keeps your notes in those three sections and sends the combined final text to the
> update field. Hours, project and work type come from per-update values or from defaults in Settings.

---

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
| `AUTO_SUBMIT` | `false` by default. Section 8 explains how it works. |
| `DAILY_SCHEDULE` | Cron in `APP_TIMEZONE`. The default `0 17 * * 1-5` means 5 PM on weekdays. You can change it in the dashboard. |
| `NEXT_PUBLIC_API_URL`, `CORS_ORIGINS` | Change these only if you serve the app on another host or port. The API URL is built into the frontend, so rebuild after changing it. |
| `AI_*` | Optional, see section 7. |

`.env` is git-ignored. Never commit it.

## 4. Start, logs, stop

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

## 6. Connect to the real ShiftTrack (one-time verification)

1. **Dashboard → Test connection / login.** Chromium logs in with the `.env` credentials and stores
   the session encrypted in the `appdata` volume. The result appears with a screenshot.
   * If ShiftTrack shows a CAPTCHA, OTP or other human check, the run stops with status
     `manual_intervention_required`. The tool never tries to bypass these checks. Sign in once in a
     normal browser (and use "Keep me signed in"), then try again.
2. **Dashboard → Inspect daily update form.** The tool logs in, records every control and button on
   the landing page, runs the configured navigation, then records the form. It takes two screenshots.
   The result lists:
   * buttons and links that look like the work-update entry point (`update_navigation_candidates`)
   * every form control with its id, name, label, role and whether it is required
   * suggested mapping entries
3. **Settings → Field mapping.** Adjust the JSON to match what the inspection found. You'll usually
   change the `navigation` steps and maybe a few locators. Each locator is a list of candidates, and
   the first one that is visible wins:
   ```json
   {"candidates": [{"css": "textarea#update"}, {"role": "button", "name": "Add Work Update"},
                   {"label": "Hours", "exact": true}, {"placeholder": "Work update"}]}
   ```
   Field types: `text`, `textarea`, `select`, `mui_select` (click, then pick a `role=option`),
   `autocomplete`, `radio` (picked by its label), `checkbox`, `date` (`date_mode`: fill, verify or
   skip). Field sources: `content`, `date`, `form_value`, `literal`. A `when` condition shows a field
   only for one value of another field (for example, Project vs Learning).
4. **Settings → Default form values.** Set `project` (or `skill`), `hours` and the others. Project and
   skill must match the option text in ShiftTrack **exactly**.
5. Create today's update, then click **Fill form (preview)**. The form is filled and read back, and a
   screenshot is saved. **Nothing is submitted.**
6. If the screenshot looks right, click **Settings → Mark as verified**. Changing the mapping later
   resets this flag automatically.

## 7. Daily use

1. **Updates → New update.** Write rough notes, one item per line.
2. **Generate update.**
   * By default (`AI_ENABLED=false`), a deterministic formatter only fixes bullets, capitalisation and
     punctuation. It never adds or removes items.
   * With `AI_ENABLED=true`, `AI_PROVIDER` set to `anthropic` or `openai` (`openai` covers any
     OpenAI-compatible endpoint, such as Ollama through `AI_BASE_URL`), plus `AI_MODEL` and
     `AI_API_KEY`, **and** consent granted under Settings → AI rewriting, an LLM rewrites the notes.
     Its prompt forbids inventing or exaggerating work. If the call fails or the output is malformed,
     it falls back to the deterministic formatter. Without that consent, no notes leave your machine.
3. Edit the **final content**. ShiftTrack needs at least 50 characters.
4. **Fill form (preview)** to see exactly what will be entered (optional, but recommended).
5. **Approve & submit**, then confirm. Before clicking Submit, the backend checks all of these:
   * the update is approved, and the content hasn't changed since approval (any edit revokes it)
   * the mapping is verified
   * the update date is **today** in `APP_TIMEZONE`, because ShiftTrack records the current day
   * no other submission is running or already done for that date (a unique date in the database, a
     row lock, and a PostgreSQL advisory lock so the API and scheduler can never drive two browsers
     for the account at once)
   * every required field has a value, and what the form shows matches what was entered
   * optionally, ShiftTrack doesn't already list an entry for the date (`duplicate_check` in the mapping)
6. **How success is decided.** A click is not enough. The update counts as submitted only if
   ShiftTrack answers the matching `/work-update` request with HTTP 2xx, or shows the success message.
   * HTTP 4xx/5xx → **failed**. You can retry.
   * No evidence either way → **needs verification**. Retrying is blocked until you check ShiftTrack
     and click **Record result** on the update.

## 8. Scheduling and automatic submission

On each scheduled run, the scheduler:

1. takes today's update (it skips if there is none; it never invents content)
2. generates the final text if it's still empty
3. then, depending on the settings:
   * **`AUTO_SUBMIT=false` (default):** fills the form for a preview, sets the status to
     `pending_approval`, and **waits for you**
   * **`AUTO_SUBMIT=true` and mapping verified:** submits and verifies automatically

Turn the schedule on or off, and change the cron, from the dashboard or Settings. The scheduler
re-reads them every minute and publishes a heartbeat and the next run time, which the dashboard shows.

To run the same pipeline immediately, use **Dashboard → Run today's pipeline now** or
`POST /api/v1/automation/run`.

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
POST /api/v1/automation/submit/{update_id}
POST /api/v1/automation/verify/{update_id}   {"submitted": true|false}
GET  /api/v1/automation/status
GET  /api/v1/history[?execution_type=&status=&update_id=]   GET /api/v1/history/{id}[/screenshot?name=]
GET|PUT /api/v1/settings          GET /api/v1/shifttrack/config   POST /api/v1/shifttrack/test-connection
```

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
* Playwright end-to-end: login, session reuse, wrong password, OTP pause, inspection, a fill that never
  submits, verified submit, duplicate blocking, server rejection, the uncertain outcome
* the scheduler (cron/timezone, disabled, waits for approval, auto-submit once a day only)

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
| Backend exits at start with a validation error | Read `docker compose logs backend`. It is usually `APP_SECRET_KEY` or `ADMIN_PASSWORD` (12+ characters), or an invalid `DAILY_SCHEDULE`. |
| `password authentication failed` | `POSTGRES_PASSWORD` and `DATABASE_URL` don't match. If the volume was created with an old password, update `DATABASE_URL` or run `docker compose down -v` (this **deletes data**). |
| Dashboard shows network errors | `NEXT_PUBLIC_API_URL` must be reachable **from your browser**, and `CORS_ORIGINS` must contain the dashboard origin. Rebuild the frontend after changing them. |
| `Could not find … (tried: …)` | The ShiftTrack UI changed or the mapping is wrong. Run **Inspect form** and update the locators. |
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
