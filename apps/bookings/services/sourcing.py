"""Units rented in from other vendors when a booking needs more than the owner owns.

The availability engine works out what her own stock cannot cover
(availability.own_stock_shortfalls); sync_needs keeps one SourcingNeed per
booking line in step with that after every change to stock or bookings.
Everything else here is for the owner's screens: marking a need arranged,
received or returned with the vendor's details, the lists, and the cost.
"""

from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone

from apps.bookings.models import MANUAL_PAYMENT_CHOICES, Booking, BookingLogEntry, SourcingNeed
from apps.bookings.services import availability
from apps.catalogue.models import ItemVariant
from apps.core import site_settings

S = SourcingNeed.Status
URGENT_DAYS = 3
ALERT_KIND = "owner_sourcing"

# A hold that lapses within this window and is not waiting for a Zelle, Cash App or bank
# deposit payment is a cart still at checkout (HOLD_MINUTES, or the Stripe Checkout
# session), not a real booking yet. Staff holds (ADMIN_HOLD_HOURS) and card bookings whose
# ACH payment is clearing (ACH_HOLD_DAYS) last far longer.
CART_HOLD_WINDOW = timedelta(hours=2)

# The next step the owner can take from each status.
NEXT_STATUS = {
    S.NEEDED: S.ARRANGED,
    S.ARRANGED: S.RECEIVED,
    S.RECEIVED: S.RETURNED,
}
# Statuses the owner may set from each status: forward one or more steps, or one step back
# to undo a mistaken tap. A need that is no longer needed can also be cancelled.
ALLOWED = {
    S.NEEDED: {S.ARRANGED, S.RECEIVED, S.CANCELLED},
    S.ARRANGED: {S.NEEDED, S.RECEIVED, S.RETURNED, S.CANCELLED},
    S.RECEIVED: {S.ARRANGED, S.RETURNED},
    S.RETURNED: {S.RECEIVED},
    S.CANCELLED: set(),
}
FILTERS = (
    ("needed", "Needed", (S.NEEDED,)),
    ("arranged", "Arranged", (S.ARRANGED,)),
    ("received", "Received", (S.RECEIVED,)),
    ("returned", "Returned to vendor", (S.RETURNED,)),
)
DEFAULT_FILTER = "needed"


class SourcingError(ValueError):
    """Raised when a need cannot be changed as asked."""


def _lock_variants(variant_ids):
    """Lock the variant rows in primary-key order, as lock_and_check does."""
    list(
        ItemVariant.objects.select_for_update()
        .filter(pk__in=list(variant_ids))
        .order_by("pk")
        .values_list("pk", flat=True)
    )


