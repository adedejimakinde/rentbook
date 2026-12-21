"""The owner's switches (SiteSettings), cached, and what is actually available.

A channel or payment method is active only when its technical settings are
configured AND its switch is on. Every view and service reads the switches
through this module.
"""

from dataclasses import dataclass

from django.conf import settings
from django.core.cache import cache

CACHE_KEY = "core:site_settings"
CACHE_SECONDS = 300


def get():
    """The single SiteSettings row, from the cache when possible (created on first use)."""
    from apps.core.models import SiteSettings

    row = cache.get(CACHE_KEY)
    if row is None:
        row, _ = SiteSettings.objects.get_or_create(pk=1)
        cache.set(CACHE_KEY, row, CACHE_SECONDS)
    return row


def forget():
    """Drop the cached row so the next read sees the database."""
    cache.delete(CACHE_KEY)


def _missing(*names):
    return [name for name in names if not str(getattr(settings, name, "") or "").strip()]


@dataclass(frozen=True)
class Availability:
    label: str
    switch: str
    switched_on: bool
    missing: tuple

    @property
    def configured(self):
        return not self.missing

    @property
    def active(self):
        return self.configured and self.switched_on


def _sms_missing():
    return _missing("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_FROM_NUMBER")


def _whatsapp_missing():
    missing = _missing("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_WHATSAPP_FROM")
    if not getattr(settings, "WHATSAPP_ENABLED", False):
        missing.insert(0, "WHATSAPP_ENABLED")
    return missing


PAYMENT_SETTINGS = {
    "stripe": ("card_ach_enabled", ("STRIPE_SECRET_KEY",)),
    "zelle": ("zelle_enabled", ("ZELLE_RECIPIENT", "ZELLE_NAME")),
    "cashapp": ("cashapp_enabled", ("CASHAPP_TAG",)),
    "bank_deposit": (
        "bank_deposit_enabled",
        ("BANK_NAME", "BANK_ACCOUNT_NAME", "BANK_ACCOUNT_NUMBER", "BANK_ROUTING_NUMBER"),
    ),
}


def payment_method(choice, row=None):
    """Availability of a payment choice ("stripe", "zelle", "cashapp", "bank_deposit")."""
    from apps.bookings.models import PaymentChoice

    row = row or get()
    switch, names = PAYMENT_SETTINGS[choice]
    return Availability(
        PaymentChoice(choice).label, switch, getattr(row, switch), tuple(_missing(*names))
    )


def payment_method_active(choice):
    return payment_method(choice).active


def active_payment_choices():
    """The payment choices new online bookings may use, in display order."""
    return [choice for choice in PAYMENT_SETTINGS if payment_method_active(choice)]


def sms(row=None):
    row = row or get()
    return Availability("SMS", "sms_enabled", row.sms_enabled, tuple(_sms_missing()))


def whatsapp(row=None):
    row = row or get()
    return Availability(
        "WhatsApp", "whatsapp_enabled", row.whatsapp_enabled, tuple(_whatsapp_missing())
    )


def owner_alerts(row=None):
    row = row or get()
    return Availability(
        "Owner text alerts",
        "owner_alerts_enabled",
        row.owner_alerts_enabled,
        tuple(_missing("OWNER_PHONE")),
    )


def all_availability(row=None):
    """Every channel and payment method with whether it is configured and switched on."""
    row = row or get()
    return [
        *(payment_method(choice, row) for choice in PAYMENT_SETTINGS),
        sms(row),
        whatsapp(row),
        owner_alerts(row),
    ]


def online_booking_enabled():
    return get().online_booking_enabled


def deposit_allowed():
    return get().allow_deposit


def promo_codes_enabled():
    return get().promo_codes_enabled


def tax_exempt_requests_enabled():
    return get().tax_exempt_requests_enabled


def reminder_enabled(switch):
    return getattr(get(), switch)


# The on/off settings staff can flip one at a time from the dashboard's More pages.
SWITCHES = (
    "online_booking_enabled",
    "allow_deposit",
    "card_ach_enabled",
    "zelle_enabled",
    "cashapp_enabled",
    "bank_deposit_enabled",
    "promo_codes_enabled",
    "tax_exempt_requests_enabled",
    "crew_sees_customer_phone",
    "crew_sees_money",
    "sms_enabled",
    "whatsapp_enabled",
    "owner_alerts_enabled",
    "wind_alerts_enabled",
    "reminder_payment_deadline",
    "reminder_balance_due",
    "reminder_balance_final",
    "reminder_owner_unpaid",
    "reminder_pre_event",
    "reminder_thank_you",
    "show_photo_note",
    "hide_stock_from_customers",
    "sourcing_alerts_enabled",
)


def crew_sees_customer_phone():
    return get().crew_sees_customer_phone


def crew_sees_money():
    return get().crew_sees_money


def sourcing_alerts_enabled():
    return get().sourcing_alerts_enabled


def hide_stock():
    """True when customers see no stock and extra units are sourced from vendors."""
    return get().hide_stock_from_customers


def set_switch(name, value, *, by):
    """Turn one owner switch on or off and log who changed it and when.

    Returns True when the value changed. Only the switches in SWITCHES
    can be set here; the log has the same shape the admin writes.
    """
    from django.db import transaction

    from apps.core.models import SiteSettings, SiteSettingsChange

    if name not in SWITCHES:
        raise ValueError(f"{name} is not a switch.")
    value = bool(value)
    with transaction.atomic():
        get()
        row = SiteSettings.objects.select_for_update().get(pk=1)
        old = getattr(row, name)
        if old == value:
            return False
        setattr(row, name, value)
        row.save(update_fields=[name, "updated_at"])
        SiteSettingsChange.objects.create(settings=row, changed_by=by, changes={name: [old, value]})
    return True


def describe(value):
    """A short, JSON-safe description of a setting's value for the change log."""
    if isinstance(value, bool) or value is None:
        return value
    return str(value)


def save_form(form, *, by):
    """Save a SiteSettings model form and log which fields changed, from what, and by whom.

    Returns True when anything changed. The log has the same shape the admin writes.
    """
    from django.db import transaction

    from apps.core.models import SiteSettingsChange

    changes = {
        name: [describe(form.initial.get(name)), describe(form.cleaned_data.get(name))]
        for name in form.changed_data
    }
    with transaction.atomic():
        row = form.save()
        if changes:
            SiteSettingsChange.objects.create(settings=row, changed_by=by, changes=changes)
    return bool(changes)
