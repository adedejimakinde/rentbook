"""Shared abstract models."""

from django.conf import settings as django_settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class TimeStampedModel(models.Model):
    """Abstract base that records when a row was created and last changed."""

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


IMAGE_MAX_BYTES = 10 * 1024 * 1024


def validate_image_size(file):
    """Reject uploads over 10 MB; they are downscaled afterwards but must be sane to decode."""
    if file.size > IMAGE_MAX_BYTES:
        raise ValidationError("Images must be 10 MB or smaller.")


class RenditionsMixin(models.Model):
    """Fields filled in by the image task: sizes, formats and a blurred placeholder.

    ``renditions`` is a list of {"format", "width", "height", "name"} dicts, one per
    generated file. ``renditions_ready`` is False until the Celery task has run, and
    templates show a placeholder box until then.
    """

    image_width = models.PositiveIntegerField(null=True, blank=True, editable=False)
    image_height = models.PositiveIntegerField(null=True, blank=True, editable=False)
    placeholder = models.TextField(blank=True, editable=False)
    renditions = models.JSONField(default=list, blank=True, editable=False)
    renditions_ready = models.BooleanField(default=False, editable=False)

    class Meta:
        abstract = True

    @classmethod
    def from_db(cls, db, field_names, values):
        """Remember the loaded file name so a replaced upload can be detected on save."""
        instance = super().from_db(db, field_names, values)
        instance._loaded_image_name = instance.image.name if "image" in field_names else None
        return instance


class Review(TimeStampedModel):
    """A real customer review, entered by staff. Only published reviews appear on the site."""

    class Source(models.TextChoices):
        GOOGLE = "google", "Google"
        FACEBOOK = "facebook", "Facebook"
        DIRECT = "direct", "Direct"

    customer_name = models.CharField(max_length=100)
    city = models.CharField(max_length=80, blank=True)
    text = models.TextField()
    rating = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(5)]
    )
    source = models.CharField(max_length=10, choices=Source.choices, default=Source.GOOGLE)
    review_date = models.DateField()
    is_published = models.BooleanField(
        default=False, help_text="Only published reviews are shown on the website."
    )

    class Meta:
        ordering = ["-review_date", "-pk"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(rating__gte=1, rating__lte=5), name="review_rating_1_to_5"
            ),
        ]

    def __str__(self):
        return f"{self.customer_name} ({self.rating}/5)"


class SiteSettings(TimeStampedModel):
    """Owner-controlled switches. One row (pk=1); read it through apps.core.site_settings."""

    online_booking_enabled = models.BooleanField(
        "Online booking", default=True, help_text="Off: the cart and booking flow are paused."
    )
    card_ach_enabled = models.BooleanField("Card and ACH (Stripe)", default=True)
    zelle_enabled = models.BooleanField("Zelle", default=True)
    cashapp_enabled = models.BooleanField("Cash App", default=True)
    bank_deposit_enabled = models.BooleanField("Bank deposit", default=True)
    allow_deposit = models.BooleanField(
        "Allow deposits", default=True, help_text="Off: new online bookings pay in full."
    )
    promo_codes_enabled = models.BooleanField("Promo codes", default=True)
    tax_exempt_requests_enabled = models.BooleanField("Tax-exempt requests", default=True)
    sms_enabled = models.BooleanField("SMS", default=True)
    whatsapp_enabled = models.BooleanField("WhatsApp", default=True)
    owner_alerts_enabled = models.BooleanField(
        "Owner text alerts", default=True, help_text="SMS and WhatsApp alerts to OWNER_PHONE."
    )
    wind_alerts_enabled = models.BooleanField(
        "Wind alerts",
        default=True,
        help_text="Warn the owner when inflatables face high wind. A setting only for now.",
    )
    crew_sees_customer_phone = models.BooleanField(
        "Crew sees customer phone",
        default=True,
        help_text="Tap-to-call on the crew schedule and run sheet.",
    )
    crew_sees_money = models.BooleanField(
        "Crew sees money",
        default=False,
        help_text="Caution amounts and balances to collect on the crew schedule and run sheet.",
    )
    reminder_payment_deadline = models.BooleanField("Manual payment deadline", default=True)
    reminder_balance_due = models.BooleanField("Balance due (first)", default=True)
    reminder_balance_final = models.BooleanField("Balance due (2 days before)", default=True)
    reminder_owner_unpaid = models.BooleanField(
        "Owner alert: balance unpaid 1 day before", default=True
    )
    reminder_pre_event = models.BooleanField("Day-before event reminder", default=True)
    reminder_thank_you = models.BooleanField("Thank-you after the event", default=True)
    show_photo_note = models.BooleanField(
        "Photo note on item pages",
        default=True,
        help_text='Show "Actual item may vary slightly in colour or design." under item photos.',
    )
    founder_name = models.CharField(
        max_length=100,
        blank=True,
        help_text="Shown with the founder photo on the About page. Leave blank to hide the name.",
    )

    class Meta:
        verbose_name = "Site settings"
        verbose_name_plural = "Site settings"

    def __str__(self):
        return "Site settings"


class SiteImage(RenditionsMixin, TimeStampedModel):
    """An owner-uploaded photo for one fixed spot on the site: a home hero tab or the founder."""

    class Slot(models.TextChoices):
        HERO_BIRTHDAYS = "hero_birthdays", "Home hero: Birthdays"
        HERO_WEDDINGS = "hero_weddings", "Home hero: Weddings"
        HERO_CHURCH_SCHOOL = "hero_church_school", "Home hero: Church & school"
        HERO_CELEBRATIONS = "hero_celebrations", "Home hero: Celebrations"
        FOUNDER = "founder", "About page: founder photo"

    settings = models.ForeignKey(SiteSettings, on_delete=models.CASCADE, related_name="images")
    slot = models.CharField(max_length=30, choices=Slot.choices, unique=True)
    image = models.ImageField(upload_to="site/", validators=[validate_image_size])
    alt_text = models.CharField(
        max_length=200, blank=True, help_text="Describe the photo for people using screen readers."
    )

    class Meta:
        ordering = ["slot"]
        verbose_name = "Site photo"

    def __str__(self):
        return self.get_slot_display()


class TeamMember(RenditionsMixin, TimeStampedModel):
    """A person shown in the team section of the About page."""

    name = models.CharField(max_length=100)
    role = models.CharField(max_length=100)
    image = models.ImageField(
        "Photo", upload_to="team/", blank=True, validators=[validate_image_size]
    )
    sort_order = models.PositiveIntegerField("Order", default=0)
    is_active = models.BooleanField(
        "Active", default=True, help_text="Only active members are shown on the About page."
    )

    class Meta:
        ordering = ["sort_order", "name"]
        verbose_name = "Team member"

    def __str__(self):
        return f"{self.name} ({self.role})"


class SiteSettingsChange(TimeStampedModel):
    """Who changed which site settings, and when."""

    settings = models.ForeignKey(SiteSettings, on_delete=models.CASCADE, related_name="changes")
    changed_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    changes = models.JSONField(help_text="Field name to [old, new].")

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Change on {self.created_at:%Y-%m-%d %H:%M}"