def sync_needs(variant_ids, today=None):
    """Bring the open sourcing needs for these variants in step with the shortfalls.

    A new shortfall creates a need; a changed one updates its quantity. When a
    shortfall goes away (a booking was cancelled, expired or cut down, or stock
    came back), a need still marked needed is cancelled, and one the owner has
    already arranged or received is kept and flagged no_longer_needed. Needs of
    events already past, and of bookings already returned, are left alone. Runs
    in its own atomic block with the variant rows locked, so it is safe to call
    from inside a caller's transaction.
    Returns the number of needs created, changed or cancelled. The owner is
    alerted about bookings whose needs are new or grew (see alert_owner).
    """
    variant_ids = set(variant_ids)
    if not variant_ids:
        return 0
    today = today or timezone.localdate()
    changed = 0
    with transaction.atomic():
        _lock_variants(variant_ids)
        shortfalls = availability.own_stock_shortfalls(variant_ids, today=today)
        open_needs = {
            (need.booking_id, need.variant_id): need
            for need in SourcingNeed.objects.select_for_update()
            .filter(variant_id__in=variant_ids, status__in=SourcingNeed.OPEN_STATUSES)
            .filter(event_date__gte=today)
            .exclude(booking__status=Booking.Status.RETURNED)
        }
        event_dates = dict(
            Booking.objects.filter(pk__in={booking_id for booking_id, _ in shortfalls}).values_list(
                "pk", "event_date"
            )
        )
        resized = set()
        for key, quantity in shortfalls.items():
            need = open_needs.pop(key, None)
            booking_id, variant_id = key
            if need is None:
                SourcingNeed.objects.create(
                    booking_id=booking_id,
                    variant_id=variant_id,
                    quantity=quantity,
                    event_date=event_dates[booking_id],
                )
                resized.add(booking_id)
                changed += 1
                continue
            fields = []
            if need.quantity != quantity:
                need.quantity = quantity
                fields.append("quantity")
                resized.add(booking_id)
                if need.status != S.NEEDED:
                    need.quantity_changed = True
                    fields.append("quantity_changed")
            if need.no_longer_needed:
                need.no_longer_needed = False
                fields.append("no_longer_needed")
            if need.event_date != event_dates[booking_id]:
                need.event_date = event_dates[booking_id]
                fields.append("event_date")
            if fields:
                need.save(update_fields=[*fields, "updated_at"])
                changed += 1
        for need in open_needs.values():
            if need.status == S.NEEDED:
                need.status = S.CANCELLED
                need.save(update_fields=["status", "updated_at"])
                changed += 1
            elif not need.no_longer_needed:
                need.no_longer_needed = True
                need.save(update_fields=["no_longer_needed", "updated_at"])
                changed += 1
        alert_owner(resized)
    return changed


def sync_booking(booking):
    """sync_needs for every variant on booking and every variant it has a need for."""
    variant_ids = set(booking.items.values_list("variant_id", flat=True))
    variant_ids |= set(
        booking.sourcing_needs.filter(status__in=SourcingNeed.OPEN_STATUSES).values_list(
            "variant_id", flat=True
        )
    )
    return sync_needs(variant_ids)


def cart_hold_q(now=None):
    """Bookings that are only a customer's card or bank cart still at checkout."""
    now = now or timezone.now()
    return (
        Q(booking__status=Booking.Status.HELD)
        & ~Q(booking__payment_choice__in=MANUAL_PAYMENT_CHOICES)
        & Q(booking__hold_expires_at__lte=now + CART_HOLD_WINDOW)
    )


def awaiting_payment(booking):
    """True when the booking is held for a Zelle, Cash App or bank deposit payment."""
    return (
        booking.status == Booking.Status.HELD and booking.payment_choice in MANUAL_PAYMENT_CHOICES
    )


def listed_needs(now=None):
    """Needs the owner works from: open or returned, of real bookings (not carts)."""
    return (
        SourcingNeed.objects.exclude(status=S.CANCELLED)
        .exclude(cart_hold_q(now))
        .select_related("booking", "variant__item")
    )


def clean_filter(value):
    return value if value in {key for key, *_ in FILTERS} else DEFAULT_FILTER


def needs_page(filter_key, now=None, limit=100):
    """Needs for one filter chip, soonest event first; past events drop off Needed and Arranged."""
    now = now or timezone.now()
    statuses = next(statuses for key, _, statuses in FILTERS if key == filter_key)
    needs = listed_needs(now).filter(status__in=statuses)
    if filter_key in ("needed", "arranged"):
        needs = needs.filter(event_date__gte=timezone.localdate(now) - timedelta(days=1))
    if filter_key == "returned":
        needs = needs.order_by("-event_date", "-pk")
    return list(needs[:limit])


def filter_counts(now=None):
    """{filter key: how many needs it lists}, in one query."""
    now = now or timezone.now()
    recent = Q(event_date__gte=timezone.localdate(now) - timedelta(days=1))
    return listed_needs(now).aggregate(
        needed=_count(Q(status=S.NEEDED) & recent),
        arranged=_count(Q(status=S.ARRANGED) & recent),
        received=_count(Q(status=S.RECEIVED)),
        returned=_count(Q(status=S.RETURNED)),
    )


def _count(condition):
    return Count("pk", filter=condition)


