"""Building blocks for Today and More > Money: jobs, attention flags and money totals.

Read-only: nothing here changes data. Times are in the business time zone
(settings.TIME_ZONE), so "today" and "this month" roll over at local midnight.
"""

from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.db.models import Exists, F, OuterRef, Q, Sum
from django.db.models.functions import Coalesce, Greatest, Least
from django.utils import timezone

from apps.bookings.models import Booking
from apps.bookings.services import availability, payment_terms
from apps.catalogue.models import ItemVariant
from apps.dashboard.services import stops as stop_service
from apps.dashboard.services.format import dollars
from apps.dashboard.services.money import MONEY, ZERO, with_money
from apps.dashboard.services.status import SCHEDULED_STATUSES
from apps.payments.models import Payment

ZERO_DOLLARS = Decimal("0.00")
OWED_STATUSES = (Booking.Status.DEPOSIT_PAID, Booking.Status.PAID)
HOLD_WARNING = timedelta(hours=24)


def day_bounds(day):
    """The aware start of day and of the next day, in the business time zone."""
    zone = timezone.get_current_timezone()
    start = timezone.make_aware(datetime.combine(day, time.min), zone)
    return start, timezone.make_aware(datetime.combine(day + timedelta(days=1), time.min), zone)


def month_bounds(day):
    """First day of day's month and of the next month."""
    first = day.replace(day=1)
    following = (first + timedelta(days=32)).replace(day=1)
    return first, following


def greeting(now):
    hour = timezone.localtime(now).hour
    if hour < 12:
        return "Good morning"
    return "Good afternoon" if hour < 18 else "Good evening"


@dataclass
class JobRow:
    stop: stop_service.Stop
    city: str
    tags: list = field(default_factory=list)


@dataclass
class AttentionRow:
    booking: Booking
    reason: str


@dataclass
class MoneySummary:
    """The month's money for More > Money."""

    month_start: object
    month_after: object
    received_month: Decimal
    still_owed: Decimal
    caution_held: Decimal


def payment_totals(first_day, day_after):
    """Rental money received from first_day up to day_after, and caution held now, in one query."""
    start, _ = day_bounds(first_day)
    end, _ = day_bounds(day_after)
    rental_net = F("amount") - Least(F("refunded_amount"), F("amount"))
    caution_net = F("caution_amount") - Greatest(F("refunded_amount") - F("amount"), ZERO)
    received = Q(kind__in=Payment.RENTAL_KINDS) & Q(
        status__in=(Payment.Status.SUCCEEDED, Payment.Status.REFUNDED)
    )
    released = Q(kind__in=Payment.CAUTION_RELEASE_KINDS, status=Payment.Status.SUCCEEDED)
    totals = Payment.objects.annotate(counted_at=Coalesce("received_at", "created_at")).aggregate(
        received=Sum(
            rental_net,
            filter=received & Q(counted_at__gte=start, counted_at__lt=end),
            output_field=MONEY,
        ),
        caution_in=Sum(caution_net, filter=received, output_field=MONEY),
        caution_out=Sum("amount", filter=released, output_field=MONEY),
    )
    caution_held = (totals["caution_in"] or ZERO_DOLLARS) - (totals["caution_out"] or ZERO_DOLLARS)
    return totals["received"] or ZERO_DOLLARS, caution_held


def still_owed(today):
    """What upcoming confirmed bookings still owe on their rental totals."""
    upcoming = with_money(Booking.objects.filter(event_date__gte=today, status__in=OWED_STATUSES))
    return upcoming.aggregate(owed=Sum("m_balance", output_field=MONEY))["owed"] or ZERO_DOLLARS


ATTENTION_REASONS = {
    "mismatch": "Stripe charged a different amount. Resolve it.",
    "failed_refund": "Refund failed at Stripe. Check and resend.",
    "stock": "Stock short after a damage report.",
    "override": "Delivered with an override note. Check it.",
    "tax": "Tax exemption requested. Verify certificate.",
    "overdue": "Balance unpaid after its due date. Follow up.",
    "other": "Needs a look.",
}


def attention_kind(booking, short_ids):
    """Which kind of problem a flagged booking has, where the data says so."""
    if booking.has_mismatch:
        return "mismatch"
    if booking.has_failed_refund:
        return "failed_refund"
    if booking.pk in short_ids:
        return "stock"
    if booking.delivery_override_note:
        return "override"
    if booking.tax_exempt_requested and not booking.tax_exempt:
        return "tax"
    if payment_terms.is_overdue(booking):
        return "overdue"
    return "other"


