# Rentbook

Booking, payment and invoicing platform for Atglace Event Rental LLC (DFW area).
Stack: Django 5.2, HTMX, Alpine.js, Tailwind (django-tailwind-cli), django-unfold admin,
PostgreSQL 16, Celery + Redis. See
[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) for the project rules.

## Setup with Docker

```bash
cp .env.example .env
```

Edit `.env`: set `SECRET_KEY` and a private `ADMIN_URL` (it must not be `admin/`).
`.env.example` is set up for production (`config.settings.prod`, `DEBUG=False`); the
development `docker-compose.yml` overrides both to the dev settings for you.

```bash
docker compose up -d
docker compose exec web python manage.py migrate
docker compose exec web python manage.py createsuperuser
docker compose exec web python manage.py tailwind build
```

- Site: http://localhost:8000/
- Health check: http://localhost:8000/health/
- Admin: http://localhost:8000/ plus the value of `ADMIN_URL`

While editing templates, rebuild CSS automatically:

```bash
docker compose exec web python manage.py tailwind watch
```

## Demo in GitHub Codespaces

Everything runs in the Codespace, so nothing needs installing on your machine.

1. On GitHub, open the repository, choose **Code > Codespaces > Create codespace** on the
   branch you want to show. The dev container uses the default Codespaces image with Docker.
2. When the terminal is ready, run:

   ```bash
   ./scripts/demo.sh
   ```

   It creates `.env` from `.env.example` if there is none (development settings,
   `DEBUG=True`, a generated `SECRET_KEY`, `ADMIN_URL=staff-portal/`), starts the containers,
   waits for the database, migrates, builds the CSS, then loads the catalogue and the demo
   data. It prints the URLs and logins at the end. Run it again any time: an existing `.env`
   is kept, and nothing is duplicated.
3. Open the **Ports** tab and click the globe beside port 8000 (**Atglace demo**). Ports are
   private by default, so only you can open it; right-click the port and set visibility to
   Public to show someone else.

Logins (staff area at `/staff-portal/`):

| Role | Username | Password | Can do |
|---|---|---|---|
| Owner | `owner` | `demo1234` | Everything |
| Crew | `crew` | `demo1234` | Crew schedule, mark delivered and returned |

### What the demo data holds

`python manage.py seed_demo` (the script runs it for you) loads the 20 items in
`atglace-content/items.md`, imports their photos from `atglace-content/photos`, sets the home hero
and founder photos, and sets placeholder DFW prices and confirmed stock on every item (the owner
sets real prices in the dashboard). It also creates three delivery zones with real DFW ZIP codes, four packages, and
15 bookings in the next three weeks covering held, deposit paid, paid, delivered, returned and
needs attention, with cities, delivery and pickup times, crew notes and payments. Customers are
fictional and use `@demo.example` emails. It creates no reviews, and it writes rows directly, so
no invoice, email or text is sent for them.

- It refuses to run unless `DEBUG` is on. `--no-photos` skips the photo import.
- Items from an older demo catalogue are switched off, not deleted.
- Prices, stock, zones and packages are reset to the demo values on each run. Demo bookings are
  created once and left alone afterwards, so event dates do not move on later runs.
- Delivered and returned bookings fall on today, because a booking is only delivered on its
  event day.

### Other hosts and tunnels

Only `config/settings/dev.py` knows about these; production settings are untouched.

| Variable | Effect |
|---|---|
| `CODESPACES` | When set (Codespaces sets it, and `demo.sh` copies it into `.env`), allows `.app.github.dev` and trusts `https://*.app.github.dev` |
| `DEV_EXTRA_HOSTS` | Comma-separated hosts added to `ALLOWED_HOSTS` |
| `DEV_CSRF_ORIGINS` | Comma-separated origins added to `CSRF_TRUSTED_ORIGINS` (for example `https://demo.example.com`). `demo.sh` sets it to `https://localhost:8000,https://*.app.github.dev` |

### Importing item photos

```bash
docker compose exec web python manage.py import_photos atglace-content/photos --dry-run
docker compose exec web python manage.py import_photos atglace-content/photos
```

Name each file `<item-slug>[-<option>]-<number>.jpg`, for example `chiavari-chair-gold-1.jpg`.
Every photo goes through the image pipeline (rotation, metadata stripping, sizes and formats).
The first photo of an item without a main photo becomes its main photo and decides whether the
item is shown as a studio shot (white corners, shown whole on a white tile) or a scene shot
(fills the frame). Files imported before are skipped by their hash, so the command is safe to
run again. Photos can later be replaced from the dashboard under Back office, Item photos.

## Tests and linting

```bash
docker compose exec web pytest
docker compose exec web ruff check .
docker compose exec web ruff format .
```

## Setup without Docker

