"""One booking on the staff screens: six sections and one Actions menu.

Each section loads only its own rows, so switching sections stays a small HTMX partial.
Sections and actions are shown only to staff whose permissions allow them; the forms they
open (the admin ledger and lifecycle forms) check the same permissions again.
"""

from dataclasses import dataclass, field

from django.db.models import Exists, OuterRef
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import timezone

from apps.bookings.models import Booking, BookingRequest
from apps.bookings.services import sourcing
from apps.dashboard.services.bookings_list import card_style
from apps.dashboard.services.money import with_money
from apps.dashboard.services.visibility import visibility_for
from apps.payments.models import Payment

SEE_PAYMENTS = "payments.view_payment"
CHANGE = "bookings.change_booking"
REFUND = "payments.can_issue_refunds"
RESOLVE = "bookings.resolve_attention"
TAX = "bookings.can_set_tax_exemption"
SEE_LOG = "bookings.view_bookinglogentry"
SEE_MESSAGES = "notifications.view_notification"
CREW = "bookings.view_crew_schedule"
SEE_SOURCING = "bookings.view_sourcingneed"
CHANGE_SOURCING = "bookings.change_sourcingneed"
SEE_SOURCING_COST = "bookings.view_sourcing_cost"

# key -> (label, any one of these permissions; empty for everyone who can see the booking)
SECTIONS = {
    "summary": ("Summary", ()),
    "items": ("Items", ()),
    "delivery": ("Delivery", ()),
    "payments": ("Payments", (SEE_PAYMENTS,)),
    "messages": ("Messages", (SEE_MESSAGES, RESOLVE)),
    "history": ("History", (SEE_LOG,)),
}
MESSAGE_NAMES = {
    "booking_received": "Booking received",
    "booking_confirmed": "Booking confirmed",
    "payment_deadline": "Payment deadline",
    "balance_due": "Balance reminder with pay link",
    "balance_due_final": "Final balance reminder",
    "pre_event": "Day-before reminder",
    "thank_you": "Thank you",
    "customer_request_reply": "Reply to request",
    "owner_new_booking": "New booking alert to you",
    "owner_payment": "Payment alert to you",
    "owner_balance_unpaid": "Unpaid balance alert to you",
    "owner_customer_request": "Request alert to you",
    "owner_sourcing": "Items to source alert to you",
}


@dataclass
class Action:
    label: str
    icon: str
    url: str
    post: bool = False
    danger: bool = False
    confirm: str = ""


@dataclass
class ActionGroup:
    title: str
    actions: list = field(default_factory=list)


def sections_for(user):
    return [
        (key, label)
        for key, (label, permissions) in SECTIONS.items()
        if not permissions or any(user.has_perm(permission) for permission in permissions)
    ]


def get_booking(booking_id):
    """The booking with its money, and whether a payment awaits a mismatch fix."""
    queryset = with_money(Booking.objects.select_related("promo_code")).annotate(
        has_mismatch=Exists(
            Payment.objects.filter(
                booking=OuterRef("pk"),
                status=Payment.Status.PENDING,
                mismatch_flagged_at__isnull=False,
            )
        ),
        has_open_request=Exists(
            BookingRequest.objects.filter(booking=OuterRef("pk"), status=BookingRequest.Status.OPEN)
        ),
    )
    return get_object_or_404(queryset, pk=booking_id)


def _ledger(booking, action):
    return reverse("admin:bookings_booking_ledger", args=[booking.pk, action])


