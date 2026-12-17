"""Forms for the public booking flow, one per step. They validate input only, never price."""

import re

from django import forms
from django.urls import reverse
from django.utils.safestring import mark_safe

from apps.bookings.models import EventType, PaymentChoice, PaymentPlan, Surface
from apps.bookings.services import geocoding
from apps.bookings.services.availability import notice_problem
from apps.bookings.services.quote import zone_for_zip
from apps.core import site_settings
from apps.core.forms import INPUT
from apps.notifications.consent import SMS_CONSENT_TEXT

CHOICE_INPUT = "check"


class EventForm(forms.Form):
    event_date = forms.DateField(widget=forms.DateInput(attrs={"class": INPUT, "type": "date"}))
    start_time = forms.TimeField(
        label="Event start time", widget=forms.TimeInput(attrs={"class": INPUT, "type": "time"})
    )
    setup_by_time = forms.TimeField(
        label="Setup finished by",
        help_text="When everything needs to be ready. Usually an hour before the start.",
        widget=forms.TimeInput(attrs={"class": INPUT, "type": "time"}),
    )
    event_type = forms.ChoiceField(
        choices=[("", "Choose one"), *EventType.choices],
        widget=forms.Select(attrs={"class": INPUT}),
    )

    def clean_event_date(self):
        event_date = self.cleaned_data["event_date"]
        problem = notice_problem(event_date)
        if problem:
            raise forms.ValidationError(problem)
        return event_date

    def clean(self):
        cleaned = super().clean()
        start, setup_by = cleaned.get("start_time"), cleaned.get("setup_by_time")
        if start and setup_by and setup_by > start:
            self.add_error("setup_by_time", "Setup must be finished by the event start time.")
        return cleaned

    def to_session(self):
        data = self.cleaned_data
        return {
            "event_date": data["event_date"].isoformat(),
            "start_time": data["start_time"].strftime("%H:%M"),
            "setup_by_time": data["setup_by_time"].strftime("%H:%M"),
            "event_type": data["event_type"],
        }


def _zip_field():
    return forms.CharField(
        label="ZIP code",
        max_length=10,
        required=False,
        help_text="We could not check the address, so we quote delivery by ZIP.",
        widget=forms.TextInput(
            attrs={"class": INPUT, "autocomplete": "postal-code", "inputmode": "numeric"}
        ),
    )


