"""More: grouped settings and back-office pages, each with one job."""

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.core import site_settings
from apps.core.models import SiteSettings
from apps.dashboard import navigation
from apps.dashboard.forms import (
    ContactsForm,
    FounderForm,
    PaymentPlanForm,
    without_hidden_initial,
)
from apps.dashboard.services import more, overview, switches
from apps.dashboard.views.common import is_htmx, page_context, staff_view

SETTINGS = switches.VIEW_PERMISSION
CHANGE_SETTINGS = switches.CHANGE_PERMISSION


@staff_view()
def more_page(request):
    context = page_context(request, "more", groups=navigation.more_groups(request.user))
    return render(request, "dashboard/more.html", context)


def _switch_context(request, page):
    return {
        "switch_page": page,
        "switch_groups": switches.groups(page),
        "can_change_switches": switches.can_change(request.user),
    }


@require_POST
@staff_view(CHANGE_SETTINGS)
def switch(request):
    """Turn one setting on or off. The change is logged with who made it."""
    name = request.POST.get("switch", "")
    if name not in switches.SWITCH_NAMES:
        raise Http404
    site_settings.set_switch(name, request.POST.get("on") == "1", by=request.user)
    page = switches.page_of(name)
    if is_htmx(request):
        return render(request, "dashboard/_switches.html", _switch_context(request, page))
    return redirect(SWITCH_PAGES[page])


SWITCH_PAGES = {
    "site": "dashboard:settings_site",
    "messages": "dashboard:messages",
    "about": "dashboard:about_team",
}


def _sub_page(request, template, title, sub="", **extra):
    context = page_context(
        request,
        "more",
        title=title,
        sub=sub,
        back=reverse("dashboard:more"),
        back_label="More",
        **extra,
    )
    return render(request, template, context)


@staff_view(SETTINGS)
def settings_site(request):
    row = site_settings.get()
    return _sub_page(
        request,
        "dashboard/settings_site.html",
        "Site settings",
        "Each switch saves as soon as you tap it.",
        availability=site_settings.all_availability(row),
        history=switches.history(row),
        **_switch_context(request, "site"),
    )


def _settings_form(request, form_class, saved_message):
    """A SiteSettings form; saves and logs changes on POST. Returns (form, redirect or None)."""
    instance = SiteSettings.objects.get_or_create(pk=1)[0]
    if request.method == "POST":
        if not switches.can_change(request.user):
            raise PermissionDenied
        form = without_hidden_initial(form_class(request.POST, instance=instance))
        if form.is_valid():
            if site_settings.save_form(form, by=request.user):
                messages.success(request, saved_message)
            else:
                messages.success(request, "Nothing changed.")
            return form, redirect(request.path)
        return form, None
    return without_hidden_initial(form_class(instance=instance)), None


@staff_view(SETTINGS)
def settings_payment_plan(request):
    form, done = _settings_form(request, PaymentPlanForm, "Payment plan saved.")
    if done:
        return done
    return _sub_page(
        request,
        "dashboard/settings_form.html",
        "Payment plan",
        "Applies to new bookings. Existing bookings keep the terms they were booked on.",
        form=form,
        can_change=switches.can_change(request.user),
    )


@staff_view("bookings.view_deliveryzone")
def delivery_areas(request):
    return _list_page(
        request,
        "Delivery areas",
        "Each area's ZIP codes, delivery fee and setup fee.",
        more.delivery_areas(),
        "bookings_deliveryzone",
        "bookings.add_deliveryzone",
        "Add area",
        ("No delivery areas yet", "Add an area so customers in its ZIP codes get a quote."),
    )


@staff_view("bookings.view_promocode")
def promo_codes(request):
    return _list_page(
        request,
        "Promo codes",
        "Codes customers can enter for a discount.",
        more.promo_codes(),
        "bookings_promocode",
        "bookings.add_promocode",
        "Add code",
        ("No promo codes yet", "Make a code for a sale or a returning customer."),
    )


@staff_view("catalogue.view_package")
def packages(request):
    return _list_page(
        request,
        "Packages",
        "Bundles of items sold at one price.",
        more.packages(),
        "catalogue_package",
        "catalogue.add_package",
        "Add package",
        ("No packages yet", "Bundle items, like tables with chairs, at one price."),
    )


@staff_view("auth.view_user")
def people(request):
    return _list_page(
        request,
        "Staff and crew",
        "Owner sees everything. Office runs bookings but can't refund. Crew see their schedule.",
        more.people(),
        "auth_user",
        "auth.add_user",
        "Add person",
        ("Only you so far", "Add your office staff and crew so they can sign in."),
    )


