"""The owner's on/off settings, grouped by the More page that shows them.

Each switch saves on its own as soon as it is tapped, through site_settings.set_switch, which
logs who changed it, from what, and when (the same change history the admin shows).
"""

from dataclasses import dataclass, field

from django.core.exceptions import FieldDoesNotExist

from apps.core import site_settings
from apps.core.models import SiteSettings

CHANGE_PERMISSION = "core.change_sitesettings"
VIEW_PERMISSION = "core.view_sitesettings"


@dataclass
class SwitchRow:
    name: str
    label: str
    hint: str
    on: bool
    note: str = ""


@dataclass
class SwitchGroup:
    title: str
    rows: list = field(default_factory=list)


# page -> [(group title, [(field, label, hint)])]
PAGES = {
    "site": [
        (
            "Booking",
            [
                (
                    "online_booking_enabled",
                    "Online booking",
                    "Customers can book and pay on the website",
                ),
                ("allow_deposit", "Deposits", "Customers may pay a deposit now and the rest later"),
            ],
        ),
        (
            "Stock",
            [
                (
                    "hide_stock_from_customers",
                    "Hide stock from customers",
                    "No stock counts on the website; extra units come from other vendors",
                ),
                (
                    "sourcing_alerts_enabled",
                    "Alert me about items to source",
                    "Email, and a text when alerts to you are on, when a booking needs more "
                    "than you own",
                ),
            ],
        ),
        (
            "Ways to pay",
            [
                ("card_ach_enabled", "Card and bank transfer", "Paid through Stripe"),
                ("zelle_enabled", "Zelle", "You mark it received"),
                ("cashapp_enabled", "Cash App", "You mark it received"),
                ("bank_deposit_enabled", "Bank deposit", "You mark it received"),
            ],
        ),
        (
            "Quotes",
            [
                ("promo_codes_enabled", "Promo codes", "Customers can enter a discount code"),
                (
                    "tax_exempt_requests_enabled",
                    "Tax-exempt requests",
                    "Churches and schools can ask for no sales tax",
                ),
            ],
        ),
        (
            "Crew",
            [
                (
                    "crew_sees_customer_phone",
                    "Crew sees customer phone",
                    "Tap-to-call on the crew schedule",
                ),
                ("crew_sees_money", "Crew sees money", "Caution amounts and balances to collect"),
            ],
        ),
    ],
    "messages": [
        (
            "Texts and alerts",
            [
                ("sms_enabled", "Text messages", "Payment and pre-event texts to customers"),
                ("whatsapp_enabled", "WhatsApp", "The same messages on WhatsApp"),
                (
                    "owner_alerts_enabled",
                    "Alerts to me",
                    "A text when a booking or payment comes in",
                ),
                ("wind_alerts_enabled", "Wind alerts", "Warn me when inflatables face high wind"),
            ],
        ),
        (
            "Reminders",
            [
                (
                    "reminder_payment_deadline",
                    "Payment deadline",
                    "Zelle, Cash App or bank customers, 4 hours before the hold ends",
                ),
                ("reminder_balance_due", "Balance due", "With a pay link, on the balance due date"),
                ("reminder_balance_final", "Final balance reminder", "2 days before the event"),
                ("reminder_owner_unpaid", "Unpaid balance alert to me", "1 day before the event"),
                ("reminder_pre_event", "Day-before reminder", "Delivery details for the customer"),
                ("reminder_thank_you", "Thank you", "After the event, with the review link"),
            ],
        ),
    ],
    "about": [
        (
            "Item pages",
            [
                (
                    "show_photo_note",
                    "Photo note",
                    '"Actual item may vary slightly in colour or design."',
                ),
            ],
        ),
    ],
}

SWITCH_NAMES = frozenset(
    name for groups in PAGES.values() for _, rows in groups for name, *_ in rows
)


def _note(name, row):
    if name == "sms_enabled" and not site_settings.sms(row).configured:
        return "Texting is not set up yet, so none are sent."
    if name == "whatsapp_enabled" and not site_settings.whatsapp(row).configured:
        return "WhatsApp is not set up yet, so none are sent."
    return ""


def groups(page, row=None):
    """The switch groups for one page, with each switch's current state."""
    row = row or site_settings.get()
    return [
        SwitchGroup(
            title,
            [
                SwitchRow(name, label, hint, getattr(row, name), _note(name, row))
                for name, label, hint in rows
            ],
        )
        for title, rows in PAGES[page]
    ]


def page_of(name):
    """The page a switch lives on."""
    return next(
        page
        for page, groups in PAGES.items()
        for _, rows in groups
        if any(row[0] == name for row in rows)
    )


def can_view(user):
    return user.has_perm(VIEW_PERMISSION) or user.has_perm(CHANGE_PERMISSION)


def can_change(user):
    return user.has_perm(CHANGE_PERMISSION)


LABELS = {name: label for groups in PAGES.values() for _, rows in groups for name, label, _ in rows}


def _label(name):
    if name in LABELS:
        return LABELS[name]
    try:
        return str(SiteSettings._meta.get_field(name).verbose_name).capitalize()
    except FieldDoesNotExist:  # a field removed since the change was logged
        return name.replace("_", " ").capitalize()


def _shown(value):
    if value is True:
        return "on"
    if value is False:
        return "off"
    return value or "blank"


@dataclass
class HistoryRow:
    text: str
    when: object
    by: object


def history(row=None, limit=10):
    """The latest setting changes in plain words: "Zelle off, Deposit percent: 30"."""
    row = row or site_settings.get()
    changes = row.changes.select_related("changed_by")[:limit] if row.pk else []
    return [
        HistoryRow(
            ", ".join(
                f"{_label(name)} {_shown(new)}"
                if isinstance(new, bool)
                else f"{_label(name)}: {_shown(new)}"
                for name, (_, new) in change.changes.items()
            ),
            change.created_at,
            change.changed_by,
        )
        for change in changes
    ]