def actions_for(booking, user):
    """The Actions menu, grouped, with only what this user may do to this booking now."""
    S = Booking.Status
    can_change = user.has_perm(CHANGE)
    active = booking.status not in (S.CANCELLED, S.EXPIRED, S.ENQUIRY, S.QUOTED)
    detail = reverse("dashboard:booking", args=[booking.pk])
    money = ActionGroup("Money")
    if can_change and active and booking.m_balance > 0:
        money.actions.append(
            Action(
                "Send balance link",
                "send",
                reverse("dashboard:booking_send_balance", args=[booking.pk]),
                post=True,
            )
        )
    if can_change:
        money.actions.append(
            Action("Record a payment", "dollar", _ledger(booking, "manual-payment"))
        )
    if can_change and user.has_perm(REFUND):
        money.actions += [
            Action("Refund a payment", "refund", _ledger(booking, "rental-refund"), danger=True),
            Action("Return caution deposit", "refund", _ledger(booking, "caution-refund")),
        ]
    if can_change:
        money.actions.append(
            Action("Charge for damage", "alert", _ledger(booking, "damage-charge"))
        )
    if can_change and user.has_perm(REFUND) and booking.has_mismatch:
        money.actions.append(
            Action("Fix a Stripe mismatch", "credit-card", _ledger(booking, "resolve-mismatch"))
        )
    if can_change:
        money.actions.append(
            Action(
                "Check payments with Stripe",
                "history",
                reverse("dashboard:booking_sync", args=[booking.pk]),
                post=True,
            )
        )

    work = ActionGroup("Booking")
    if user.has_perm(RESOLVE) and booking.has_open_request:
        work.actions.append(Action("Reply to request", "mail", f"{detail}?section=messages"))
    if can_change and user.has_perm(RESOLVE) and booking.needs_attention:
        work.actions.append(
            Action("Mark resolved", "check-circle", _ledger(booking, "resolve-attention"))
        )
    if can_change and booking.status in (S.DEPOSIT_PAID, S.PAID):
        work.actions.append(Action("Mark delivered", "truck", _ledger(booking, "mark-delivered")))
    if can_change and booking.status == S.DELIVERED:
        work.actions.append(Action("Mark returned", "check", _ledger(booking, "mark-returned")))
    if can_change and active:
        work.actions.append(Action("Change an item", "edit", _ledger(booking, "change-item")))
    if can_change and user.has_perm(TAX):
        work.actions.append(Action("Tax exemption", "shield", _ledger(booking, "tax-exemption")))
    if can_change:
        work.actions.append(
            Action(
                "Edit all details",
                "settings",
                reverse("admin:bookings_booking_change", args=[booking.pk]),
            )
        )

    papers = ActionGroup("Send and print")
    if can_change:
        papers.actions += [
            Action(
                "Email the invoice",
                "mail",
                reverse("dashboard:booking_send_invoice", args=[booking.pk]),
                post=True,
            ),
            Action(
                "Resend the last reminder",
                "send",
                reverse("dashboard:booking_resend_reminder", args=[booking.pk]),
                post=True,
            ),
            Action("Issue a manual invoice", "download", _ledger(booking, "manual-invoice")),
        ]
    if user.has_perm(CREW):
        papers.actions.append(
            Action(
                "Print run sheet",
                "printer",
                reverse("dashboard:run_sheet", args=[booking.event_date.isoformat()]),
            )
        )

    risky = ActionGroup("")
    if can_change and booking.status == S.CANCELLED:
        risky.actions.append(Action("Reopen booking", "history", _ledger(booking, "reopen")))
    elif can_change and active and booking.status != S.RETURNED:
        risky.actions.append(
            Action("Cancel booking", "x-circle", _ledger(booking, "cancel"), danger=True)
        )
    return [group for group in (money, work, papers, risky) if group.actions]


def section_data(section, booking, user):
    """The rows one section needs, loaded only when that section is shown."""
    visible = visibility_for(user)
    if section == "items":
        rows = []
        for line in booking.items.select_related("variant__item").order_by("pk"):
            variant = line.variant
            name = variant.item.name
            if variant.name != "Default":
                name = f"{name} ({variant.name})"
            charged = line.quantity - line.package_quantity
            rows.append(
                {
                    "name": name,
                    "quantity": line.quantity,
                    "in_package": line.package_quantity,
                    "price": line.unit_price,
                    "amount": charged * line.unit_price,
                }
            )
        packages = [
            {
                "name": package.name,
                "quantity": package.quantity,
                "price": package.unit_price,
                "amount": package.quantity * package.unit_price,
            }
            for package in booking.packages.order_by("pk")
        ]
        data = {"item_rows": rows, "package_rows": packages}
        if user.has_perm(SEE_SOURCING):
            needs = sourcing.booking_needs(booking)
            sees_cost = user.has_perm(SEE_SOURCING_COST)
            can_edit = user.has_perm(CHANGE_SOURCING)
            awaiting = sourcing.awaiting_payment(booking)
            data["sourcing_rows"] = [
                {
                    "need": need,
                    "can_edit_sourcing": can_edit,
                    "sees_cost": sees_cost,
                    "next_status": sourcing.NEXT_STATUS.get(need.status),
                    "awaiting": awaiting,
                }
                for need in needs
            ]
            data["sees_sourcing_cost"] = sees_cost
            data["sourcing_cost"] = sourcing.cost_of(needs) if sees_cost else None
        return data
    if section == "payments":
        return {
            "payments": list(booking.payments.order_by("-created_at", "-pk")),
            "invoices": list(booking.invoices.order_by("-issued_at", "-pk")),
        }
    if section == "messages":
        return {
            "requests": list(booking.requests.select_related("decided_by").order_by("-created_at")),
            "notifications": [
                (MESSAGE_NAMES.get(note.kind, note.kind.replace("_", " ").capitalize()), note)
                for note in booking.notifications.order_by("-created_at", "-pk")[:30]
            ]
            if user.has_perm(SEE_MESSAGES)
            else [],
        }
    if section == "history":
        return {"log": list(booking.log.select_related("by"))}
    if section == "delivery":
        return {"show_phone": visible.show_phone}
    return {
        "show_phone": visible.show_phone,
        "badge": card_style(booking),
        "today": timezone.localdate(),
    }
