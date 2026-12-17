"""Forms for My bookings: sign-in, and change or cancellation requests."""

from django import forms

from apps.bookings.services.requests import MAX_MESSAGE

INPUT = "input"


class SignInForm(forms.Form):
    contact = forms.CharField(
        label="Email or mobile number",
        max_length=254,
        help_text="The one you booked with. We send you a link to sign in, no password needed.",
        widget=forms.TextInput(
            attrs={"class": INPUT, "autocomplete": "email", "autocapitalize": "off"}
        ),
    )


class RequestForm(forms.Form):
    message = forms.CharField(
        max_length=MAX_MESSAGE,
        widget=forms.Textarea(attrs={"class": f"{INPUT} !h-auto py-2", "rows": 3}),
    )

    def __init__(self, *args, kind, booking_id, **kwargs):
        super().__init__(*args, prefix=kind, **kwargs)
        field = self.fields["message"]
        if kind == "cancel":
            field.label = "Why would you like to cancel?"
        else:
            field.label = "What would you like to change?"
            field.help_text = "For example the date, times, address or items."
        field.widget.attrs["id"] = f"request-{kind}-{booking_id}"
