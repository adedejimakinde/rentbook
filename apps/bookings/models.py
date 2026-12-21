"""Booking models: a customer's booking and the variants it reserves."""

from decimal import Decimal

from django.conf import settings
from django.contrib.postgres.fields import ArrayField
from django.contrib.postgres.indexes import GinIndex
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import DecimalField, ExpressionWrapper, F, ProtectedError, Q, Sum
from django.db.models.functions import Lower

from apps.core.models import TimeStampedModel


def normalise_zip(value):
    """Return the 5-digit ZIP from user input ("75001" or "75001-1234"), or "" if invalid."""
    digits = str(value or "").strip().split("-")[0]
    return digits if len(digits) == 5 and digits.isdigit() else ""


class DeliveryZone(TimeStampedModel):
    """A group of ZIP codes served for the same delivery and setup fees."""

    name = models.CharField(max_length=100, unique=True)
    zip_codes = ArrayField(
        models.CharField(max_length=5),
        help_text="5-digit ZIP codes, separated by commas.",
    )
    delivery_fee = models.DecimalField(
        max_digits=10, decimal_places=2, default=0, validators=[MinValueValidator(0)]
    )
    setup_fee = models.DecimalField(
        max_digits=10, decimal_places=2, default=0, validators=[MinValueValidator(0)]
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        indexes = [GinIndex(fields=["zip_codes"], name="delivery_zone_zip_codes_gin")]

    def __str__(self):
        return self.name

    def clean(self):
        """ZIPs must be valid, and a ZIP belongs to at most one active zone."""
        raw = self.zip_codes or []
        cleaned = [normalise_zip(code) for code in raw]
        invalid = [str(code) for code, zip_code in zip(raw, cleaned, strict=True) if not zip_code]
        if invalid:
            raise ValidationError({"zip_codes": f"Not a 5-digit ZIP code: {', '.join(invalid)}."})
        self.zip_codes = sorted(set(cleaned))
        if not self.is_active:
            return
        clashes = DeliveryZone.objects.filter(
            is_active=True, zip_codes__overlap=self.zip_codes
        ).exclude(pk=self.pk)
        problems = [
            f"{', '.join(sorted(set(zone.zip_codes) & set(self.zip_codes)))} already in {zone.name}"
            for zone in clashes
        ]
        if problems:
            raise ValidationError(
                {"zip_codes": "A ZIP can be in only one active zone: " + "; ".join(problems) + "."}
            )


class PromoCode(TimeStampedModel):
    """A discount code taking a percentage or a fixed amount off items and packages."""

    code = models.CharField(max_length=40, help_text="Not case-sensitive.")
    percent_off = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.01")), MaxValueValidator(100)],
    )
    amount_off = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    valid_from = models.DateTimeField(null=True, blank=True)
    valid_until = models.DateTimeField(null=True, blank=True)
    min_subtotal = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0)],
        help_text="Smallest items and packages subtotal the code applies to.",
    )
    max_uses = models.PositiveIntegerField(
        null=True, blank=True, help_text="Leave empty for unlimited uses."
    )
    uses_count = models.PositiveIntegerField(
        default=0, help_text="Bookings that used this code and made a payment."
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["code"]
        constraints = [
            models.UniqueConstraint(Lower("code"), name="promo_code_unique_case_insensitive"),
            models.CheckConstraint(
                condition=(
                    Q(percent_off__isnull=False, amount_off__isnull=True)
                    | Q(percent_off__isnull=True, amount_off__isnull=False)
                ),
                name="promo_percent_or_amount_not_both",
            ),
            models.CheckConstraint(
                condition=Q(percent_off__isnull=True)
                | (Q(percent_off__gt=0) & Q(percent_off__lte=100)),
                name="promo_percent_in_range",
            ),
            models.CheckConstraint(
                condition=Q(amount_off__isnull=True) | Q(amount_off__gt=0),
                name="promo_amount_positive",
            ),
        ]

    def __str__(self):
        return self.code

    def clean(self):
        """Store the code upper-case and require exactly one kind of discount."""
        self.code = (self.code or "").strip().upper()
        if (self.percent_off is None) == (self.amount_off is None):
            raise ValidationError("Set either a percent off or an amount off, not both.")
        if self.valid_from and self.valid_until and self.valid_until <= self.valid_from:
            raise ValidationError({"valid_until": "Must be after the start of validity."})

    @property
    def is_used_up(self):
        """True when the code has reached its maximum number of uses."""
        return self.max_uses is not None and self.uses_count >= self.max_uses


class BookingDeleteRefused(ProtectedError):
    """Raised when something tries to delete a booking that holds stock or has payments.

    A ProtectedError, so callers that already handle protected deletes (the
    admin among them) show it as a refusal rather than a server error.
    """

    def __init__(self, message, booking):
        super().__init__(message, [booking])

    def __str__(self):
        return self.args[0]


def check_deletable(booking):
    """Raise BookingDeleteRefused if the booking holds stock or has any payment entry."""
    from apps.bookings.services import lifecycle

    if lifecycle.holds_stock(booking):
        raise BookingDeleteRefused(
            f"{booking} holds stock and cannot be deleted. Cancel it.", booking
        )
    if booking.payments.exists():
        raise BookingDeleteRefused(f"{booking} has payments on it and cannot be deleted.", booking)


class BookingQuerySet(models.QuerySet):
    def delete(self):
        """Refuse the whole delete, before anything is removed, if any booking is live."""
        for booking in self:
            check_deletable(booking)
        return super().delete()


class EventType(models.TextChoices):
    BIRTHDAY = "birthday", "Birthday party"
    WEDDING = "wedding", "Wedding"
    CORPORATE = "corporate", "Corporate event"
    SCHOOL = "school", "School event"
    CHURCH = "church", "Church event"
    COMMUNITY = "community", "Community or festival"
    OTHER = "other", "Other"


class Surface(models.TextChoices):
    GRASS = "grass", "Grass"
    CONCRETE = "concrete", "Concrete or pavement"
    INDOOR = "indoor", "Indoor"


class PaymentChoice(models.TextChoices):
    """How the customer said they would pay when booking online."""

    STRIPE = "stripe", "Card or bank account (ACH)"
    ZELLE = "zelle", "Zelle"
    CASHAPP = "cashapp", "Cash App"
    BANK_DEPOSIT = "bank_deposit", "Bank deposit"


MANUAL_PAYMENT_CHOICES = (PaymentChoice.ZELLE, PaymentChoice.CASHAPP, PaymentChoice.BANK_DEPOSIT)


class PaymentPlan(models.TextChoices):
    DEPOSIT = "deposit", "Pay deposit"
    FULL = "full", "Pay in full"


class Booking(TimeStampedModel):
    """A customer's request for items on one event date."""

    class Status(models.TextChoices):
        ENQUIRY = "enquiry", "Enquiry"
        QUOTED = "quoted", "Quoted"
        HELD = "held", "Held"
        DEPOSIT_PAID = "deposit_paid", "Deposit paid"
        PAID = "paid", "Paid"
        DELIVERED = "delivered", "Delivered"
        RETURNED = "returned", "Returned"
        CANCELLED = "cancelled", "Cancelled"
        EXPIRED = "expired", "Expired"

    customer_name = models.CharField(max_length=150)
    email = models.EmailField()
    phone = models.CharField(max_length=30)
    event_date = models.DateField(db_index=True)
    delivery_address = models.TextField()
    city = models.CharField(max_length=100, blank=True, help_text="Delivery city.")
    zip_code = models.CharField(
        max_length=5, blank=True, help_text="Delivery ZIP the fees were quoted for."
    )
    latitude = models.DecimalField(
        max_digits=9, decimal_places=6, null=True, blank=True, help_text="From the address lookup."
    )
    longitude = models.DecimalField(
        max_digits=9, decimal_places=6, null=True, blank=True, help_text="From the address lookup."
    )
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.ENQUIRY, db_index=True
    )
    hold_expires_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When a held booking lapses and releases its stock.",
    )
    delivery_fee = models.DecimalField(
        max_digits=10, decimal_places=2, default=0, validators=[MinValueValidator(0)]
    )
    setup_fee = models.DecimalField(
        max_digits=10, decimal_places=2, default=0, validators=[MinValueValidator(0)]
    )
    discount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0)],
        help_text="Taken off items and packages only.",
    )
    tax = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0)],
        help_text=(
            "Sales tax on the lines after discount. Recalculated whenever staff save the "
            "booking, until it has a payment."
        ),
    )
    caution_fee = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0)],
        help_text=(
            "Refundable caution deposit, collected on top of the rental total. "
            "Recalculated from the lines whenever staff save the booking, until it has a payment."
        ),
    )
    promo_code = models.ForeignKey(
        PromoCode, on_delete=models.PROTECT, null=True, blank=True, related_name="bookings"
    )
    promo_redeemed_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the booking's first payment was checked against the promo code.",
    )
    needs_attention = models.BooleanField(
        default=False,
        db_index=True,
        help_text="Set when a payment or refund leaves the booking needing staff follow-up.",
    )

    delivery_override_note = models.TextField(
        blank=True,
        help_text="Why the booking was delivered with money or a payment outstanding.",
    )
    delivery_override_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="delivery_overrides",
    )
    delivery_override_at = models.DateTimeField(null=True, blank=True)

    clearing_override_note = models.TextField(
        blank=True,
        help_text="Cancellations and line changes made while an ACH payment was clearing.",
    )
    clearing_override_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="clearing_overrides",
    )
    clearing_override_at = models.DateTimeField(null=True, blank=True)

    tax_exempt = models.BooleanField(
        default=False, help_text="No sales tax is charged (for example a church or school)."
    )
    tax_exempt_certificate = models.TextField(
        blank=True, help_text="Exemption certificate number and issuer. Required when exempt."
    )
    tax_exempt_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="tax_exemptions_set",
    )
    tax_exempt_at = models.DateTimeField(null=True, blank=True)

    event_start_time = models.TimeField(null=True, blank=True)
    setup_by_time = models.TimeField(
        null=True, blank=True, help_text="Time the customer needs everything set up by."
    )
    event_type = models.CharField(max_length=20, choices=EventType.choices, blank=True)
    surface = models.CharField(
        max_length=20, choices=Surface.choices, blank=True, help_text="Setup surface."
    )
    crew_notes = models.TextField(blank=True, help_text="Customer's notes for the delivery crew.")
    delivery_time = models.TimeField(
        null=True, blank=True, help_text="When the crew should arrive to deliver and set up."
    )
    pickup_date = models.DateField(
        null=True,
        blank=True,
        help_text="Leave empty to pick up on the event date. Set it when pickup is another day.",
    )
    pickup_time = models.TimeField(
        null=True, blank=True, help_text="When the crew should arrive to pick up."
    )

    tax_exempt_requested = models.BooleanField(
        default=False,
        help_text=(
            "The customer said they are tax exempt. Tax stays on until staff verify the "
            "certificate and use the Set tax exemption action."
        ),
    )
    tax_exempt_org_name = models.CharField(max_length=200, blank=True)
    tax_exempt_cert_number = models.CharField(max_length=100, blank=True)

    terms_version = models.CharField(max_length=40, blank=True)
    terms_accepted_at = models.DateTimeField(null=True, blank=True)
    payment_choice = models.CharField(
        max_length=20,
        choices=PaymentChoice.choices,
        blank=True,
        help_text="How the customer said they would pay when booking online.",
    )
    payment_plan = models.CharField(max_length=10, choices=PaymentPlan.choices, blank=True)

    sms_consent = models.BooleanField(
        default=False, help_text="The customer ticked the box to get booking texts."
    )
    sms_consent_version = models.CharField(
        max_length=40, blank=True, help_text="Version of the consent wording they saw."
    )
    sms_consent_at = models.DateTimeField(null=True, blank=True)

    deposit_type = models.CharField(
        max_length=10,
        blank=True,
        help_text="Deposit rule copied from Site settings when booked. Blank: the current rule.",
    )
    deposit_value = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="The deposit percent, or the fixed amount in dollars.",
    )
    deposit_minimum = models.DecimalField(
        max_digits=10, decimal_places=2, default=0, validators=[MinValueValidator(0)]
    )
    balance_due_date = models.DateField(
        null=True,
        blank=True,
        help_text="When the balance is due. Copied from Site settings when booked.",
    )

    objects = BookingQuerySet.as_manager()

    class Meta:
        ordering = ["-event_date", "-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(status="held") | models.Q(hold_expires_at__isnull=False),
                name="held_booking_has_expiry",
            ),
            models.CheckConstraint(
                condition=Q(tax_exempt=False) | ~Q(tax_exempt_certificate=""),
                name="tax_exempt_booking_has_certificate",
            ),
        ]
        permissions = [
            ("can_set_tax_exemption", "Can set tax exemption"),
            ("view_dashboard", "Can view the owner dashboard and calendar"),
            ("view_crew_schedule", "Can view the crew schedule and mark delivered or returned"),
            ("resolve_attention", "Can resolve a booking that needs attention"),
        ]

    def __str__(self):
        return f"Booking #{self.pk} for {self.customer_name} on {self.event_date}"

    def delete(self, *args, **kwargs):
        """Refuse to delete a booking that holds stock or has payments."""
        check_deletable(self)
        return super().delete(*args, **kwargs)

    @property
    def effective_pickup_date(self):
        """The day the crew collects: pickup_date, or the event date when none is set."""
        return self.pickup_date or self.event_date

    @property
    def total(self):
        """Rental total: items and packages less discount, plus delivery, setup and tax.

        Excludes the caution fee, which the ledger tracks separately.
        """
        money = DecimalField(max_digits=10, decimal_places=2)
        item_line = ExpressionWrapper(
            (F("quantity") - F("package_quantity")) * F("unit_price"), output_field=money
        )
        package_line = ExpressionWrapper(F("quantity") * F("unit_price"), output_field=money)
        items = self.items.aggregate(value=Sum(item_line))["value"] or Decimal("0.00")
        packages = self.packages.aggregate(value=Sum(package_line))["value"] or Decimal("0.00")
        total = items + packages - self.discount + self.delivery_fee + self.setup_fee + self.tax
        return max(total, Decimal("0.00")).quantize(Decimal("0.01"))

    @property
    def deposit_amount(self):
        """The part of the total that secures the booking, by the booking's deposit rule."""
        from apps.bookings.services import payment_terms

        return payment_terms.deposit_for(self.total, payment_terms.rule_for(self))

    @property
    def balance_due_by(self):
        """The date the balance is due: the booking's own, or from the current settings."""
        from apps.bookings.services import payment_terms

        return payment_terms.balance_due_date(self)

    @property
    def amount_paid(self):
        """Rental money received and not refunded. Caution money is never included."""
        return self.payments.rental_paid()

    @property
    def balance_due(self):
        """What is still owed on the rental total, never below zero."""
        return max(self.total - self.amount_paid, Decimal("0.00"))

    @property
    def caution_held(self):
        """Caution money collected and not yet refunded or kept for damage."""
        return self.payments.caution_held()

    @property
    def overpaid(self):
        """Rental money received beyond the total: refundable to the customer."""
        return max(self.amount_paid - self.total, Decimal("0.00"))

    @property
    def caution_due(self):
        """Caution owed for the current lines and not yet collected."""
        return max(self.caution_fee - self.payments.caution_collected(), Decimal("0.00"))

    @property
    def caution_excess(self):
        """Caution held beyond what the current lines need: to refund to the customer."""
        return max(self.caution_held - self.caution_fee, Decimal("0.00"))


