# Development handbook

How this project is built and the rules it follows. Read it before changing code. Setup,
the demo and the staff roles are in the [README](../README.md), servers are in
[DEPLOY.md](DEPLOY.md) and the visual design is in
[design/DESIGN-SYSTEM.md](design/DESIGN-SYSTEM.md).

## Contents

1. [Project brief](#project-brief)
2. [Stack](#stack)
3. [Project layout](#project-layout)
4. [General rules](#general-rules)
5. [Availability and bookings](#availability-and-bookings)
6. [Payments](#payments)
7. [Frontend](#frontend)
8. [Design rules](#design-rules)
9. [Performance budget](#performance-budget)
10. [Security](#security)
11. [Testing](#testing)
12. [Code quality and workflow](#code-quality-and-workflow)
13. [Commands](#commands)

## Project brief

A booking, payment and invoicing platform for Atglace Event Rental LLC, an event rentals
business in the Dallas-Fort Worth area, for parties, weddings, corporate, school and church
events. The catalogue has five categories, in this order: Bounce Houses & Inflatables, Chairs &
Tables, Tents, Decorations & Backdrops, and Add-ons (the photo booth and treat machines, which
also fill the "Goes well with" shelf on item pages).

Customers browse the catalogue, pick an event date, location and items, get an instant quote
(with delivery and setup fees by zone, and sales tax), pay a deposit or the full amount, and
receive an invoice automatically. They can return to their bookings through a one-time sign-in
link, without an account. Staff manage bookings, inventory, sourcing, payments and deliveries
from the staff area.

Users: customers (individuals, event planners, churches, organisations) and three staff roles:
owner, office and crew (`apps/dashboard/roles.py`).

Currency is USD. The time zone is the business's own, set once by the `TIME_ZONE` environment
variable (default `America/Chicago`) and never hard-coded elsewhere.

All the features planned for launch are on `main`: catalogue, availability, quotes and
booking, payments, invoices and receipts, staff dashboard, inventory, notifications, customer
sign-in, sourcing from vendors, and production deployment. Advertising and analytics tracking
is not built. Wind alerts exist as a switch only.

## Stack

- Python 3.12, Django 5.2 LTS
- HTMX for server-driven interactivity, Alpine.js for small client-side behaviour only
- Tailwind CSS through `django-tailwind-cli` (standalone binary, no Node.js)
- Custom staff dashboard (`apps/dashboard`) alongside Django Admin with the `django-unfold`
  theme
- PostgreSQL 16
- Celery with Redis for background jobs (emails, texts, PDFs, photo processing); Celery Beat
  for scheduled jobs. Redis is also the cache
- Stripe (Checkout and webhooks) for cards and ACH
- WeasyPrint for PDF invoices, receipts and run sheets
- Resend (through `django-anymail`) for transactional email, Twilio for SMS and WhatsApp
- Sentry for error tracking
- Docker Compose for local development and for production on a VPS, with gunicorn behind Caddy
  and Cloudflare in front

Do not add React, Vue, Next.js, a separate single-page frontend or Node.js build tooling.
Agree any new dependency with the project owner first.

## Project layout

```
config/            settings/ (base.py, dev.py, prod.py), urls.py, celery.py, sentry.py, wsgi.py, asgi.py
apps/
  core/            shared models and utilities, site settings, site pages (home, about, faq, contact)
  catalogue/       categories, items, variants, photos, packages
  inventory/       stock adjustments: damaged and under-repair units
  bookings/        bookings, availability engine, quotes, cart and checkout, sourcing, lifecycle
  payments/        payment ledger, Stripe, manual payments, caution deposits, refunds
  invoices/        invoice and receipt numbering and PDFs
  notifications/   email, SMS and WhatsApp messages and reminders
  customers/       My bookings: one-time sign-in links and customer booking pages
  dashboard/       staff screens: today, calendar, crew schedule, bookings, items, sourcing, settings
templates/         base template and shared components; app templates live in apps/<app>/templates/<app>/
assets/css/        Tailwind source (source.css); the built static/css/tailwind.css is not committed
static/            HTMX, Alpine.js, fonts, brand images
atglace-content/   the catalogue text and photos loaded by seed_catalogue and the photo import
docs/              this handbook, the deploy guide and the approved designs
scripts/           demo.sh and the server scripts
tests/             cross-app tests and browser audits; app tests live in apps/<app>/tests/
```

## General rules

- Business logic lives in each app's `services` (a `services.py` module or a `services/`
  package), not in views, templates or model `save()` methods. Views stay thin.
- Views are function-based, with HTMX partials where a page updates in place.
- Money is `DecimalField(max_digits=10, decimal_places=2)` in USD. Never use floats for money.
- Datetimes are timezone-aware. Event dates are `DateField`.
- Every model has `created_at` and `updated_at`, from the abstract `TimeStampedModel` in
  `apps/core/models.py`.
- Background jobs that follow from a database change are queued after commit
  (`apps/core/queue.py`).
- The owner's switches are read only through `apps/core/site_settings.py`, and every change to
  them is logged with who made it and when.
- Write clear names and short docstrings. No commented-out code.

## Availability and bookings

These rules are critical: breaking one sells stock the business cannot supply.

### Own stock

- The owner's own units are never promised to two bookings at once.
- Availability is calculated only in `apps/bookings/services/availability.py`.
- Anything that reserves stock runs inside `transaction.atomic()` and goes through
  `lock_and_check`, which locks the variant rows with `select_for_update()` in primary-key
  order. Where a booking row is locked too, lock it before the variants.
- Damaged and under-repair units are never counted as stock.
- A booking ties up its units for the event date plus `BOOKING_BUFFER_DAYS` on each side.
- Online quotes and bookings need `MIN_NOTICE_HOURS` of notice. Staff bookings do not.
- Holds expire by themselves and release their stock: `HOLD_MINUTES` for an online checkout,
  `MANUAL_PAY_HOLD_HOURS` while waiting for a manual payment, `ACH_HOLD_DAYS` while a bank
  payment clears and `ADMIN_HOLD_HOURS` for a hold placed by staff. A lapsed hold stops
  counting at once; a job that runs every minute marks it expired.

### Hidden stock and sourcing from vendors

The **Hide stock from customers** switch (`hide_stock_from_customers`) is on by default.

While it is on:

- Customers never see stock counts or availability wording. They pick a date to see prices.
- An item marked **Can source from vendors** (`can_source_from_vendors`, on by default) is
  never refused for lack of stock. The booking is taken, and the units the owner's stock
  cannot cover are rented in from other vendors.
- An item that cannot be sourced keeps the stock limit. When it is short, customers see only
  "Not available on this date".

While it is off, customers see live availability and every booking is capped at own stock.

Shortfalls are tracked as follows:

- Own stock goes to bookings in the order they were made. What is left over is a shortfall
  (`availability.own_stock_shortfalls`).
- `apps/bookings/services/sourcing.py` keeps one `SourcingNeed` per booking line in step with
  the shortfalls. Call `sync_needs` or `sync_booking` after any change to stock or to a
  booking's lines, date or status.
- A need moves through needed, arranged, received and returned. One that is already arranged
  or received is flagged, not deleted, when it is no longer needed.
- The owner is alerted once when a real booking has items to source, and again only if the
  quantity grows. Carts still at checkout do not trigger alerts.

### Booking lifecycle

Staff move a booking's status or change its lines only through
`apps/bookings/services/lifecycle.py`, which checks the payment ledger first.

## Payments

These rules are critical: breaking one loses money or records money that never arrived.

- The success page never marks a booking paid. It is read-only and shows what has been
  recorded so far.
- Card and ACH payments are recorded from a signature-verified Stripe webhook. As a safety net
  for missed webhooks, scheduled jobs and a staff action ask Stripe's API directly and record
  what it confirms. Nothing the browser sends can mark a payment as received.
- Verify the webhook signature on every request. Handlers are idempotent: each event id is
  stored in the same transaction as the changes it causes. Events that match no payment are
  kept and retried.
- Amounts are always calculated on the server from the booking. A charge that does not match is
  flagged for staff, not accepted silently.
- Never store card data. Use Stripe Checkout.
- Manual payments (Zelle, Cash App, bank deposit) are recorded by the owner or office staff,
  with amount, date and reference.
- All money movements go through the ledger (`apps/payments/services/ledger.py`), which locks
  the booking row first. Money that does not fit a clean status change is kept on the ledger
  and the booking is flagged **Needs attention**.
- Refunds and resolving mismatched payments are for the owner only. Caution deposits are
  tracked separately from rental money.

## Frontend

- Mobile-first. Pages work from 320px wide; the approved designs are drawn at 390px.
- Pages stay light: no large JavaScript bundles and no libraries beyond HTMX and Alpine.js
  without agreement. Both are self-hosted and loaded with `defer`.
- No third-party CSS frameworks, icon fonts or UI libraries. Use inline SVG icons.
- HTMX partial templates are named `_partial_name.html`. Return small partials, never full
  pages.
- Photos go through the image pipeline (`apps/catalogue/services/images.py`) and the
  `{% picture %}` tag, which give AVIF, WebP and JPEG at 400, 600, 800 and 1200px, `width` and
  `height`, lazy loading and a placeholder, so the layout never jumps. Pass `eager=True` only
  for the first screen, and preload the hero image only.
- Accessible markup: a label on every input, alt text on images, WCAG AA contrast.
- No tracking scripts are installed. If any are added, load them only after the page is
  interactive (on `load` or the first interaction) and update the privacy page first.

## Design rules

[design/DESIGN-SYSTEM.md](design/DESIGN-SYSTEM.md) is the source of truth, with the tokens in
`design/tokens.json` and the approved screens beside it. The rules that matter most:

- Use only the colours, radii, shadows and spacing defined as tokens in
  `assets/css/source.css`.
- One primary action per screen, in `accent`. Everything else is a `brand` outline or a text
  button.
- Montserrat is the only typeface. It is self-hosted as two WOFF2 files (500 and 700, Latin
  subset) with `font-display: swap`, a system font fallback, and only the 500 file preloaded.
- No text under 12px. Form controls use 16px text so iPhones do not zoom.
- Tap targets are at least 44 by 44px.
- No sideways scrolling, overlap or clipped text from 320px phones to 1280px desktops. Sticky
  bars respect the iPhone safe areas.
- Motion is CSS plus a few lines of JavaScript, and respects `prefers-reduced-motion`.
- Copy is warm, clear and local: short sentences, real details, no hype.

## Performance budget

The site must work on slow 3G. Every public page stays within this budget on a first visit;
check it before calling a page done.

| Resource | Budget |
|---|---|
| Total page weight | under 500 KB |
| HTML document | under 50 KB (compressed) |
| CSS | under 30 KB (compressed) |
| JavaScript (excluding deferred tracking) | under 50 KB (compressed) |
| Hero or largest image | under 100 KB |
| Web fonts | Montserrat only, 2 weights at most |
| HTMX partial responses | under 15 KB |

Targets on Lighthouse mobile: Performance 90 or more, Largest Contentful Paint under 2.5 s on
4G and under 4 s on slow 3G, Cumulative Layout Shift under 0.1.

- Paginate lists: 12 items on catalogue pages, 24 photos in the gallery. Never load everything
  at once.
- Use `select_related` and `prefetch_related` to avoid N+1 queries. A catalogue page uses no
  more than 10 database queries.
- Whole pages are not cached, because they show the visitor's own cart and event date. Shared
  lookups, such as the site settings and which sections have content, are cached in Redis.
- Static files have hashed names and are cached for a year in production.
- After building or changing a public page, report its weight, number of requests and query
  count in the pull request, and flag anything over budget.

## Security

- Secrets come from environment variables only (`django-environ`). Never commit `.env`. New
  variables are added to `.env.example` and `.env.production.example`.
- Production runs with `DEBUG=False`, secure cookies, HSTS and an HTTPS redirect. The only
  exception is the temporary IP-only test mode in [DEPLOY.md](DEPLOY.md).
- CSRF protection stays on for every form. The Stripe webhook is exempt and relies on its
  signature.
- The staff area is not at `/admin/`; its address comes from `ADMIN_URL`.
- Customer links are signed or single-use, and they expire. Sign-in gives the same answer
  whether or not the person has a booking, and is rate-limited.
- Give staff the least access they need through the role groups, and check permissions on the
  server, not only in templates.

## Testing

- Use `pytest` and `pytest-django`, with `factory_boy` for test data.
- Every change to bookings, availability or payments ships with tests, including the edge
  cases: overlapping dates, simultaneous checkouts, duplicate webhooks, failed payments.
- Run the full suite before calling a task done.
- The browser audits check every page for sideways scrolling, tap targets, text size and
  contrast: `tests/test_responsive.py` and `tests/test_staff_responsive.py` in Chromium, and
  `tests/test_ios_safari.py` in WebKit with iPhone profiles.
- `tests/test_actions_menu.py` opens the staff Actions menu at phone widths in both browsers.
- A browser audit is **skipped**, not failed, when its browser is missing. The development
  image includes Chromium only, so read the skip list and install WebKit
  (`playwright install --with-deps webkit`) for a complete run.

## Code quality and workflow

- Format with `ruff format` and lint with `ruff check`. Fix every lint error before finishing.
- Keep migrations small and give them meaningful names.
- Start a feature with a short plan: the models, services, views, templates and tests it
  touches.
- Build one feature at a time. It is finished when it works and the tests pass. Agree the next
  one with the project owner before starting it.
- Use conventional commit messages, for example `feat(bookings): add availability check`.
- In the pull request, say what changed and list anything that needs a decision.

## Commands

```bash
docker compose up -d                       # start Postgres, Redis, web, worker and beat
docker compose exec web python manage.py migrate
docker compose exec web python manage.py createsuperuser
docker compose exec web python manage.py tailwind watch
docker compose exec web pytest
docker compose exec web ruff check .
docker compose exec web ruff format .
```
