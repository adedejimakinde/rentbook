"""Customer change and cancellation requests: made from My bookings, answered by the owner.

A request never changes the booking. The owner is alerted (email and her
usual text alerts), makes any change herself, then approves or declines the
request with a reply that goes to the customer.
"""

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.bookings.models import Booking, BookingLogEntry, BookingRequest
from apps.notifications import hooks as notify

MAX_MESSAGE = 2000
CLOSED_STATUSES = (Booking.Status.CANCELLED, Booking.Status.EXPIRED, Booking.Status.RETURNED)


class RequestError(ValueError):
    """The request cannot be made or answered as asked."""


def can_request(booking, kind, today=None, open_kinds=None):
    """Why the customer may not make a request of kind now, or "" when they may.

    open_kinds, when given, is the set of kinds with an open request, read already.
    """
    today = today or timezone.localdate()
    if booking.status in CLOSED_STATUSES:
        return "This booking is closed, so it cannot be changed online. Please call us."
    if booking.event_date < today:
        return "This event has passed. Please call us about it."
    if open_kinds is None:
        open_kinds = set(
            booking.requests.filter(status=BookingRequest.Status.OPEN).values_list(
                "kind", flat=True
            )
        )
    if kind in open_kinds:
        label = BookingRequest.Kind(kind).label.lower()
        return f"We already have your {label} request and will reply soon."
    return ""


def create_request(booking, kind, message):
    """Record a customer's request and alert the owner. Returns the request.

    One open request of each kind per booking: a second is refused until the
    owner answers the first.
    """
    if kind not in BookingRequest.Kind.values:
        raise RequestError("Choose a change or a cancellation.")
    message = (message or "").strip()
    if not message:
        raise RequestError("Tell us what you would like.")
    if len(message) > MAX_MESSAGE:
        raise RequestError(f"Please keep it under {MAX_MESSAGE} characters.")
    problem = can_request(booking, kind)
    if problem:
        raise RequestError(problem)
    try:
        with transaction.atomic():
            request = BookingRequest.objects.create(booking=booking, kind=kind, message=message)
            notify.owner_customer_request(request.pk)
    except IntegrityError:
        raise RequestError(can_request(booking, kind) or "Please try again.") from None
    return request


def open_requests():
    """Every request still waiting on the owner, oldest first."""
    return list(
        BookingRequest.objects.filter(status=BookingRequest.Status.OPEN)
        .select_related("booking")
        .order_by("created_at", "pk")
    )


def decide(request_id, *, approve, reply, by):
    """Approve or decline an open request with a reply, which is sent to the customer.

    Changes nothing on the booking itself; the decision is written to the
    booking's log. Raises RequestError for an answered request or no reply.
    """
    reply = (reply or "").strip()
    if not reply:
        raise RequestError("Write a reply to the customer.")
    with transaction.atomic():
        request = BookingRequest.objects.select_for_update().get(pk=request_id)
        if request.status != BookingRequest.Status.OPEN:
            raise RequestError("This request has already been answered.")
        request.status = (
            BookingRequest.Status.APPROVED if approve else BookingRequest.Status.DECLINED
        )
        request.reply = reply
        request.decided_by = by
        request.decided_at = timezone.now()
        request.save(update_fields=["status", "reply", "decided_by", "decided_at", "updated_at"])
        BookingLogEntry.objects.create(
            booking_id=request.booking_id,
            action=BookingLogEntry.CUSTOMER_REQUEST,
            note=f"{request.get_kind_display()} request {request.get_status_display().lower()}. "
            f"Reply: {reply}",
            by=by,
        )
        notify.customer_request_reply(request.pk)
    return request
