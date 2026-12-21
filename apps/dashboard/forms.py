"""Forms for the staff dashboard."""

from django import forms

from apps.catalogue.models import Item, ItemVariant, validate_image_size
from apps.core.models import SiteSettings

MAX_PHOTOS = 12


class MultipleImageInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleImageField(forms.ImageField):
    """An image field that takes several files at once and checks each one."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", MultipleImageInput(attrs={"accept": "image/*"}))
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        files = data if isinstance(data, list | tuple) else [data]
        files = [upload for upload in files if upload]
        if not files:
            raise forms.ValidationError("Choose at least one photo.")
        if len(files) > MAX_PHOTOS:
            raise forms.ValidationError(f"Upload up to {MAX_PHOTOS} photos at a time.")
        cleaned = []
        for upload in files:
            validate_image_size(upload)
            cleaned.append(super().clean(upload, initial))
        return cleaned


class PhotoUploadForm(forms.Form):
    photos = MultipleImageField(
        label="Add photos",
        help_text="JPEG, PNG or WebP, up to 10 MB each. Location data is removed.",
    )


class ItemPricesForm(forms.ModelForm):
    """The prices on an item, from the Items screen."""

    class Meta:
        model = Item
        fields = ["base_price", "caution_fee", "can_source_from_vendors"]
        labels = {"base_price": "Price per unit", "caution_fee": "Caution deposit per unit"}
        help_texts = {
            "base_price": "Options without their own price use this.",
            "caution_fee": "Refundable. Leave at 0 for none.",
            "can_source_from_vendors": "When a booking needs more than you own, rent the extra "
            "from other vendors. Off: customers can book only what you own.",
        }


class OptionForm(forms.ModelForm):
    """One option (variant) of an item: its name, its own price and how many units are owned."""

    class Meta:
        model = ItemVariant
        fields = ["name", "price_override", "stock_quantity"]
        labels = {
            "name": "Option",
            "price_override": "Own price",
            "stock_quantity": "Units owned",
        }
        help_texts = {
            "price_override": "Blank: uses the item price.",
            "stock_quantity": "Include damaged and under-repair units.",
        }


OptionFormSet = forms.inlineformset_factory(
    Item, ItemVariant, form=OptionForm, extra=0, can_delete=False
)


class PaymentPlanForm(forms.ModelForm):
    class Meta:
        model = SiteSettings
        fields = [
            "deposit_type",
            "deposit_percent",
            "deposit_fixed_amount",
            "deposit_minimum",
            "balance_due_days",
            "unpaid_balance_action",
            "flexible_instalments",
            "instalment_minimum",
        ]


class FounderForm(forms.ModelForm):
    class Meta:
        model = SiteSettings
        fields = ["founder_name"]


class ContactsForm(forms.ModelForm):
    """The contact details the owner edits here; the rest come from the environment."""

    class Meta:
        model = SiteSettings
        fields = ["instagram_url"]
        widgets = {
            "instagram_url": forms.URLInput(
                attrs={"placeholder": "https://www.instagram.com/yourname", "inputmode": "url"}
            )
        }


def without_hidden_initial(form):
    """Compare each field with the saved value, so only real changes are logged."""
    for field in form.fields.values():
        field.show_hidden_initial = False
    return form


class SourcingNeedForm(forms.Form):
    """The vendor's details for units rented in. Cost is left out for staff who may not see it."""

    vendor_name = forms.CharField(label="Vendor", max_length=150, required=False)
    vendor_phone = forms.CharField(
        label="Vendor phone",
        max_length=30,
        required=False,
        widget=forms.TextInput(attrs={"type": "tel", "autocomplete": "off"}),
    )
    cost = forms.DecimalField(
        label="What the vendor charges",
        max_digits=10,
        decimal_places=2,
        min_value=0,
        required=False,
        help_text="In dollars, for all these units. Only you see this.",
    )
    notes = forms.CharField(
        label="Notes", required=False, widget=forms.Textarea(attrs={"rows": 2}), max_length=1000
    )

    def __init__(self, *args, show_cost=True, **kwargs):
        super().__init__(*args, **kwargs)
        if not show_cost:
            del self.fields["cost"]
