"""Give existing bookings the deposit rule and balance due date they were booked under."""

from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import migrations
from django.db.models import F


def copy_terms(apps, schema_editor):
    Booking = apps.get_model("bookings", "Booking")
    Booking.objects.filter(deposit_type="").update(
        deposit_type="percent",
        deposit_value=Decimal(settings.DEPOSIT_PERCENT),
        deposit_minimum=Decimal("0.00"),
        balance_due_date=F("event_date") - timedelta(days=settings.BALANCE_DUE_DAYS_BEFORE),
    )


class Migration(migrations.Migration):
    dependencies = [
        ("bookings", "0016_booking_payment_terms"),
    ]

    operations = [
        migrations.RunPython(copy_terms, migrations.RunPython.noop),
    ]