class BookingLogEntry(TimeStampedModel):
    """One thing staff did to a booking that is worth remembering: what, why, who and when."""

    RESOLVED_ATTENTION = "resolved_attention"
    BALANCE_OVERDUE = "balance_overdue"
    CUSTOMER_REQUEST = "customer_request"
    SOURCING = "sourcing"
    LABELS = {
        RESOLVED_ATTENTION: "Resolved attention",
        BALANCE_OVERDUE: "Balance overdue",
        CUSTOMER_REQUEST: "Customer request",
        SOURCING: "Sourcing",
    }

    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="log")
    action = models.CharField(max_length=40)
    note = models.TextField()
    by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name_plural = "booking log entries"

    def __str__(self):
        return f"{self.get_action_label()} on booking #{self.booking_id}"

    def get_action_label(self):
        return self.LABELS.get(self.action, self.action)


class BookingItem(TimeStampedModel):
    """A quantity of one variant reserved on a booking, at the price agreed when added.

    quantity is every unit reserved. package_quantity of those units belong to
    the booking's packages and are paid for in the package price, so only the
    rest are charged at unit_price.
    """

    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="items")
    variant = models.ForeignKey(
        "catalogue.ItemVariant", on_delete=models.PROTECT, related_name="booking_items"
    )
    quantity = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    unit_price = models.DecimalField(
        max_digits=10, decimal_places=2, validators=[MinValueValidator(0)]
    )
    package_quantity = models.PositiveIntegerField(
        default=0, help_text="Units reserved for packages; not charged per unit."
    )

    class Meta:
        ordering = ["pk"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(quantity__gte=1), name="booking_item_quantity_at_least_1"
            ),
            models.CheckConstraint(
                condition=models.Q(package_quantity__lte=F("quantity")),
                name="booking_item_package_quantity_within_quantity",
            ),
            models.UniqueConstraint(
                fields=["booking", "variant"], name="unique_variant_per_booking"
            ),
        ]

    def __str__(self):
        return f"{self.quantity} x {self.variant}"