def _attention_reason(booking, short_ids):
    """Why a booking needs attention, in a short sentence."""
    return ATTENTION_REASONS[attention_kind(booking, short_ids)]


REFUND_KINDS = (
    Payment.Kind.RENTAL_REFUND,
    Payment.Kind.CAUTION_REFUND,
)


def job_tags(stop, *, show_money=True):
    """Status tags for one stop: (label, tone) pairs such as Paid, Collect $240, Inspect."""
    booking = stop.booking
    tags = []
    if stop.done:
        tags.append(("Delivered" if stop.is_delivery else "Returned", "muted"))
        return tags
    if show_money and booking.m_balance > 0:
        tags.append((f"Collect {dollars(booking.m_balance)}", "danger"))
    elif show_money:
        tags.append(("Paid", "success"))
    if not stop.is_delivery and booking.m_caution_held > 0:
        tags.append(("Inspect", "warning"))
    return tags


def short_bookings(today):
    """Upcoming bookings left short on stock by damage or stock changes."""
    return availability.bookings_left_short(
        ItemVariant.objects.filter(booking_items__booking__event_date__gte=today).values("pk"),
        today=today,
    )


def attention_rows(now=None):
    """The Needs attention rows alone (used to refresh the card after a booking is resolved)."""
    now = now or timezone.now()
    needing = [b for b in flagged_bookings(now) if b.needs_attention]
    short_ids = {b.pk for b in short_bookings(timezone.localdate(now))} if needing else set()
    return [AttentionRow(b, _attention_reason(b, short_ids)) for b in needing]


def flagged_bookings(now):
    """Bookings that need attention, or whose hold lapses within 24 hours, oldest first."""
    return list(
        with_money(Booking.objects.all())
        .annotate(
            has_mismatch=Exists(
                Payment.objects.filter(
                    booking=OuterRef("pk"),
                    status=Payment.Status.PENDING,
                    mismatch_flagged_at__isnull=False,
                )
            ),
            has_failed_refund=Exists(
                Payment.objects.filter(
                    booking=OuterRef("pk"),
                    status=Payment.Status.FAILED,
                    kind__in=REFUND_KINDS,
                )
            ),
        )
        .filter(
            Q(needs_attention=True)
            | Q(
                status=Booking.Status.HELD,
                hold_expires_at__gt=now,
                hold_expires_at__lte=now + HOLD_WARNING,
            )
        )
        .order_by("updated_at", "pk")
    )


def window_bookings(first_day, last_day):
    """Scheduled bookings with an event or pickup between the two days, with their money."""
    return list(
        with_money(
            Booking.objects.filter(status__in=SCHEDULED_STATUSES).filter(
                Q(event_date__range=(first_day, last_day))
                | Q(pickup_date__range=(first_day, last_day))
            )
        ).order_by("event_date", "pk")
    )


def jobs_on(day, bookings):
    """The day's deliveries and pickups, in time order, with city and status tags."""
    cities = stop_service.CityLookup()
    return [
        JobRow(stop=stop, city=cities.city(stop.booking), tags=job_tags(stop))
        for stop in stop_service.stops_on(day, bookings)
    ]


def money_summary(now=None):
    """Money received this month, still owed on upcoming bookings, and caution held."""
    now = now or timezone.now()
    today = timezone.localdate(now)
    month_start, month_after = month_bounds(today)
    received, caution_held = payment_totals(month_start, month_after)
    return MoneySummary(
        month_start=month_start,
        month_after=month_after,
        received_month=received,
        still_owed=still_owed(today),
        caution_held=caution_held,
    )


def is_live(booking, now):
    """A held booking whose hold has lapsed no longer counts as a booking."""
    if booking.status != Booking.Status.HELD:
        return True
    return bool(booking.hold_expires_at and booking.hold_expires_at > now)


def day_summary(jobs):
    """The one-line summary under the greeting."""
    deliveries = sum(1 for job in jobs if job.stop.is_delivery)
    pickups = len(jobs) - deliveries
    on_site = {job.stop.booking.pk: job.stop.booking.m_balance for job in jobs if not job.stop.done}
    to_collect = sum((balance for balance in on_site.values() if balance > 0), ZERO_DOLLARS)
    if not deliveries and not pickups:
        return "No deliveries or pickups today."
    delivery_words = "1 delivery" if deliveries == 1 else f"{deliveries} deliveries"
    pickup_words = "1 pickup" if pickups == 1 else f"{pickups} pickups"
    line = f"{delivery_words} and {pickup_words} today."
    if to_collect > 0:
        line += f" {dollars(to_collect)} to collect on site."
    return line
