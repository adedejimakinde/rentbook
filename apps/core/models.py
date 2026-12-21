"""Shared abstract models."""

from decimal import Decimal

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


class DepositType(models.TextChoices):
    PERCENT = "percent", "A percent of the total"
    FIXED = "fixed", "A fixed amount"


class UnpaidBalanceAction(models.TextChoices):
    REMIND = "remind", "Remind only"
    FLAG = "flag", "Flag for review (Needs attention)"


def default_deposit_percent():
    """The starting deposit percent, from the DEPOSIT_PERCENT environment setting."""
    return Decimal(django_settings.DEPOSIT_PERCENT)


def default_balance_due_days():
    """The starting balance due window, from the BALANCE_DUE_DAYS_BEFORE environment setting."""
    return django_settings.BALANCE_DUE_DAYS_BEFORE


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
    hide_stock_from_customers = models.BooleanField(
        "Hide stock from customers",
        default=True,
        help_text="Customers never see stock counts and can book any active item on any date; "
        "the extra is sourced from vendors. Turn off to show stock and cap bookings at it.",
    )
    sourcing_alerts_enabled = models.BooleanField(
        "Alert me about items to source",
        default=True,
        help_text="An email, and a text when owner alerts are on, when a booking needs items "
        "rented in from other vendors or needs more of them.",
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
    instagram_url = models.URLField(
        "Instagram link",
        blank=True,
        help_text=(
            "Your Instagram profile, for example https://www.instagram.com/yourname. Shown in "
            "the footer and the Instagram section of the home page. Leave blank to hide both."
        ),
    )

    deposit_type = models.CharField(
        "Deposit is",
        max_length=10,
        choices=DepositType.choices,
        default=DepositType.PERCENT,
    )
    deposit_percent = models.DecimalField(
        "Deposit percent",
        max_digits=5,
        decimal_places=2,
        default=default_deposit_percent,
        validators=[MinValueValidator(Decimal("1")), MaxValueValidator(Decimal("100"))],
        help_text="Share of the rental total, when the deposit is a percent.",
    )
    deposit_fixed_amount = models.DecimalField(
        "Deposit fixed amount",
        max_digits=10,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0)],
        help_text="Dollar amount, when the deposit is a fixed amount.",
    )
    deposit_minimum = models.DecimalField(
        "Minimum deposit",
        max_digits=10,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0)],
        help_text="The deposit is never less than this (or the whole total, if smaller).",
    )
    balance_due_days = models.PositiveSmallIntegerField(
        "Balance due (days before the event)",
        default=default_balance_due_days,
        validators=[MaxValueValidator(365)],
        help_text="Bookings made inside this window pay in full.",
    )
    unpaid_balance_action = models.CharField(
        "If the balance is unpaid at the due date",
        max_length=10,
        choices=UnpaidBalanceAction.choices,
        default=UnpaidBalanceAction.REMIND,
        help_text="Bookings are never cancelled automatically.",
    )
    flexible_instalments = models.BooleanField(
        "Flexible instalments",
        default=False,
        help_text="Customers may pay any amount toward the balance, as often as they like.",
    )
    instalment_minimum = models.DecimalField(
        "Smallest instalment",
        max_digits=10,
        decimal_places=2,
        default=Decimal("25.00"),
        validators=[MinValueValidator(Decimal("1.00"))],
        help_text="A smaller balance can always be paid off in one go.",
    )

    class Meta:
        verbose_name = "Site settings"
        verbose_name_plural = "Site settings"

    def __str__(self):
        return "Site settings"

    def clean(self):
        """A fixed deposit needs an amount."""
        if self.deposit_type == DepositType.FIXED and not self.deposit_fixed_amount:
            raise ValidationError({"deposit_fixed_amount": "Enter the fixed deposit amount."})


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
