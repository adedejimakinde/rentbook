"""Back-office screens for site content and the owner's site settings."""

from django.contrib import admin
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from unfold.admin import ModelAdmin, TabularInline

from apps.core import site_settings
from apps.core.models import Review, SiteImage, SiteSettings, SiteSettingsChange, TeamMember


@admin.register(Review)
class ReviewAdmin(ModelAdmin):
    """Staff enter real reviews here and choose which ones the website shows."""

    list_display = ("customer_name", "city", "rating", "source", "review_date", "is_published")
    list_filter = ("is_published", "source", "rating")
    list_editable = ("is_published",)
    search_fields = ("customer_name", "city", "text")
    date_hierarchy = "review_date"
    fields = ("customer_name", "city", "rating", "source", "review_date", "text", "is_published")


TONES = {
    "success": "badge-success",
    "warning": "badge-warning",
    "danger": "badge-danger",
}


class SiteImageInline(TabularInline):
    """One photo per home hero tab, plus the founder photo for the About page.

    Sizes are generated in the background after saving; a tab without a photo shows
    the purple placeholder.
    """

    model = SiteImage
    fields = ["slot", "image", "alt_text"]
    extra = 0
    max_num = len(SiteImage.Slot.choices)
    verbose_name = "Photo"
    verbose_name_plural = "Home hero and About photos"


@admin.register(TeamMember)
class TeamMemberAdmin(ModelAdmin):
    """The team section of the About page. It is hidden while no member is active."""

    list_display = ("name", "role", "sort_order", "is_active")
    list_editable = ("sort_order", "is_active")
    fields = ("name", "role", "image", "sort_order", "is_active")
    search_fields = ("name", "role")


def _describe(value):
    """A short, JSON-safe description of a setting's value for the change log."""
    if isinstance(value, bool) or value is None:
        return value
    return str(value)


def _shown(value):
    """How a logged value reads in the change history."""
    if isinstance(value, bool):
        return "on" if value else "off"
    return value or "blank"


@admin.register(SiteSettings)
class SiteSettingsAdmin(ModelAdmin):
    inlines = [SiteImageInline]
    fieldsets = [
        ("Status", {"fields": ["availability", "change_history"]}),
        ("Booking", {"fields": ["online_booking_enabled", "allow_deposit"]}),
        (
            "Payment plan",
            {
                "description": (
                    "Applies to new bookings. Existing bookings keep the terms they were booked on."
                ),
                "fields": [
                    "deposit_type",
                    "deposit_percent",
                    "deposit_fixed_amount",
                    "deposit_minimum",
                    "balance_due_days",
                    "unpaid_balance_action",
                    "flexible_instalments",
                    "instalment_minimum",
                ],
            },
        ),
        (
            "Payment methods",
            {
                "fields": [
                    "card_ach_enabled",
                    "zelle_enabled",
                    "cashapp_enabled",
                    "bank_deposit_enabled",
                ]
            },
        ),
        ("Quotes", {"fields": ["promo_codes_enabled", "tax_exempt_requests_enabled"]}),
        (
            "Messages",
            {
                "fields": [
                    "sms_enabled",
                    "whatsapp_enabled",
                    "owner_alerts_enabled",
                    "wind_alerts_enabled",
                ]
            },
        ),
        ("Crew", {"fields": ["crew_sees_customer_phone", "crew_sees_money"]}),
        ("Website", {"fields": ["show_photo_note", "founder_name", "instagram_url"]}),
        (
            "Reminders",
            {
                "fields": [
                    "reminder_payment_deadline",
                    "reminder_balance_due",
                    "reminder_balance_final",
                    "reminder_owner_unpaid",
                    "reminder_pre_event",
                    "reminder_thank_you",
                ]
            },
        ),
    ]
    readonly_fields = ["availability", "change_history"]

    @admin.display(description="What customers can use now")
    def availability(self, row):
        rows = []
        for item in site_settings.all_availability(row):
            if item.active:
                state, tone = "Available", "success"
            elif not item.configured:
                state, tone = (
                    f"Unavailable: not configured (set {', '.join(item.missing)})",
                    "danger",
                )
            else:
                state, tone = "Off: switched off below", "warning"
            rows.append((item.label, TONES[tone], state))
        return format_html(
            '<ul class="grid list-none gap-2 p-0 m-0">{}</ul>',
            format_html_join(
                "",
                '<li class="flex flex-wrap items-center gap-2"><strong>{}</strong>'
                '<span class="badge {} whitespace-normal [overflow-wrap:anywhere]">{}</span></li>',
                rows,
            ),
        )

    @admin.display(description="Change history")
    def change_history(self, row):
        changes = row.changes.select_related("changed_by")[:20] if row.pk else []
        items = [
            (
                timezone.localtime(change.created_at).strftime("%b %d, %Y %H:%M"),
                change.changed_by or "unknown",
                ", ".join(f"{name}: {_shown(new)}" for name, (_, new) in change.changes.items()),
            )
            for change in changes
        ]
        if not items:
            return "No changes yet."
        return format_html(
            '<ul class="grid list-none gap-1.5 p-0 m-0">{}</ul>',
            format_html_join("", "<li>{} by <strong>{}</strong>: {}</li>", items),
        )

    def get_form(self, request, obj=None, change=False, **kwargs):
        """Compare each field with the saved value, so only real changes are logged.

        Fields with a callable default (the deposit percent and due days, seeded
        from the environment) would otherwise be compared with a hidden copy.
        """
        form = super().get_form(request, obj, change=change, **kwargs)
        for field in form.base_fields.values():
            field.show_hidden_initial = False
        return form

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        """A link typed without https:// gets it, ahead of Django 6's default."""
        if db_field.name == "instagram_url":
            kwargs["assume_scheme"] = "https"
        return super().formfield_for_dbfield(db_field, request, **kwargs)

    def has_add_permission(self, request):
        return not SiteSettings.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        """There is one row: open it."""
        row = site_settings.get()
        return redirect(reverse("admin:core_sitesettings_change", args=[row.pk]))

    def save_model(self, request, obj, form, change):
        """Save, and record which switches changed, from what to what, and by whom."""
        changes = {
            name: [_describe(form.initial.get(name)), _describe(form.cleaned_data.get(name))]
            for name in form.changed_data
        }
        super().save_model(request, obj, form, change)
        if changes:
            SiteSettingsChange.objects.create(
                settings=obj, changed_by=request.user, changes=changes
            )