class DeliveryForm(forms.Form):
    """Where to deliver. The address is looked up to find its ZIP and city.

    When the lookup fails or times out, the form shows a ZIP field and goes on with the
    address as typed, so checkout never blocks on the lookup.
    """

    address = forms.CharField(
        label="Delivery address",
        max_length=200,
        help_text="Street, city and ZIP, for example 1500 Main St, Dallas, TX 75201.",
        widget=forms.TextInput(attrs={"class": INPUT, "autocomplete": "street-address"}),
    )
    surface = forms.ChoiceField(
        label="Setup surface",
        choices=Surface.choices,
        widget=forms.RadioSelect(attrs={"class": CHOICE_INPUT}),
    )
    crew_notes = forms.CharField(
        label="Notes for the crew (optional)",
        required=False,
        max_length=1000,
        help_text="Gate codes, parking, stairs, where to set up, power outlets.",
        widget=forms.Textarea(attrs={"class": INPUT, "rows": 3}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.address = None
        bound_zip = self.is_bound and (self.data.get("zip_code") or "").strip()
        unmatched = self.initial.get("zip_code") and self.initial.get("matched") is False
        if bound_zip or unmatched or (self.is_bound and "zip_code" in self.data):
            self._add_zip_field()

    def _add_zip_field(self, hint=""):
        if "zip_code" in self.fields:
            return
        self.fields["zip_code"] = _zip_field()
        self.order_fields(["address", "zip_code", "surface", "crew_notes"])
        if hint and self.is_bound and not self.data.get("zip_code"):
            self.data = self.data.copy()
            self.data["zip_code"] = hint

    def clean(self):
        cleaned = super().clean()
        text = cleaned.get("address")
        if not text:
            return cleaned
        resolution = geocoding.resolve(text, cleaned.get("zip_code", ""))
        if resolution.address is None:
            if resolution.needs_zip:
                self._add_zip_field(resolution.zip_hint)
                field = "zip_code" if cleaned.get("zip_code") else "address"
                self.add_error(field, resolution.error)
            else:
                self.add_error("address", resolution.error)
            return cleaned
        address = resolution.address
        if zone_for_zip(address.zip_code) is None:
            self.add_error(
                "zip_code" if "zip_code" in self.fields else "address",
                f"We do not deliver to ZIP code {address.zip_code} yet. Call or WhatsApp us and "
                "we will see what we can do.",
            )
            return cleaned
        self.address = address
        return cleaned

    def to_session(self):
        address = self.address
        latitude, longitude = address.coordinates()
        return {
            "address": address.text,
            "street": address.street,
            "city": address.city,
            "state": address.state,
            "zip_code": address.zip_code,
            "matched": address.matched,
            "latitude": str(latitude) if latitude is not None else "",
            "longitude": str(longitude) if longitude is not None else "",
            "surface": self.cleaned_data["surface"],
            "crew_notes": self.cleaned_data["crew_notes"].strip(),
        }


class ContactForm(forms.Form):
    name = forms.CharField(
        max_length=150, widget=forms.TextInput(attrs={"class": INPUT, "autocomplete": "name"})
    )
    email = forms.EmailField(
        widget=forms.EmailInput(attrs={"class": INPUT, "autocomplete": "email"})
    )
    phone = forms.CharField(
        max_length=30,
        widget=forms.TextInput(attrs={"class": INPUT, "autocomplete": "tel", "type": "tel"}),
    )
    tax_exempt = forms.BooleanField(
        label="We are a tax-exempt organization",
        required=False,
        widget=forms.CheckboxInput(attrs={"class": CHOICE_INPUT}),
    )
    org_name = forms.CharField(
        label="Organization name",
        max_length=200,
        required=False,
        widget=forms.TextInput(attrs={"class": INPUT, "autocomplete": "organization"}),
    )
    cert_number = forms.CharField(
        label="Exemption certificate number",
        max_length=100,
        required=False,
        widget=forms.TextInput(attrs={"class": INPUT}),
    )
    sms_consent = forms.BooleanField(
        label=SMS_CONSENT_TEXT,
        required=False,
        widget=forms.CheckboxInput(attrs={"class": CHOICE_INPUT}),
    )

    def __init__(self, *args, **kwargs):
        """Leave out the SMS box when texts are off, and tax exemption when requests are off."""
        super().__init__(*args, **kwargs)
        if not site_settings.sms().active:
            del self.fields["sms_consent"]
        if not site_settings.tax_exempt_requests_enabled():
            for name in ("tax_exempt", "org_name", "cert_number"):
                del self.fields[name]

    def clean_phone(self):
        phone = self.cleaned_data["phone"].strip()
        if len(re.sub(r"\D", "", phone)) < 10:
            raise forms.ValidationError("Enter a phone number with area code.")
        return phone

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("tax_exempt"):
            if not (cleaned.get("org_name") or "").strip():
                self.add_error("org_name", "Enter the organization's name.")
            if not (cleaned.get("cert_number") or "").strip():
                self.add_error("cert_number", "Enter the exemption certificate number.")
        return cleaned

    def to_session(self):
        data = self.cleaned_data
        exempt = data.get("tax_exempt", False)
        return {
            "name": data["name"].strip(),
            "email": data["email"],
            "phone": data["phone"],
            "tax_exempt": exempt,
            "org_name": data["org_name"].strip() if exempt else "",
            "cert_number": data["cert_number"].strip() if exempt else "",
            "sms_consent": data.get("sms_consent", False),
        }


class ReviewForm(forms.Form):
    accept_terms = forms.BooleanField(
        required=True,
        error_messages={"required": "Please read and accept the rental terms to check out."},
        widget=forms.CheckboxInput(attrs={"class": CHOICE_INPUT}),
    )
    plan = forms.ChoiceField(
        label="How much to pay now",
        choices=PaymentPlan.choices,
        initial=PaymentPlan.DEPOSIT,
        widget=forms.RadioSelect(attrs={"class": CHOICE_INPUT}),
    )
    choice = forms.ChoiceField(
        label="Payment method",
        choices=PaymentChoice.choices,
        initial=PaymentChoice.STRIPE,
        widget=forms.RadioSelect(attrs={"class": CHOICE_INPUT}),
    )

    def __init__(self, *args, full_only=False, **kwargs):
        """Offer only the plans and payment methods the owner has switched on.

        full_only: the event is inside the balance due window, so no deposit.
        """
        super().__init__(*args, **kwargs)
        if full_only or not site_settings.deposit_allowed():
            self.fields["plan"].choices = [(PaymentPlan.FULL, PaymentPlan.FULL.label)]
            self.fields["plan"].initial = PaymentPlan.FULL
        active = site_settings.active_payment_choices()
        self.fields["choice"].choices = [
            (value, label) for value, label in PaymentChoice.choices if value in active
        ]
        if active and self.fields["choice"].initial not in active:
            self.fields["choice"].initial = active[0]
        terms_url = reverse("core:terms")
        self.fields["accept_terms"].label = mark_safe(  # noqa: S308
            f'I have read and accept the <a href="{terms_url}" target="_blank" '
            'class="font-bold text-brand underline underline-offset-2">rental terms</a>'
        )
