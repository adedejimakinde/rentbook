"""Today: what needs the owner now, today's deliveries and pickups, and the week."""

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.bookings.models import Booking, BookingRequest
from apps.bookings.services import lifecycle, sourcing
from apps.bookings.services import requests as request_service
from apps.dashboard.services import today as today_service
from apps.dashboard.services.visibility import visibility_for
from apps.dashboard.views.common import first_name, is_htmx, page_context, staff_view
from apps.notifications.services import reminders

DASHBOARD = "bookings.view_dashboard"
RESOLVE = "bookings.resolve_attention"
CREW = "bookings.view_crew_schedule"
CHANGE = "bookings.change_booking"
SEE_SOURCING = "bookings.view_sourcingneed"


def sourcing_context(user):
    """The Items to source card, for staff who may see sourcing."""
    if not user.has_perm(SEE_SOURCING):
        return {"sourcing_rows": [], "sourcing_total": 0}
    rows, total = sourcing.attention_needs()
    return {"sourcing_rows": rows, "sourcing_total": total}


def attention_context(user, **extra):
    return {
        **sourcing_context(user),
        "cards": today_service.attention_cards(),
        "can_resolve": user.has_perm(RESOLVE),
        "can_change": user.has_perm(CHANGE),
        **extra,
    }


def dashboard(request):
    """Today, the admin home. Crew-only staff are sent to today's crew schedule instead."""
    if not request.user.has_perm(DASHBOARD):
        if request.user.has_perm(CREW):
            return redirect("dashboard:crew")
        raise PermissionDenied
    show_money = visibility_for(request.user).show_money
    data = today_service.build(show_money=show_money)
    context = page_context(
        request,
        "today",
        data=data,
        cards=data.cards,
        first_name=first_name(request.user),
        show_money=show_money,
        can_resolve=request.user.has_perm(RESOLVE),
        can_change=request.user.has_perm(CHANGE),
        **sourcing_context(request.user),
    )
    return render(request, "dashboard/today.html", context)


def _attention_response(request, message, error="", **marks):
    """The refreshed attention list for HTMX, or back to Today with a message."""
    if is_htmx(request):
        context = attention_context(request.user, error=error, **marks)
        return render(request, "dashboard/_attention.html", context)
    if error:
        messages.error(request, error)
    else:
        messages.success(request, message)
    return redirect("admin:index")


@require_POST
@staff_view(RESOLVE)
def resolve_attention(request, booking_id):
    """Clear a booking's needs-attention flag through the lifecycle service, with a note."""
    booking = get_object_or_404(Booking, pk=booking_id)
    error = ""
    try:
        lifecycle.resolve_attention(booking, request.POST.get("note", ""), request.user)
    except lifecycle.BookingStateError as problem:
        error = str(problem)
    return _attention_response(
        request,
        f"Booking #{booking.pk} resolved.",
        error,
        error_booking=booking.pk if error else None,
    )


@require_POST
@staff_view(RESOLVE)
def answer_request(request, request_id):
    """Approve or decline a customer's change or cancellation request, with a reply to them.

    The booking itself is not changed here: staff make any change on the booking.
    """
    decision = request.POST.get("decision")
    error = ""
    if decision not in ("approve", "decline"):
        error = "Choose approve or decline."
    else:
        try:
            request_service.decide(
                request_id,
                approve=decision == "approve",
                reply=request.POST.get("reply", ""),
                by=request.user,
            )
        except BookingRequest.DoesNotExist:
            raise Http404 from None
        except request_service.RequestError as problem:
            error = str(problem)
    if request.POST.get("back") == "booking" and not is_htmx(request):
        booking_id = get_object_or_404(BookingRequest, pk=request_id).booking_id
        if error:
            messages.error(request, error)
        else:
            messages.success(request, "Reply sent to the customer.")
        return redirect(f"{_booking_url(booking_id)}?section=messages")
    return _attention_response(
        request,
        "Reply sent to the customer.",
        error,
        error_request=request_id if error else None,
    )


@require_POST
@staff_view(CHANGE)
def send_balance(request, booking_id):
    """Send the customer the balance reminder with its pay link, now."""
    booking = get_object_or_404(Booking, pk=booking_id)
    sent = reminders.send_balance_link(booking)
    message = "Balance link sent to the customer." if sent else ""
    error = "" if sent else "Nothing is owed on this booking, so no link was sent."
    if request.POST.get("back") == "today":
        return _attention_response(request, message, error, sent_booking=booking.pk)
    if error:
        messages.error(request, error)
    else:
        messages.success(request, message)
    return redirect(_booking_url(booking.pk))


def _booking_url(booking_id):
    return reverse("dashboard:booking", args=[booking_id])
