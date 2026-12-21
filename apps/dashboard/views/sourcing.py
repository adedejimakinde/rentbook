"""Bookings › Sourcing: units rented in from other vendors, and the owner's updates to them."""

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from apps.bookings.models import SourcingNeed
from apps.bookings.services import sourcing
from apps.dashboard.forms import SourcingNeedForm
from apps.dashboard.views.common import is_htmx, page_context, staff_view

VIEW = "bookings.view_sourcingneed"
CHANGE = "bookings.change_sourcingneed"
COST = "bookings.view_sourcing_cost"


def need_context(user, need, **extra):
    """What one need's card needs to render for this user."""
    return {
        "need": need,
        "can_edit_sourcing": user.has_perm(CHANGE),
        "sees_cost": user.has_perm(COST),
        "next_status": sourcing.NEXT_STATUS.get(need.status),
        "awaiting": sourcing.awaiting_payment(need.booking),
        **extra,
    }


def _chips(active, counts):
    return [
        {"key": key, "label": label, "count": counts.get(key) or 0, "active": key == active}
        for key, label, _ in sourcing.FILTERS
    ]


@staff_view(VIEW)
def sourcing_list(request):
    """Every need for one filter chip, soonest event first."""
    active = sourcing.clean_filter(request.GET.get("filter"))
    needs = sourcing.needs_page(active)
    context = page_context(
        request,
        "bookings",
        title="Sourcing",
        sub="Items you rent in from other vendors",
        back=reverse("dashboard:bookings"),
        back_label="Bookings",
        chips=_chips(active, sourcing.filter_counts()),
        active_filter=active,
        rows=[need_context(request.user, need) for need in needs],
        show_booking=True,
    )
    if is_htmx(request) and request.headers.get("HX-Target") == "sourcing-results":
        return render(request, "dashboard/_sourcing_results.html", context)
    return render(request, "dashboard/sourcing.html", context)


def _back(request, need):
    target = request.POST.get("next", "")
    if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
        return target
    return f"{reverse('dashboard:booking', args=[need.booking_id])}?section=items"


@require_POST
@staff_view(CHANGE)
def sourcing_update(request, need_id):
    """Save a need's status and vendor details; HTMX gets the refreshed card back."""
    need = get_object_or_404(SourcingNeed.objects.select_related("booking"), pk=need_id)
    show_cost = request.user.has_perm(COST)
    form = SourcingNeedForm(request.POST, show_cost=show_cost)
    error = ""
    if form.is_valid():
        data = form.cleaned_data
        status = request.POST.get("status") or None
        if status is not None and status not in SourcingNeed.Status.values:
            status = None
        try:
            need = sourcing.update_need(
                need.pk,
                status=status,
                vendor_name=data["vendor_name"],
                vendor_phone=data["vendor_phone"],
                notes=data["notes"],
                cost=data.get("cost") if show_cost else None,
                clear_cost=show_cost and data.get("cost") is None,
                by=request.user,
            )
        except sourcing.SourcingError as problem:
            error = str(problem)
    else:
        error = " ".join(message for errors in form.errors.values() for message in errors)
    need = SourcingNeed.objects.select_related("booking", "variant__item").get(pk=need.pk)
    if is_htmx(request):
        context = need_context(
            request.user,
            need,
            error=error,
            saved=not error,
            show_booking=request.POST.get("show_booking") == "1",
            next_url=request.POST.get("next", ""),
        )
        return render(request, "dashboard/_sourcing_need.html", context)
    if error:
        messages.error(request, error)
    else:
        messages.success(request, "Sourcing saved.")
    return redirect(_back(request, need))
