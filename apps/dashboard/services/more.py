"""Rows for the lists under More: delivery areas, promo codes, packages, people and money.

Each list is one query (two for people, with their groups) and each row opens the full form.
"""

from dataclasses import dataclass

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db.models import Count, Prefetch
from django.urls import reverse
from django.utils import timezone

from apps.bookings.models import DeliveryZone, PromoCode
from apps.bookings.services import sourcing
from apps.catalogue.models import Package
from apps.core import site_settings
from apps.core.models import SiteImage, TeamMember
from apps.dashboard.services.format import dollars
from apps.payments.models import Payment, UnmatchedStripeEvent

MAX_ROWS = 50


@dataclass
class Row:
    title: str
    text: str
    url: str
    value: str = ""
    badge: str = ""
    tone: str = "muted"


def _change_url(obj, name):
    return reverse(f"admin:{name}_change", args=[obj.pk])


def delivery_areas():
    return [
        Row(
            zone.name,
            f"{len(zone.zip_codes)} ZIP code{'s' if len(zone.zip_codes) != 1 else ''}"
            f" · Setup {dollars(zone.setup_fee)}",
            _change_url(zone, "bookings_deliveryzone"),
            value=dollars(zone.delivery_fee),
            badge="" if zone.is_active else "Off",
        )
        for zone in DeliveryZone.objects.order_by("-is_active", "name")[:MAX_ROWS]
    ]


def _discount(code):
    if code.percent_off:
        return f"{code.percent_off.normalize()}% off"
    if code.amount_off:
        return f"{dollars(code.amount_off)} off"
    return "No discount set"


def promo_codes():
    now = timezone.now()
    rows = []
    for code in PromoCode.objects.order_by("-is_active", "code")[:MAX_ROWS]:
        ended = code.valid_until is not None and code.valid_until < now
        used = f"Used {code.uses_count}" + (f" of {code.max_uses}" if code.max_uses else "")
        rows.append(
            Row(
                code.code.upper(),
                f"{_discount(code)} · {used}",
                _change_url(code, "bookings_promocode"),
                badge="Ended" if ended else ("" if code.is_active else "Off"),
            )
        )
    return rows


def packages():
    queryset = Package.objects.annotate(line_count=Count("items")).order_by("-is_active", "name")
    return [
        Row(
            package.name,
            f"{package.line_count} item{'s' if package.line_count != 1 else ''}",
            _change_url(package, "catalogue_package"),
            value=dollars(package.package_price),
            badge="" if package.is_active else "Hidden",
        )
        for package in queryset[:MAX_ROWS]
    ]


def home_photos():
    """Every photo spot on the site, with its photo or None."""
    by_slot = {image.slot: image for image in SiteImage.objects.all()}
    return [(label, by_slot.get(slot)) for slot, label in SiteImage.Slot.choices]


def team():
    return [
        Row(
            member.name,
            member.role,
            _change_url(member, "core_teammember"),
            badge="" if member.is_active else "Hidden",
        )
        for member in TeamMember.objects.order_by("sort_order", "name")[:MAX_ROWS]
    ]


def people():
    users = (
        get_user_model()
        .objects.filter(is_staff=True)
        .prefetch_related(Prefetch("groups"))
        .order_by("-is_active", "first_name", "username")
    )
    rows = []
    for user in users[:MAX_ROWS]:
        roles = ", ".join(group.name for group in user.groups.all())
        if user.is_superuser:
            roles = "Owner (full access)" if not roles else roles
        name = user.get_full_name() or user.get_username()
        rows.append(
            Row(
                name,
                roles or "No role yet: can sign in but sees nothing",
                reverse("admin:auth_user_change", args=[user.pk]),
                badge="" if user.is_active else "Can't sign in",
            )
        )
    return rows


PAYMENT_TONES = {
    Payment.Status.SUCCEEDED: "success",
    Payment.Status.PENDING: "warning",
    Payment.Status.FAILED: "danger",
    Payment.Status.REFUNDED: "muted",
}


def recent_payments(limit=10):
    payments = Payment.objects.select_related("booking").order_by("-created_at", "-pk")[:limit]
    return [
        Row(
            f"{payment.get_kind_display()} · #{payment.booking_id} {payment.booking.customer_name}",
            f"{payment.get_method_display() or 'Stripe'} · "
            f"{timezone.localtime(payment.received_at or payment.created_at):%b %-d, %-I:%M %p}",
            reverse("dashboard:booking", args=[payment.booking_id]) + "?section=payments",
            value=dollars(payment.amount),
            badge=payment.get_status_display(),
            tone=PAYMENT_TONES.get(payment.status, "muted"),
        )
        for payment in payments
    ]


def reconciliation_counts():
    """What still needs matching up: Stripe events with no booking, and mismatched charges."""
    return {
        "unmatched": UnmatchedStripeEvent.objects.filter(resolved_at__isnull=True).count(),
        "mismatched": Payment.objects.filter(
            status=Payment.Status.PENDING, mismatch_flagged_at__isnull=False
        ).count(),
        "failed": Payment.objects.filter(status=Payment.Status.FAILED).count(),
    }


def refunds_query():
    """The payments list filter that shows refunds only."""
    kinds = ",".join((Payment.Kind.RENTAL_REFUND, Payment.Kind.CAUTION_REFUND))
    return f"kind__in={kinds}"


def contacts():
    """The contact details on the website, as (label, value, link)."""
    instagram = site_settings.get().instagram_url
    return [
        ("Phone", settings.BUSINESS_PHONE, f"tel:{settings.BUSINESS_PHONE}"),
        ("Email", settings.BUSINESS_EMAIL, f"mailto:{settings.BUSINESS_EMAIL}"),
        ("WhatsApp", settings.WHATSAPP_NUMBER, f"https://wa.me/{settings.WHATSAPP_NUMBER}"),
        ("Instagram", instagram or "Not set", instagram),
        ("TikTok", settings.SOCIAL_TIKTOK_URL or "Not set", settings.SOCIAL_TIKTOK_URL),
        ("Facebook", settings.SOCIAL_FACEBOOK_URL or "Not set", settings.SOCIAL_FACEBOOK_URL),
    ]


def sourcing_cost(month_start, month_after):
    """{"month": vendor cost for this month's events, "upcoming": for events from today on}."""
    return sourcing.cost_summary(month_start, month_after, timezone.localdate())
