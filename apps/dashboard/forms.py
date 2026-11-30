"""Forms for the staff dashboard."""

from django import forms

from apps.catalogue.models import validate_image_size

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
