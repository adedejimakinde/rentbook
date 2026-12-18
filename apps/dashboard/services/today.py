"""The Today screen: what needs the owner now, today's deliveries and pickups, and the week.

Read-only. Each attention card names one problem and one action. Times are in the business
time zone (settings.TIME_ZONE).
"""

from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from apps.bookings.models import Booking
from apps.bookings.services import requests as request_service
from apps.dashboard.services import overview
from apps.dashboard.services.format import dollars

ZERO = Decimal("0.00")
WEEK_OWED_STATUSES = (
    Booking.Status.HELD,
    Booking.Status.DEPOSIT_PAID,
    Booking.Status.PAID,
    Booking.Status.DELIVERED,
)

# Attention kind -> (title, icon, tone, action)
# action: "reply" and "resolve" open a small form on the card; "balance" sends the pay link;
# "payments", "items", "tax" and "open" go to the right part of the booking.
CARD_STYLES = {
    "request": ("Customer request", "mail", "brand", "reply"),
    "mismatch": ("Payment problem", "credit-card", "danger", "payments"),
    "failed_refund": ("Refund failed", "credit-card", "danger", "payments"),
    "stock": ("Short on stock", "alert", "warning", "items"),
    "override": ("Check delivery note", "truck", "warning", "resolve"),
    "tax": ("Check tax certificate", "shield", "warning", "tax"),
    "overdue": ("Balance unpaid", "dollar", "danger", "balance"),
    "other": ("Needs a look", "info", "warning", "resolve"),
    "hold": ("Hold ending soon", "clock", "warning", "open"),
}
ACTION_LABELS = {
    "reply": "Reply",
    "resolve": "Mark resolved",
    "balance": "Send balance link",
    "payments": "Check payments",
    "items": "See items",
    "tax": "Check certificate",
    "open": "Open booking",
}


@dataclass
class AttentionCard:
    kind: str
    booking: Booking
    text: str
    request: object = None

    @property
    def title(self):
        return CARD_STYLES[self.kind][0]

    @property
    def icon(self):
        return CARD_STYLES[self.kind][1]

    @property
    def tone(self):
        return CARD_STYLES[self.kind][2]

    @property
    def action(self):
        return CARD_STYLES[self.kind][3]

    @property
    def action_label(self):
        return ACTION_LABELS[self.action]

    @property
    def action_url(self):
        """Where a link action goes; reply, resolve and balance post a form instead."""
        detail = reverse("dashboard:booking", args=[self.booking.pk])
        if self.action == "payments":
            return f"{detail}?section=payments"
        if self.action == "items":
            return f"{detail}?section=items"
        if self.action == "tax":
            return reverse("admin:bookings_booking_ledger", args=[self.booking.pk, "tax-exemption"])
        return detail


@dataclass
class WeekNumbers:
    start: object
    end: object
    bookings: int
    received: Decimal
    balance_due: Decimal


@dataclass
class Today:
    today: object
    greeting: str
    summary: str
    cards: list = field(default_factory=list)
    jobs: list = field(default_factory=list)
    week: WeekNumbers = None


def _card_text(kind, booking, today):
    when = booking.event_date.strftime("%a, %b %-d")
    if kind == "overdue":
        return f"{dollars(booking.m_balance)} still due. Event {when}."
    if kind == "stock":
        return f"Too few units after a damage report or stock change. Event {when}."
    if kind == "hold":
        ends = timezone.localtime(booking.hold_expires_at).strftime("%a %-I:%M %p")
        return f"Not paid yet. The hold ends {ends}. Event {when}."
    if kind == "other":
        return "Flagged for a check. Open the booking to see why."
    return overview.ATTENTION_REASONS[kind]


def attention_cards(now=None):
    """Customer requests first, then flagged bookings oldest first, then holds ending soon."""
    now = now or timezone.now()
    today = timezone.localdate(now)
    cards = [
        AttentionCard(
            "request",
            item.booking,
            f"{item.get_kind_display()} request: \u201c{item.message}\u201d",
            request=item,
        )
        for item in request_service.open_requests()
    ]
    flagged = overview.flagged_bookings(now)
    short = overview.short_bookings(today)
    short_ids = {booking.pk for booking in short}
    shown = set()
    for booking in flagged:
        if booking.needs_attention:
            kind = overview.attention_kind(booking, short_ids)
            cards.append(AttentionCard(kind, booking, _card_text(kind, booking, today)))
            shown.add(booking.pk)
    for booking in short:
        if booking.pk not in shown:
            cards.append(AttentionCard("stock", booking, _card_text("stock", booking, today)))
            shown.add(booking.pk)
    holds = sorted(
        (b for b in flagged if b.status == Booking.Status.HELD and b.hold_expires_at),
        key=lambda b: b.hold_expires_at,
    )
    cards.extend(
        AttentionCard("hold", b, _card_text("hold", b, today)) for b in holds if b.pk not in shown
    )
    return cards


def build(now=None, *, show_money=True):
    """Everything on Today for the moment now."""
    now = now or timezone.now()
    today = timezone.localdate(now)
    week_start = today - timedelta(days=today.weekday())
    week_end = week_start + timedelta(days=6)
    window = overview.window_bookings(min(week_start, today), max(week_end, today))
    jobs = overview.jobs_on(today, window)
    if not show_money:
        for job in jobs:
            job.tags = overview.job_tags(job.stop, show_money=False)
    this_week = [
        b for b in window if overview.is_live(b, now) and week_start <= b.event_date <= week_end
    ]
    received, _ = overview.payment_totals(week_start, week_end + timedelta(days=1))
    week = WeekNumbers(
        start=week_start,
        end=week_end,
        bookings=len(this_week),
        received=received,
        balance_due=sum((b.m_balance for b in this_week if b.status in WEEK_OWED_STATUSES), ZERO),
    )
    return Today(
        today=today,
        greeting=overview.greeting(now),
        summary=overview.day_summary(jobs),
        cards=attention_cards(now),
        jobs=jobs,
        week=week,
    )
