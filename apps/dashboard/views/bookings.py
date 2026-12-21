"""Bookings: the list with filter chips and search, and one booking's sections and actions."""

import stripe
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.bookings.models import Booking
from apps.bookings.services import sourcing
from apps.dashboard.services import booking_detail
from apps.dashboard.services import bookings_list as list_service
from apps.dashboard.services.visibility import visibility_for
from apps.dashboard.views.common import is_htmx, page_context, staff_view
from apps.notifications.services import emails as email_service
from apps.notifications.services import reminders
from apps.payments.services import stripe as stripe_service

VIEW = "bookings.view_booking"
CHANGE = "bookings.change_booking"


@staff_view(VIEW)
def booking_list(request):
    """Upcoming bookings by default; chips filter, search looks through every booking."""
    data = list_service.build(
        request.GET.get("filter", ""), request.GET.get("q", ""), request.GET.get("page", 1)
    )
    context = page_context(
        request, "bookings", data=data, show_money=visibility_for(request.user).show_money
    )
    if is_htmx(request) and request.headers.get("HX-Target") == "booking-results":
        return render(request, "dashboard/_booking_results.html", context)
    if request.user.has_perm("bookings.view_sourcingneed"):
        context["sourcing_count"] = sourcing.filter_counts()["needed"]
    return render(request, "dashboard/bookings.html", context)


@staff_view(VIEW)
def booking(request, booking_id):
    """One booking: Summary first; the other sections load on their own."""
    item = booking_detail.get_booking(booking_id)
    sections = booking_detail.sections_for(request.user)
    keys = [key for key, _ in sections]
    section = request.GET.get("section", "summary")
    if section not in keys:
        section = "summary"
    visible = visibility_for(request.user)
    context = page_context(
        request,
        "bookings",
        booking=item,
        sections=sections,
        section=section,
        show_money=visible.show_money,
        action_groups=booking_detail.actions_for(item, request.user),
        can_resolve=request.user.has_perm("bookings.resolve_attention"),
        **booking_detail.section_data(section, item, request.user),
    )
    if is_htmx(request) and request.headers.get("HX-Target") == "booking-section":
        return render(request, "dashboard/_booking_section.html", context)
    return render(request, "dashboard/booking.html", context)


def _back(booking_id, section=""):
    response = redirect("dashboard:booking", booking_id=booking_id)
    if section:
        response["Location"] += f"?section={section}"
    return response


def _booking_or_404(booking_id):
    return get_object_or_404(Booking, pk=booking_id)


@require_POST
@staff_view(CHANGE)
def send_invoice(request, booking_id):
    """Email the booking's current invoice, with its PDF, to the customer."""
    item = _booking_or_404(booking_id)
    if email_service.queue_latest_invoice(item):
        messages.success(request, "Invoice emailed to the customer.")
    else:
        messages.error(request, "No invoice yet. Add items or issue a manual invoice first.")
    return _back(item.pk, "payments")


@require_POST
@staff_view(CHANGE)
def resend_reminder(request, booking_id):
    """Send the booking's latest reminder again (consent and quiet hours still apply)."""
    item = _booking_or_404(booking_id)
    if reminders.resend_last(item):
        messages.success(request, "Reminder sent again.")
    else:
        messages.warning(request, "No reminder to resend: none sent yet, or it no longer applies.")
    return _back(item.pk, "messages")


@require_POST
@staff_view(CHANGE)
def sync_with_stripe(request, booking_id):
    """Settle the booking's pending payments and refunds from Stripe."""
    item = _booking_or_404(booking_id)
    try:
        stripe_service.sync_booking(item)
    except stripe.StripeError as error:
        messages.error(request, f"Could not check with Stripe: {error.user_message or error}")
    else:
        messages.success(request, "Payments checked with Stripe.")
    return _back(item.pk, "payments")
