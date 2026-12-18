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
        fields = ["base_price", "caution_fee"]
        labels = {"base_price": "Price per unit", "caution_fee": "Caution deposit per unit"}
        help_texts = {
            "base_price": "Options without their own price use this.",
            "caution_fee": "Refundable. Leave at 0 for none.",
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


# Contact fields the owner may edit, once the settings have them.
CONTACT_FIELDS = ("instagram_url",)


def contacts_form_class():
    """A form for the contact fields SiteSettings has, or None while it has none."""
    present = [name for name in CONTACT_FIELDS if _has_field(SiteSettings, name)]
    if not present:
        return None
    return forms.modelform_factory(SiteSettings, fields=present)


def _has_field(model, name):
    return any(field.name == name for field in model._meta.get_fields())


def without_hidden_initial(form):
    """Compare each field with the saved value, so only real changes are logged."""
    for field in form.fields.values():
        field.show_hidden_initial = False
    return form