def _list_page(request, title, sub, rows, admin_name, add_permission, add_label, empty):
    action_url = reverse(f"admin:{admin_name}_add") if request.user.has_perm(add_permission) else ""
    return _sub_page(
        request,
        "dashboard/list_page.html",
        title,
        sub,
        rows=rows,
        action_url=action_url,
        action_label=add_label,
        empty_title=empty[0],
        empty_text=empty[1],
    )


@staff_view(SETTINGS)
def home_photos(request):
    can_change = switches.can_change(request.user)
    edit_url = reverse("admin:core_sitesettings_change", args=[site_settings.get().pk])
    return _sub_page(
        request,
        "dashboard/home_photos.html",
        "Home page photos",
        "The big photos on the home page tabs, and the founder photo on About.",
        spots=more.home_photos(),
        action_url=f"{edit_url}#images-group" if can_change else "",
        action_label="Change photos",
    )


@staff_view("core.view_teammember")
def about_team(request):
    can_settings = switches.can_view(request.user)
    form = None
    if can_settings:
        form, done = _settings_form(request, FounderForm, "Founder name saved.")
        if done:
            return done
    elif request.method == "POST":
        raise PermissionDenied
    add = request.user.has_perm("core.add_teammember")
    return _sub_page(
        request,
        "dashboard/about_team.html",
        "About and team",
        "Who shows on the About page.",
        form=form,
        can_change=switches.can_change(request.user),
        team=more.team(),
        action_url=reverse("admin:core_teammember_add") if add else "",
        action_label="Add person",
        **(_switch_context(request, "about") if can_settings else {}),
    )


@staff_view(navigation.DASHBOARD)
def contacts(request):
    """Contact details on the website. The Instagram link is editable by settings staff."""
    form = None
    if switches.can_view(request.user):
        form, done = _settings_form(request, ContactsForm, "Contacts saved.")
        if done:
            return done
    elif request.method == "POST":
        raise PermissionDenied
    return _sub_page(
        request,
        "dashboard/contacts.html",
        "Instagram and contacts",
        "How customers reach you, as shown on the website.",
        rows=more.contacts(),
        form=form,
        can_change=switches.can_change(request.user),
    )


@staff_view(SETTINGS, "notifications.view_notification")
def messages_page(request):
    can_settings = switches.can_view(request.user)
    links = [
        (label, reverse(f"admin:{name}_changelist"), hint)
        for label, name, hint, permission in (
            (
                "Emails sent",
                "notifications_sentemail",
                "Every email to customers and you",
                "notifications.view_sentemail",
            ),
            (
                "Texts and WhatsApp sent",
                "notifications_notification",
                "Each message, with whether it went",
                "notifications.view_notification",
            ),
            (
                "Opted out of texts",
                "notifications_smsoptout",
                "Numbers that replied STOP",
                "notifications.view_smsoptout",
            ),
        )
        if request.user.has_perm(permission)
    ]
    return _sub_page(
        request,
        "dashboard/messages.html",
        "Texts, WhatsApp and reminders",
        "What customers and you are sent, and when.",
        links=links,
        can_settings=can_settings,
        **(_switch_context(request, "messages") if can_settings else {}),
    )


@staff_view("payments.view_payment")
def money(request):
    summary = overview.money_summary()
    payments_url = reverse("admin:payments_payment_changelist")
    links = [
        (
            "Payments",
            payments_url,
            "Every payment in and out",
            "credit-card",
            "payments.view_payment",
        ),
        (
            "Refunds",
            f"{payments_url}?{more.refunds_query()}",
            "Money sent back to customers",
            "refund",
            "payments.view_payment",
        ),
        (
            "Invoices and receipts",
            reverse("admin:invoices_invoice_changelist"),
            "PDFs for every booking",
            "download",
            "invoices.view_invoice",
        ),
        (
            "Reconciliation",
            reverse("admin:payments_unmatchedstripeevent_changelist"),
            "Stripe events that matched no booking",
            "history",
            "payments.view_unmatchedstripeevent",
        ),
    ]
    return _sub_page(
        request,
        "dashboard/money.html",
        "Money",
        "This month, and everything paid in and out.",
        summary=summary,
        links=[link[:4] for link in links if request.user.has_perm(link[4])],
        counts=more.reconciliation_counts(),
        payments=more.recent_payments(),
        bookings_url=reverse("dashboard:bookings"),
        sourcing_cost=(
            more.sourcing_cost(summary.month_start, summary.month_after)
            if request.user.has_perm("bookings.view_sourcing_cost")
            else None
        ),
    )


@staff_view()
def help_page(request):
    return _sub_page(request, "dashboard/help.html", "How to", "The six things you do most.")