@dataclass
class AttentionNeed:
    need: SourcingNeed
    urgent: bool
    awaiting_payment: bool

    @property
    def message(self):
        if self.need.no_longer_needed:
            return "No longer needed: let the vendor know"
        if self.need.quantity_changed:
            return f"Now {self.need.quantity} needed: check with the vendor"
        return ""


def attention_needs(now=None, limit=6):
    """(rows, total) for the Items to source card: needs still to arrange, or flagged.

    Soonest event first; urgent when the event is within URGENT_DAYS days.
    """
    now = now or timezone.now()
    today = timezone.localdate(now)
    needs = (
        listed_needs(now)
        .filter(event_date__gte=today)
        .filter(Q(status=S.NEEDED) | Q(no_longer_needed=True) | Q(quantity_changed=True))
    )
    total = needs.count()
    rows = [
        AttentionNeed(
            need=need,
            urgent=(need.event_date - today).days <= URGENT_DAYS,
            awaiting_payment=awaiting_payment(need.booking),
        )
        for need in needs[:limit]
    ]
    return rows, total


def booking_needs(booking):
    """The booking's needs the owner should see: everything but cancelled ones."""
    return list(booking.sourcing_needs.exclude(status=S.CANCELLED).select_related("variant__item"))


def cost_of(needs):
    """The vendor cost of needs, counting only those not cancelled."""
    return sum(
        (need.cost for need in needs if need.cost is not None and need.status != S.CANCELLED),
        Decimal("0.00"),
    )


def cost_summary(month_start, month_after, today):
    """Vendor cost for events in [month_start, month_after) and for events from today on.

    Cancelled needs never count. One query.
    """
    totals = SourcingNeed.objects.exclude(status=S.CANCELLED).aggregate(
        month=Sum("cost", filter=Q(event_date__gte=month_start, event_date__lt=month_after)),
        upcoming=Sum("cost", filter=Q(event_date__gte=today)),
    )
    return {key: value or Decimal("0.00") for key, value in totals.items()}


def _clean_phone(value):
    return " ".join((value or "").split())[:30]


def update_need(
    need_id,
    *,
    status=None,
    vendor_name=None,
    vendor_phone=None,
    cost=None,
    notes=None,
    by=None,
    clear_cost=False,
):
    """Save the owner's changes to one need: its status and the vendor's details.

    Setting the status it already has is not an error, so a repeated tap is
    harmless. Moves not in ALLOWED are refused. Any saved change clears the
    quantity_changed flag, since the owner has seen the new quantity. The
    change is written to the booking's history.
    """
    with transaction.atomic():
        need = (
            SourcingNeed.objects.select_for_update().select_related("variant__item").get(pk=need_id)
        )
        if need.status == S.CANCELLED:
            raise SourcingError("This need was cancelled and cannot be changed.")
        fields = set()
        notes_log = []
        if status is not None and status != need.status:
            if status not in ALLOWED[need.status]:
                raise SourcingError(
                    f"A need that is {need.get_status_display().lower()} cannot be marked "
                    f"{S(status).label.lower()}."
                )
            if status == S.CANCELLED and not need.no_longer_needed:
                raise SourcingError("Only a need that is no longer needed can be cancelled.")
            notes_log.append(f"{need.get_status_display()} → {S(status).label}")
            need.status = status
            fields.add("status")
        for name, value in (
            ("vendor_name", vendor_name),
            ("vendor_phone", _clean_phone(vendor_phone) if vendor_phone is not None else None),
            ("notes", notes),
        ):
            if value is not None and value.strip() != getattr(need, name):
                setattr(need, name, value.strip())
                fields.add(name)
        if clear_cost and need.cost is not None:
            need.cost = None
            fields.add("cost")
        elif cost is not None and cost != need.cost:
            if cost < 0:
                raise SourcingError("The vendor cost cannot be negative.")
            need.cost = cost
            fields.add("cost")
        if not fields:
            return need
        need.quantity_changed = False
        need.updated_by = by
        fields |= {"quantity_changed", "updated_by", "updated_at"}
        need.save(update_fields=sorted(fields))
        detail = "; ".join(notes_log) or "Vendor details updated"
        BookingLogEntry.objects.create(
            booking_id=need.booking_id,
            action=BookingLogEntry.SOURCING,
            note=f"Sourcing {need.quantity} × {need.variant}: {detail}.",
            by=by,
        )
    return need


