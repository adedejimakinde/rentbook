"""Availability engine: the only place stock availability is calculated.

A booking ties up its units from BOOKING_BUFFER_DAYS before the event date to
BOOKING_BUFFER_DAYS after it. A variant is available on a date when, on every
day the new booking would tie units up, stock in service exceeds the units
already tied up by other bookings.

While the owner hides stock from customers, an item she can source from other
vendors is never refused for lack of stock: the booking is taken and the units
her own stock cannot cover are worked out by own_stock_shortfalls, which the
sourcing service turns into SourcingNeeds. Items she cannot source keep the
stock limit.
"""

from collections import defaultdict
from datetime import datetime, time, timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from apps.bookings.models import Booking, BookingItem
from apps.catalogue.models import ItemVariant
from apps.core import site_settings
from apps.inventory.services import out_of_service_by_variant

STOCK_HOLDING_STATUSES = (
    Booking.Status.HELD,
    Booking.Status.DEPOSIT_PAID,
    Booking.Status.PAID,
    Booking.Status.DELIVERED,
)


class Shortage:
    """One variant that cannot be supplied in the requested quantity."""

    def __init__(self, variant, requested, available):
        self.variant = variant
        self.requested = requested
        self.available = available

    def __str__(self):
        return f"{self.variant}: requested {self.requested}, only {self.available} available"


class InsufficientStockError(Exception):
    """Raised when one or more variants are short for the requested date."""

    def __init__(self, event_date, shortages):
        self.event_date = event_date
        self.shortages = shortages
        details = "; ".join(str(shortage) for shortage in shortages)
        super().__init__(f"Not enough stock on {event_date:%b %d, %Y}. {details}.")


class EventDateError(ValueError):
    """Raised when an event date is in the past or too soon to deliver for."""


def notice_problem(event_date, now=None):
    """Why event_date cannot be booked online, or "" if it can.

    The event day must start (midnight in the business's time zone) at least
    MIN_NOTICE_HOURS from now. Staff booking in the admin are not held to this.
    """
    now = now or timezone.now()
    if event_date < timezone.localdate(now):
        return f"{event_date:%b %d, %Y} is in the past. Choose a future event date."
    day_starts = timezone.make_aware(datetime.combine(event_date, time.min))
    if day_starts - now < timedelta(hours=settings.MIN_NOTICE_HOURS):
        return (
            f"{event_date:%b %d, %Y} is too soon: we need {settings.MIN_NOTICE_HOURS} "
            "hours' notice before the event day."
        )
    return ""


def _buffer_days():
    return settings.BOOKING_BUFFER_DAYS


def _holds_stock(now):
    """Filter for booking items whose booking currently ties up stock."""
    return Q(
        booking__status__in=(
            Booking.Status.DEPOSIT_PAID,
            Booking.Status.PAID,
            Booking.Status.DELIVERED,
        )
    ) | Q(booking__status=Booking.Status.HELD, booking__hold_expires_at__gt=now)


def _peak_booked(variant_ids, event_date, exclude_booking_id=None):
    """Return {variant_id: most units tied up on any day a booking on event_date needs}."""
    buffer = _buffer_days()
    rows = BookingItem.objects.filter(
        _holds_stock(timezone.now()),
        variant_id__in=variant_ids,
        booking__event_date__range=(
            event_date - timedelta(days=2 * buffer),
            event_date + timedelta(days=2 * buffer),
        ),
    )
    if exclude_booking_id is not None:
        rows = rows.exclude(booking_id=exclude_booking_id)
    rows = rows.values("variant_id", "booking__event_date").annotate(total=Sum("quantity"))

    booked_by_event_date = defaultdict(dict)
    for row in rows:
        booked_by_event_date[row["variant_id"]][row["booking__event_date"]] = row["total"]

    peaks = {}
    for variant_id, by_date in booked_by_event_date.items():
        peak = 0
        for offset in range(-buffer, buffer + 1):
            day = event_date + timedelta(days=offset)
            in_use = sum(
                total for other, total in by_date.items() if abs((other - day).days) <= buffer
            )
            peak = max(peak, in_use)
        peaks[variant_id] = peak
    return peaks


def _available(variants, event_date, exclude_booking_id=None):
    """Return {variant_id: available units}, clamped at zero, for loaded variants."""
    variant_ids = [variant.pk for variant in variants]
    out_of_service = out_of_service_by_variant(variant_ids)
    booked = _peak_booked(variant_ids, event_date, exclude_booking_id)
    return {
        variant.pk: max(
            0,
            variant.stock_quantity - out_of_service.get(variant.pk, 0) - booked.get(variant.pk, 0),
        )
        for variant in variants
    }


