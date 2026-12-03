# Team Leave Tracker

Django 5.2 + PostgreSQL 18 + HTMX + Tailwind. Business rules live in `apps/leave/services.py`.
Every state change goes through a service function that checks `can()`, changes data inside a
transaction, and writes exactly one audit row with `log_action()`.

## Run it

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
copy .env.example .env              # dev defaults
.\db.ps1 init                       # first time only: project-local Postgres on port 5433 (data in .pgdata)
.\.venv\Scripts\python manage.py migrate
.\.venv\Scripts\python manage.py createcachetable   # used by the login rate limit
.\.venv\Scripts\python manage.py seed
.\.venv\Scripts\python manage.py runserver
```

Later sessions: `.\db.ps1 start`, then `runserver`. Stop the database with `.\db.ps1 stop`.
Reseed from scratch with `python manage.py seed --reset`. Run the tests with `python manage.py test`
(151 tests, about 6 minutes). In development the Django Debug Toolbar is on: set `DEBUG_TOOLBAR=false` to hide it.

### Demo accounts (password `leave-demo-2026`)

| Role | Username | Try |
| --- | --- | --- |
| Admin (HR) | `grace.hughes` | Reports, Manage, audit log, Django Admin |
| Manager | `tunde.bakare` | Approvals (has pending requests), team calendar |
| Employee | `amara.nwosu` | Dashboard, request / edit / cancel leave |
| Director | `folake.adewale` | Manages the team managers |

## Pages

| Section | URL | Who |
| --- | --- | --- |
| 2 · Dashboard (balances, coming up) | `/` | everyone |
| 2 · My requests (status tabs, edit, cancel) | `/leave/` | everyone |
| 1 · Request leave (live balance preview) | `/leave/request/` | everyone |
| Request detail + history | `/leave/<id>/` | owner, their manager, admins |
| 3 · Pending approvals (inline approve/reject) | `/approvals/` | managers, admins (`?scope=all`) |
| 4 · Team calendar (grid; list on phones) | `/calendar/` | employees: own team · managers: own + reports' teams · admins: any |
| 5 · Reports + CSV exports | `/reports/` | admins |
| 6 · Manage hub, start new year, audit log | `/manage/` | admins |
| 6 · Users, teams, leave types, allowances | `/admin/` | admins |

Pages someone may not open give 403. Someone else's leave request gives 404, so its existence isn't revealed.

## Rules implemented

- **Booking** (`validate_request`): end ≥ start, no start in the past, one calendar year, at least
  one working day, no overlap with your own pending/approved leave, enough balance (skipped for
  leave types with no limit). A Postgres exclusion constraint also blocks overlaps.
- **Edit** pending requests only, with every rule re-checked. Logs `update` with what changed.
- **Cancel** pending requests, or approved leave that hasn't started. The balance comes back. Logs `cancel`.
- **Approve/reject**: only the requester's manager or an admin, and never your own request (also a DB constraint).
  Approval re-checks balance and overlap. Rejecting needs a comment.
- **Allowances**: set or overridden in Django Admin through `set_allowance` (audited).
  **Start new year** copies each person's previous-year allowance, or the default if there isn't one.
  It's safe to run twice.
- **Audit**: one row per action, including changes made in Django Admin (users, teams, leave types,
  allowances). Users can be deactivated but not deleted, and leave requests are read-only in Django Admin.

## Performance

Every page uses a fixed number of queries (at most 12). A test proves query counts don't grow with
data. Report totals are calculated in SQL, and leave that crosses a month boundary is split by weekday
with `generate_series`. With the seed data every page loads in under 150 ms locally.

## Production

Set these environment variables (see `.env.example`):

| Variable | Notes |
| --- | --- |
| `DJANGO_DEBUG=false` | Turns on HTTPS redirect, secure cookies, HSTS (1 year), compressed static files |
| `DJANGO_SECRET_KEY` | Required: a long random value (50+ characters). The app refuses to start with the dev or `.env.example` key or a short one. Generate with `python -c "from django.core.management.utils import get_random_secret_key as k; print(k())"` |
| `DJANGO_ALLOWED_HOSTS`, `DJANGO_CSRF_TRUSTED_ORIGINS` | Your domain(s), e.g. `https://leave.example.com` |
| `DATABASE_URL` | Postgres with the `btree_gist` extension available |
| `DJANGO_BEHIND_PROXY=true` | If TLS ends at a proxy/load balancer. Trusts `X-Forwarded-Proto` / `-For` |
| `DJANGO_HSTS_PRELOAD=true` | Optional and hard to undo |
| `LOGIN_MAX_ATTEMPTS`, `LOGIN_LOCKOUT_SECONDS` | Login lockout, default 5 failures / 15 min per username+IP (20 per IP) |

Then run `migrate`, `createcachetable` and `collectstatic`, and serve with a WSGI server such as gunicorn.
`python manage.py check --deploy` passes with these settings.

### Render + Neon

Render web service (Python), with Postgres on Neon:

- **Build command:** `pip install -r requirements.txt && python manage.py collectstatic --noinput && python manage.py migrate && python manage.py createcachetable`
- **Start command:** `gunicorn config.wsgi:application --bind 0.0.0.0:$PORT --workers 2 --timeout 60`
- **Environment:** `PYTHON_VERSION=3.12.0`, `DATABASE_URL` (Neon's **direct** connection string, not the pooled `-pooler` one, ending in `?sslmode=require`), `DJANGO_DEBUG=false`, `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS=<app>.onrender.com`, `DJANGO_CSRF_TRUSTED_ORIGINS=https://<app>.onrender.com`, `DJANGO_BEHIND_PROXY=true`
- Demo data (optional, once): run `python manage.py seed` locally with `DATABASE_URL` set to the Neon string (Render's free plan has no shell).

**Still to do before going live:** Tailwind and HTMX are loaded from CDNs. Switch to a Tailwind build
and a local copy of HTMX.

## Open decisions (plan section 8)

Each is currently implemented as below and is easy to change.

| Question | Current behaviour | Where to change it |
| --- | --- | --- |
| Half days? | Not offered, but days are stored with one decimal place | form + `count_working_days` |
| Carry-over of unused leave? | No. Start new year copies the *allowance*, not unused days | `services.start_new_year` |
| Does pending leave count against the balance? | Yes | `Balance.used` |
| Sick leave capped at 10 or just tracked? | Capped (it has an allowance) | set its default allowance to empty for "tracked only" |
| Who approves the top manager's / HR's leave? | Director has no manager, so only admins can approve their leave. HR admins report to the director | set `manager` in Django Admin |

Also not decided: public holidays still count as working days.