# Owner alerts


def is_urgent(event_date, today=None):
    """True when the event is URGENT_DAYS days away or sooner (and not past)."""
    today = today or timezone.localdate()
    return 0 <= (event_date - today).days <= URGENT_DAYS


def _is_real_booking(booking, now):
    """True for a booking that holds stock and is more than a cart still at checkout."""
    if booking.status in (
        Booking.Status.DEPOSIT_PAID,
        Booking.Status.PAID,
        Booking.Status.DELIVERED,
    ):
        return True
    if booking.status != Booking.Status.HELD or booking.hold_expires_at is None:
        return False
    if booking.hold_expires_at <= now:
        return False
    return (
        booking.payment_choice in MANUAL_PAYMENT_CHOICES
        or booking.hold_expires_at > now + CART_HOLD_WINDOW
    )


def _open_needs(booking):
    return SourcingNeed.objects.filter(booking=booking, status__in=SourcingNeed.OPEN_STATUSES)


def alert_lines(booking):
    """One "3 × Popcorn machine" line for each item of the booking still to source."""
    lines = []
    needs = _open_needs(booking).filter(status=S.NEEDED).select_related("variant__item")
    for need in needs.order_by("variant_id"):
        variant = need.variant
        name = variant.item.name if variant.name == "Default" else str(variant)
        lines.append(f"{need.quantity} × {name}")
    return lines


def alert_still_applies(booking, now=None):
    """A queued alert is still worth sending: switch on, real booking, something to source."""
    now = now or timezone.now()
    return (
        site_settings.sourcing_alerts_enabled()
        and _is_real_booking(booking, now)
        and booking.event_date >= timezone.localdate(now)
        and _open_needs(booking).filter(status=S.NEEDED).exists()
    )


def alert_owner(booking_ids, now=None):
    """Alert the owner once per booking whose open needs are new or grew since she was told.

    One message per booking lists every item to source, on the owner's alert channels
    (email, and SMS and WhatsApp when owner alerts are on, held back in quiet hours),
    with URGENT when the event is URGENT_DAYS days away or sooner. Carts still at
    checkout are left until they become real bookings: call this again then. Each
    need remembers the quantity she was told about, under its row lock, so a repeated
    call sends nothing; a smaller quantity is remembered too, so growing back alerts
    again. With the owner's switch off nothing is sent, but the quantities are still
    remembered, so turning it on does not send old news. Returns how many were queued.
    """
    from apps.notifications.services import dispatch

    now = now or timezone.now()
    booking_ids = set(booking_ids)
    if not booking_ids:
        return 0
    enabled = site_settings.sourcing_alerts_enabled()
    sent = 0
    with transaction.atomic():
        for booking in Booking.objects.filter(pk__in=booking_ids).order_by("pk"):
            if not _is_real_booking(booking, now) or booking.event_date < timezone.localdate(now):
                continue
            needs = list(_open_needs(booking).select_for_update().order_by("pk"))
            grew = any(need.quantity > need.alerted_quantity for need in needs)
            for need in needs:
                if need.alerted_quantity != need.quantity:
                    need.alerted_quantity = need.quantity
                    need.save(update_fields=["alerted_quantity", "updated_at"])
            if grew and enabled and any(need.status == S.NEEDED for need in needs):
                suffix = str(int(now.timestamp() * 1_000_000))
                if dispatch.queue(booking, ALERT_KIND, suffix):
                    sent += 1
    return sent


def alert_booking(booking):
    """alert_owner for one booking, once it may have stopped being a cart (paid, or held)."""
    return alert_owner([booking.pk])