def sourcing_enabled():
    """True when stock is hidden from customers, so extra units can come from vendors."""
    return site_settings.hide_stock()


def can_source(variant, enabled=None):
    """True when units of variant beyond the owner's stock can be rented from vendors.

    variant.item must be loaded. enabled is sourcing_enabled(), passed in by
    callers that check many variants.
    """
    enabled = sourcing_enabled() if enabled is None else enabled
    return enabled and variant.item.can_source_from_vendors


def short_variant_ids(variants, wanted, event_date):
    """Ids of loaded variants (with items) that cannot be supplied in the wanted quantity.

    wanted maps variant id to units. Variants that can be sourced from vendors
    are never short. For quotes only: anything that reserves stock must use
    lock_and_check.
    """
    variants = list(variants)
    enabled = sourcing_enabled()
    limited = [v for v in variants if v.pk in wanted and not can_source(v, enabled)]
    if not limited:
        return set()
    in_stock = _available(limited, event_date)
    return {v.pk for v in limited if wanted[v.pk] > in_stock[v.pk]}


def available_quantity(variant, event_date):
    """Units of a variant that can still be booked for an event on event_date."""
    fresh = ItemVariant.objects.get(pk=variant.pk)
    return _available([fresh], event_date)[fresh.pk]


def available_quantities(variants, event_date):
    """Return {variant_id: bookable units} for loaded variants, without locking.

    For quotes only: anything that reserves stock must use lock_and_check.
    """
    return _available(list(variants), event_date)


def lock_and_check(quantities, event_date, exclude_booking=None):
    """Lock the variant rows and raise InsufficientStockError if any is short.

    A variant that can be sourced from vendors (see can_source) is never short:
    the units the owner's stock cannot cover become SourcingNeeds once the
    caller has written its booking and called sourcing.sync_needs.

    quantities maps variant id to the units wanted. Must run inside
    transaction.atomic(); the locks are held until that transaction ends, so
    the caller can write its booking knowing no one else can take the stock.
    Rows are locked in primary-key order so overlapping requests cannot deadlock.
    exclude_booking is the booking being edited, whose own items must not count
    against it.
    """
    variants = list(
        ItemVariant.objects.select_for_update(of=("self",))
        .select_related("item")
        .filter(pk__in=quantities.keys())
        .order_by("pk")
    )
    exclude_id = exclude_booking.pk if exclude_booking is not None else None
    enabled = sourcing_enabled()
    limited = [variant for variant in variants if not can_source(variant, enabled)]
    available = _available(limited, event_date, exclude_id) if limited else {}
    shortages = [
        Shortage(variant, quantities[variant.pk], available[variant.pk])
        for variant in limited
        if quantities[variant.pk] > available[variant.pk]
    ]
    if shortages:
        raise InsufficientStockError(event_date, shortages)
    return variants


def reserve(booking_items, event_date, *, customer_name, email, phone, delivery_address):
    """Create a held booking for the requested items, or raise if any is short.

    booking_items is an iterable of (variant, quantity) pairs. The hold lapses
    HOLD_MINUTES from now unless the booking moves on to a paid status.
    """
    quantities = defaultdict(int)
    for variant, quantity in booking_items:
        if quantity < 1:
            raise ValueError("Each booking item needs a quantity of at least 1.")
        quantities[variant.pk] += quantity
    if not quantities:
        raise ValueError("A reservation needs at least one item.")
    problem = notice_problem(event_date)
    if problem:
        raise EventDateError(problem)

    with transaction.atomic():
        variants = lock_and_check(quantities, event_date)
        if len(variants) != len(quantities):
            raise ItemVariant.DoesNotExist("A requested variant no longer exists.")
        booking = Booking.objects.create(
            customer_name=customer_name,
            email=email,
            phone=phone,
            delivery_address=delivery_address,
            event_date=event_date,
            status=Booking.Status.HELD,
            hold_expires_at=timezone.now() + timedelta(minutes=settings.HOLD_MINUTES),
        )
        BookingItem.objects.bulk_create(
            BookingItem(
                booking=booking,
                variant=variant,
                quantity=quantities[variant.pk],
                unit_price=variant.unit_price,
            )
            for variant in variants
        )
        from apps.bookings.services import sourcing

        sourcing.sync_needs(quantities.keys())
    return booking