class BookingPackage(TimeStampedModel):
    """A package on a booking, at the price agreed when it was added.

    The stock it reserves lives on the booking's items (package_quantity).
    """

    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="packages")
    package = models.ForeignKey(
        "catalogue.Package", on_delete=models.PROTECT, related_name="booking_packages"
    )
    name = models.CharField(max_length=150)
    quantity = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    unit_price = models.DecimalField(
        max_digits=10, decimal_places=2, validators=[MinValueValidator(0)]
    )

    class Meta:
        ordering = ["pk"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(quantity__gte=1), name="booking_package_quantity_at_least_1"
            ),
            models.UniqueConstraint(
                fields=["booking", "package"], name="unique_package_per_booking"
            ),
        ]

    def __str__(self):
        return f"{self.quantity} x {self.name}"


class BookingRequest(TimeStampedModel):
    """A customer's request, from My bookings, to change or cancel a booking.

    Nothing about the booking changes on its own: the owner reads the request,
    makes any change herself, then approves or declines it with a reply that
    is sent to the customer.
    """

    class Kind(models.TextChoices):
        CHANGE = "change", "Change"
        CANCEL = "cancel", "Cancellation"

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        APPROVED = "approved", "Approved"
        DECLINED = "declined", "Declined"

    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="requests")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    message = models.TextField()
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.OPEN, db_index=True
    )
    reply = models.TextField(blank=True, help_text="Sent to the customer with the decision.")
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["created_at", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["booking", "kind"],
                condition=Q(status="open"),
                name="one_open_request_per_kind",
            ),
        ]

    def __str__(self):
        return f"{self.get_kind_display()} request on booking #{self.booking_id}"


