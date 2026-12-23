"""The person form behind More > People."""

from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from unfold.admin import ModelAdmin
from unfold.forms import AdminPasswordChangeForm, UserChangeForm, UserCreationForm
from unfold.widgets import UnfoldAdminCheckboxSelectMultipleWidget

from apps.dashboard import roles
from apps.dashboard.services import staff_access

GROUP_NAMES = roles.STAFF_GROUP_NAMES


class PersonCreationForm(UserCreationForm):
    def clean_username(self):
        username = super().clean_username()
        return staff_access.normalise_username(username) if username else username


class PersonChangeForm(UserChangeForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "is_staff" in self.fields:
            self.fields["is_staff"].help_text = (
                f"Turned on for anyone in the {GROUP_NAMES} group, and off when they leave. "
                "To stop someone signing in, untick Active."
            )

    def clean_username(self):
        username = staff_access.normalise_username(self.cleaned_data["username"])
        others = User.objects.exclude(pk=self.instance.pk)
        if others.filter(username__iexact=username).exists():
            raise ValidationError(self.instance.unique_error_message(User, ["username"]))
        return username


admin.site.unregister(User)


@admin.register(User)
class PersonAdmin(UserAdmin, ModelAdmin):
    """Groups are plain tick boxes, on the add form too, so a person gets a role in one step."""

    form = PersonChangeForm
    add_form = PersonCreationForm
    change_password_form = AdminPasswordChangeForm
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": ("username", "groups", "usable_password", "password1", "password2"),
            },
        ),
    )
    filter_horizontal = ("user_permissions",)

    def formfield_for_manytomany(self, db_field, request, **kwargs):
        if db_field.name == "groups":
            kwargs["widget"] = UnfoldAdminCheckboxSelectMultipleWidget()
            kwargs["help_text"] = f"Tick {GROUP_NAMES}. Without one of these they can't sign in."
        return super().formfield_for_manytomany(db_field, request, **kwargs)

    def save_related(self, request, form, formsets, change):
        """Group changes set the staff flag by signal; this covers saves that change no group."""
        super().save_related(request, form, formsets, change)
        staff_access.grant_if_in_group(form.instance)

    def response_add(self, request, obj, post_url_continue=None):
        self._confirm(request, obj)
        return super().response_add(request, obj, post_url_continue)

    def response_change(self, request, obj):
        self._confirm(request, obj)
        return super().response_change(request, obj)

    def _confirm(self, request, person):
        """Say exactly what to type at sign-in, or why this person cannot sign in yet."""
        saved = f"Saved. Username: {person.get_username()}"
        if not person.is_active:
            text, level = f"{saved} (can't sign in: not active).", messages.WARNING
        elif not person.is_staff:
            text = f"{saved} (can't sign in until you add them to {GROUP_NAMES})."
            level = messages.WARNING
        else:
            text, level = f"{saved} (they sign in with this name).", messages.SUCCESS
        self.message_user(request, text, level)