Requires Python 3.12+, PostgreSQL 16 and Redis running locally.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
```

In `.env`, point `DATABASE_URL` and `REDIS_URL` at `localhost` instead of `db` and `redis`,
and set `DJANGO_SETTINGS_MODULE=config.settings.dev` and `DEBUG=True`.

```bash
python manage.py migrate
python manage.py tailwind build
python manage.py runserver
celery -A config worker --loglevel=info
celery -A config beat --loglevel=info
```

## Settings

`config/settings/base.py` holds shared settings, `dev.py` is for local work and `prod.py`
turns on HTTPS redirect, secure cookies, HSTS and hashed static files. Select one with
`DJANGO_SETTINGS_MODULE` (`manage.py` defaults to dev, `wsgi.py` and `asgi.py` to prod).
Everything configurable comes from environment variables, listed in `.env.example`.
The dev settings refuse to start when `DEBUG` is off, so they can never serve production.

## Production

Production runs on one VPS with `docker-compose.prod.yml`: gunicorn, the Celery worker and
Beat, Postgres, Redis and Caddy (automatic HTTPS, static and media files). The step-by-step
server guide, including updates, logs, restarts, backups and restores, is
[docs/DEPLOY.md](docs/DEPLOY.md). In short:

```bash
sudo bash scripts/server/01-harden.sh        # firewall, fail2ban, SSH, swap, time zone
sudo bash scripts/server/02-install-docker.sh
cp .env.production.example .env              # then fill it in
bash scripts/server/03-deploy.sh             # build, migrate, collectstatic, start, health check
sudo bash scripts/server/04-install-backups.sh
```

The image uses `config.settings.prod` and `requirements.txt` only. The Tailwind CSS is built
into the image at `docker build` time; `03-deploy.sh` runs `migrate` and `collectstatic`.
`.dockerignore` keeps `.env`, `.git` and local caches out of the image: settings and
secrets come from `.env` at run time. Every production variable is listed, with comments,
in `.env.production.example`.

Set `SENTRY_DSN` in `.env` to report errors to Sentry (Django, Celery and every
`logger.exception`); leave it empty to switch Sentry off.

### Reverse proxy (Caddy)

Caddy runs as the `caddy` service on the host network and serves the domains in `DOMAIN`
(see `Caddyfile`). Traffic runs Cloudflare → Caddy (443) → gunicorn (127.0.0.1:8000).
gunicorn listens on localhost only, so it is never reachable from outside the VPS; Django
trusts `X-Forwarded-Proto` (`SECURE_PROXY_SSL_HEADER`) because only Caddy can reach it.
Caddy serves `/static/` (with WhiteNoise's precompressed files, hashed names cached for a
year) and `/media/` straight from the shared volumes, and overwrites `CF-Connecting-IP`
with the visitor's IP it trusts (Cloudflare's address ranges only), so
`CLIENT_IP_HEADER=CF-Connecting-IP` cannot be faked by going around Cloudflare.

## Staff screens and roles

The admin home (`ADMIN_URL`) is the owner dashboard. Next to it, under the same URL:
`calendar/` (month and week), `crew/` (today's crew schedule, `crew/<YYYY-MM-DD>/` for a
day) and `crew/<date>/run-sheet.pdf`. They are read-only views; "Mark delivered" and
"Mark returned" call the booking lifecycle services, with the same override-note rules as the
admin. On phones a bottom tab bar (Home, Calendar, Bookings, Crew, Payments) replaces the
desktop sidebar.

Three groups are created by a data migration (`apps/dashboard/migrations/0001_staff_groups.py`;
the lists are in `apps/dashboard/roles.py`). Give a person the group in More > People and they can
sign in; **Staff status** follows the groups by itself, and goes off when they leave the last one.
Superusers are not affected. A page outside someone's role says so and links back. Usernames are saved in lowercase and capitals do not matter at
sign-in.

| | Owner | Office | Crew |
|---|---|---|---|
| Dashboard, calendar, quick switches | yes | dashboard and calendar; no switches | no (opening the admin home goes to the crew schedule) |
| Bookings | everything | view, add and change, including lines | read-only, no prices, no payments |
| Customers | everything | yes (they are on the booking) | phone only if the switch allows it |
| Recording payments (Zelle, Cash App, bank) | yes | yes | no |
| Refunds, resolving mismatched payments | yes | **no** | no |
| Tax exemption, site settings | yes | **no** | no |
| Resolve a booking that needs attention | yes | yes | no |
| Crew schedule, run sheet, mark delivered or returned | yes | yes | **yes** |
| Catalogue, inventory, invoices, notifications | everything | view (office can also issue invoices) | no |

Owner always holds every permission, including ones added later (it is topped up after each
`migrate`). Run `manage.py migrate dashboard zero` then `migrate` to reset the groups to these
defaults.

Two site-setting switches control what Crew see: **Crew sees customer phone** (default on) and
**Crew sees money** (default off: balance to collect and caution held). They apply to the crew
schedule, the run sheet and the booking detail page. Owner and Office always see both. The
dashboard's Quick switches card also holds Online booking, Text reminders and Wind alerts (wind
alerts are a setting only for now). Every change is written to the site settings history with
who made it and when.

A flagged booking is cleared with **Resolve** (dashboard row or booking page). The note, who and
when go in the booking's log. It is refused while a payment mismatch or a refund is still pending,
or stock is still short.

Delivery and pickup times live on the booking: **Delivery time**, **Pickup date** (empty means
the event date) and **Pickup time**. A stop with no time shows the setup-by time, or "Time TBC",
and is listed last.

## Front end assets

HTMX and Alpine.js are vendored in `static/js/` and Montserrat (500 and 700, Latin subset)
in `static/fonts/`, so no third-party hosts are contacted. Tailwind source is
`assets/css/source.css` and the built `static/css/tailwind.css` is not committed.
