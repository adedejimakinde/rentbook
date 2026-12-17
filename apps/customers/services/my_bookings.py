"""What a signed-in customer may see: only bookings made with their verified email or phone.

Every My bookings page reads bookings through bookings_for or get_booking,
which filter on the verified identities alone, so a customer can never open
another customer's booking by changing a number in the address.
"""

from decimal import Decimal

from django.db.models import Case, CharField, F, Func, Q, Value, When
from django.db.models.functions import Concat, Length
from django.http import Http404
from django.utils import timezone

from apps.bookings.models import Booking
from apps.bookings.services import payment_terms
from apps.payments.models import Payment

EMAIL = "email"
PHONE = "phone"
ZERO = Decimal("0.00")
# Enquiries and quotes are staff drafts; expired holds never became bookings.
HIDDEN_STATUSES = (Booking.Status.ENQUIRY, Booking.Status.QUOTED, Booking.Status.EXPIRED)
PAST_STATUSES = (Booking.Status.RETURNED, Booking.Status.CANCELLED)
PAYABLE_STATUSES = (Booking.Status.DEPOSIT_PAID,)


def _phone_e164():
    """The booking's phone as E.164 digits, in SQL, the same way sms.normalise_phone reads it."""
    digits = Func(
        F("phone"),
        Value(r"\D"),
        Value(""),
        Value("g"),
        function="REGEXP_REPLACE",
        output_field=CharField(),
    )
    return Case(
        When(Q(phone_digits__regex=r"^\d{10}$"), then=Concat(Value("+1"), F("phone_digits"))),
        When(Q(phone_digits__regex=r"^1\d{10}$"), then=Concat(Value("+"), F("phone_digits"))),
        When(
            Q(phone__startswith="+") & Q(phone_digits_length__gte=8, phone_digits_length__lte=15),
            then=Concat(Value("+"), F("phone_digits")),
        ),
        default=Value(""),
        output_field=CharField(),
    ), digits


def _match(identities):
    query = Q(pk__in=[])
    for channel, value in identities:
        if channel == EMAIL and value:
            query |= Q(email__iexact=value)
        elif channel == PHONE and value:
            query |= Q(phone_e164=value)
    return query


def bookings_for(identities):
    """The bookings made with any of the verified (channel, identifier) pairs."""
    identities = [pair for pair in identities if pair[1]]
    if not identities:
        return Booking.objects.none()
    e164, digits = _phone_e164()
    return (
        Booking.objects.annotate(phone_digits=digits)
        .annotate(phone_digits_length=Length("phone_digits"))
        .annotate(phone_e164=e164)
        .filter(_match(identities))
        .exclude(status__in=HIDDEN_STATUSES)
    )


def list_for(identities, today=None):
    """(upcoming, past) bookings for the list page, with their lines, in few queries."""
    today = today or timezone.localdate()
    bookings = list(
        bookings_for(identities)
        .prefetch_related("items__variant__item", "packages")
        .order_by("event_date", "pk")
    )
    upcoming = [b for b in bookings if b.event_date >= today and b.status not in PAST_STATUSES]
    past = [b for b in bookings if b not in upcoming]
    past.reverse()
    return [card(b) for b in upcoming], [card(b) for b in past]


def get_booking(identities, booking_id):
    """One of the customer's bookings, or Http404 (never saying it exists for someone else)."""
    booking = (
        bookings_for(identities)
        .prefetch_related("items__variant__item", "packages")
        .filter(pk=booking_id)
        .first()
    )
    if booking is None:
        raise Http404("No such booking.")
    return booking


def lines(booking):
    """The booking's lines as the customer reads them: packages, then items not in a package."""
    packages = [
        {"name": package.name, "quantity": package.quantity, "package": True}
        for package in booking.packages.all()
    ]
    items = [
        {"name": str(item.variant), "quantity": item.quantity - item.package_quantity}
        for item in booking.items.all()
        if item.quantity > item.package_quantity
    ]
    return packages + items


STATUS_BADGES = {
    Booking.Status.HELD: ("Waiting for payment", "badge-warning"),
    Booking.Status.DEPOSIT_PAID: ("Deposit paid", "badge-success"),
    Booking.Status.PAID: ("Paid in full", "badge-success"),
    Booking.Status.DELIVERED: ("Delivered", "badge-brand"),
    Booking.Status.RETURNED: ("Completed", "badge-muted"),
    Booking.Status.CANCELLED: ("Cancelled", "badge-danger"),
}


def status_badge(booking):
    """(label, badge class) for the booking's status, in the customer's words."""
    return STATUS_BADGES.get(booking.status, (booking.get_status_display(), "badge-muted"))


def card(booking):
    """What a compact booking card shows."""
    label, tone = status_badge(booking)
    return {"booking": booking, "lines": lines(booking), "status": label, "tone": tone}


def money(booking, today=None):
    """Paid, left, when it is due, and whether the customer can pay it online now."""
    today = today or timezone.localdate()
    total = booking.total
    paid = booking.amount_paid
    balance = max(total - paid, ZERO)
    due_by = booking.balance_due_by
    clearing = booking.payments.open_checkouts().filter(method=Payment.Method.ACH).exists()
    return {
        "total": total,
        "paid": paid,
        "balance": balance,
        "due_by": due_by,
        "overdue": balance > ZERO and booking.status in PAYABLE_STATUSES and due_by < today,
        "can_pay": balance > ZERO and booking.status in PAYABLE_STATUSES and not clearing,
        "clearing": clearing,
        "instalments": payment_terms.instalments_enabled(),
        "caution_fee": booking.caution_fee,
        "caution_held": booking.caution_held,
        "caution_due": booking.caution_due,
    }


def caution_status(booking, money_summary):
    """A short line on the refundable caution deposit, or "" when the booking has none."""
    fee, held, due = (
        money_summary["caution_fee"],
        money_summary["caution_held"],
        money_summary["caution_due"],
    )
    if fee <= ZERO and held <= ZERO:
        refunded = booking.payments.filter(
            kind=Payment.Kind.CAUTION_REFUND, status=Payment.Status.SUCCEEDED
        ).exists()
        return "Refunded" if refunded else ""
    if due > ZERO:
        return "Due with your final payment"
    if booking.status == Booking.Status.RETURNED:
        return "Held while we check the returned items"
    return "Held. Refunded after pickup when everything comes back in good condition"


def _rebook_lines(booking):
    """(cart kind, id, quantity, name) for each line of the booking that can be booked again."""
    from apps.bookings.services import cart as cart_service

    for package in booking.packages.all():
        yield cart_service.PACKAGE, package.package_id, package.quantity, package.name
    for item in booking.items.all():
        quantity = item.quantity - item.package_quantity
        if quantity > 0:
            yield cart_service.VARIANT, item.variant_id, quantity, str(item.variant)


def book_again(request, booking):
    """Put the booking's items, options and packages back in the cart.

    Returns (added, skipped) names; a rental no longer offered is skipped.
    Prices, dates and stock are checked again in the cart, as for any cart.
    """
    from apps.bookings.services import cart as cart_service

    added, skipped = [], []
    for kind, pk, quantity, name in _rebook_lines(booking):
        if pk is None:
            skipped.append(name)
            continue
        try:
            cart_service.add(request, kind, pk, min(quantity, cart_service.MAX_QUANTITY))
        except cart_service.CartError:
            skipped.append(name)
        else:
            added.append(name)
    return added, skipped