def own_stock_shortfalls(variant_ids, today=None):
    """Return {(booking_id, variant_id): units} the owner's own stock cannot cover.

    Covers future stock-holding bookings (event date today or later). Her stock
    goes to bookings in the order they were made, the same rule as
    bookings_left_short: on every day a booking ties units up, it gets what is
    left after the bookings made before it, and the rest of its units are
    short. Units that are short do not use her stock, so a later booking can
    still be covered by what is left. Damaged and under-repair units are never
    counted as stock.
    """
    today = today or timezone.localdate()
    buffer = _buffer_days()
    variants = list(ItemVariant.objects.filter(pk__in=list(variant_ids)))
    out_of_service = out_of_service_by_variant([variant.pk for variant in variants])
    rows = (
        BookingItem.objects.filter(
            _holds_stock(timezone.now()),
            variant_id__in=[variant.pk for variant in variants],
            booking__event_date__gte=today - timedelta(days=2 * buffer),
        )
        .values("variant_id", "booking_id", "booking__event_date", "booking__created_at")
        .annotate(total=Sum("quantity"))
        .order_by("booking__created_at", "booking_id")
    )
    rows_by_variant = defaultdict(list)
    for row in rows:
        rows_by_variant[row["variant_id"]].append(row)

    shortfalls = {}
    for variant in variants:
        in_service = max(0, variant.stock_quantity - out_of_service.get(variant.pk, 0))
        in_use = defaultdict(int)
        for row in rows_by_variant[variant.pk]:
            event_date = row["booking__event_date"]
            days = [event_date + timedelta(days=offset) for offset in range(-buffer, buffer + 1)]
            own = min(row["total"], *(max(0, in_service - in_use[day]) for day in days))
            for day in days:
                in_use[day] += own
            if own < row["total"] and event_date >= today:
                shortfalls[(row["booking_id"], variant.pk)] = row["total"] - own
    return shortfalls


def bookings_left_short(variant_ids, today=None):
    """Return the future stock-holding bookings the variants' stock no longer covers.

    Used after units are taken out of service or stock is cut. Bookings keep
    their units in the order they were made, so for each variant the newest
    bookings that no longer fit are the ones reported, oldest first. Bookings
    already past still use their units, but are never reported. A booking
    short on several variants is reported once. Variants that can be sourced
    from vendors are left out: their shortfalls are SourcingNeeds instead.
    """
    today = today or timezone.localdate()
    buffer = _buffer_days()
    enabled = sourcing_enabled()
    variants = [
        variant
        for variant in ItemVariant.objects.filter(pk__in=variant_ids).select_related("item")
        if not can_source(variant, enabled)
    ]
    out_of_service = out_of_service_by_variant([variant.pk for variant in variants])
    rows = (
        BookingItem.objects.filter(
            _holds_stock(timezone.now()),
            variant_id__in=[variant.pk for variant in variants],
            booking__event_date__gte=today - timedelta(days=2 * buffer),
        )
        .values("variant_id", "booking_id", "booking__event_date", "booking__created_at")
        .annotate(total=Sum("quantity"))
        .order_by("booking__created_at", "booking_id")
    )
    rows_by_variant = defaultdict(list)
    for row in rows:
        rows_by_variant[row["variant_id"]].append(row)

    short_ids = set()
    for variant in variants:
        in_service = variant.stock_quantity - out_of_service.get(variant.pk, 0)
        in_use = defaultdict(int)
        for row in rows_by_variant[variant.pk]:
            event_date = row["booking__event_date"]
            days = [event_date + timedelta(days=offset) for offset in range(-buffer, buffer + 1)]
            fits = all(in_use[day] + row["total"] <= in_service for day in days)
            if not fits and event_date >= today:
                short_ids.add(row["booking_id"])
                continue
            for day in days:
                in_use[day] += row["total"]
    return list(Booking.objects.filter(pk__in=short_ids).order_by("created_at", "pk"))


def staff_hold_expiry():
    """When a hold placed by staff lapses if they do not choose a time."""
    return timezone.now() + timedelta(hours=settings.ADMIN_HOLD_HOURS)


def release_expired_holds():
    """Mark lapsed holds as expired and return how many were released.

    The sourcing needs of the released bookings are cancelled, and any other
    booking of the same items that her stock can now cover is updated.
    """
    from apps.bookings.services import sourcing

    now = timezone.now()
    with transaction.atomic():
        lapsed = Booking.objects.filter(status=Booking.Status.HELD, hold_expires_at__lte=now)
        variant_ids = set(
            BookingItem.objects.filter(booking__in=lapsed).values_list("variant_id", flat=True)
        )
        released = lapsed.update(status=Booking.Status.EXPIRED, updated_at=now)
        if variant_ids:
            sourcing.sync_needs(variant_ids)
    return released