class SourcingNeed(TimeStampedModel):
    """Units a booking needs beyond the owner's own stock, rented in from another vendor.

    Created and kept in step by apps.bookings.services.sourcing whenever stock is
    reserved, changed or released. quantity is how many units are short now. A need
    the owner has arranged, received or returned is never removed: if the shortfall
    later goes away it is flagged no_longer_needed so she can tell the vendor.
    """

    class Status(models.TextChoices):
        NEEDED = "needed", "Needed"
        ARRANGED = "arranged", "Arranged"
        RECEIVED = "received", "Received"
        RETURNED = "returned", "Returned to vendor"
        CANCELLED = "cancelled", "Cancelled"

    OPEN_STATUSES = (Status.NEEDED, Status.ARRANGED, Status.RECEIVED)

    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="sourcing_needs")
    variant = models.ForeignKey(
        "catalogue.ItemVariant", on_delete=models.PROTECT, related_name="sourcing_needs"
    )
    quantity = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    event_date = models.DateField(db_index=True)
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.NEEDED, db_index=True
    )
    vendor_name = models.CharField(max_length=150, blank=True)
    vendor_phone = models.CharField(max_length=30, blank=True)
    cost = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(0)],
        help_text="What the vendor charges for these units, in USD.",
    )
    notes = models.TextField(blank=True)
    no_longer_needed = models.BooleanField(
        default=False, help_text="The shortfall went away after this was arranged."
    )
    quantity_changed = models.BooleanField(
        default=False, help_text="The shortfall changed after this was arranged."
    )
    alerted_quantity = models.PositiveIntegerField(
        default=0, help_text="The quantity the owner was last alerted about."
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    class Meta:
        ordering = ["event_date", "pk"]
        permissions = [("view_sourcing_cost", "Can see what vendors charge for sourced items")]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(quantity__gte=1), name="sourcing_need_quantity_at_least_1"
            ),
            models.UniqueConstraint(
                fields=["booking", "variant"],
                condition=Q(status__in=["needed", "arranged", "received"]),
                name="one_open_sourcing_need_per_line",
            ),
        ]

    def __str__(self):
        return f"{self.quantity} x {self.variant} for booking #{self.booking_id}"

    @property
    def is_open(self):
        return self.status in self.OPEN_STATUSES
