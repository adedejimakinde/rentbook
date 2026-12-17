"""Payment plan terms: how big the deposit is, when the balance is due, and instalments.

The owner sets these in Site settings. Each booking keeps a copy of the deposit
rule and its balance due date from when it was made (apply_terms), so a later
change of settings never changes what an existing booking owes or when.
A booking without a copy (made before these settings existed and not yet
migrated, or created another way) follows the current settings.
"""

from dataclasses import dataclass
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.utils import timezone

from apps.core import site_settings
from apps.core.models import DepositType, UnpaidBalanceAction

ZERO = Decimal("0.00")
CENT = Decimal("0.01")
HUNDRED = Decimal(100)


@dataclass(frozen=True)
class DepositRule:
    kind: str
    value: Decimal
    minimum: Decimal


def current_rule():
    """The deposit rule new bookings get now, from Site settings."""
    row = site_settings.get()
    if row.deposit_type == DepositType.FIXED:
        value = row.deposit_fixed_amount
    else:
        value = row.deposit_percent
    return DepositRule(row.deposit_type, Decimal(value), Decimal(row.deposit_minimum))


def rule_for(booking):
    """The booking's own deposit rule, or the current one when it has none."""
    if booking.deposit_type and booking.deposit_value is not None:
        return DepositRule(booking.deposit_type, booking.deposit_value, booking.deposit_minimum)
    return current_rule()


def deposit_for(total, rule):
    """The deposit on a rental total: the rule's share, at least its minimum, at most the total."""
    total = Decimal(total)
    if rule.kind == DepositType.FIXED:
        share = rule.value
    else:
        share = total * rule.value / HUNDRED
    share = max(share, rule.minimum).quantize(CENT, rounding=ROUND_HALF_UP)
    return max(min(share, total), ZERO)


def due_days():
    """Days before the event the balance is due, for new bookings."""
    return site_settings.get().balance_due_days


def due_date_for(event_date, days=None):
    """The balance due date of an event on event_date."""
    return event_date - timedelta(days=due_days() if days is None else days)


def balance_due_date(booking):
    """The booking's balance due date: its own, or from the current settings."""
    return booking.balance_due_date or due_date_for(booking.event_date)


def must_pay_in_full(event_date, today=None):
    """True when a booking made today for event_date is inside the balance window."""
    today = today or timezone.localdate()
    return today >= due_date_for(event_date)


def apply_terms(booking, today=None):
    """Copy the current deposit rule and balance due date onto booking. Does not save.

    Returns the names of the fields set, for save(update_fields=...).
    """
    rule = current_rule()
    booking.deposit_type = rule.kind
    booking.deposit_value = rule.value
    booking.deposit_minimum = rule.minimum
    booking.balance_due_date = due_date_for(booking.event_date)
    return ["deposit_type", "deposit_value", "deposit_minimum", "balance_due_date"]


def instalments_enabled():
    return site_settings.get().flexible_instalments


def instalment_minimum():
    return Decimal(site_settings.get().instalment_minimum)


def smallest_instalment(balance):
    """The least a customer may pay toward balance now: the minimum, or all of a smaller balance."""
    return min(instalment_minimum(), balance)


def flags_unpaid_balances():
    return site_settings.get().unpaid_balance_action == UnpaidBalanceAction.FLAG


def _plain(amount):
    """A Decimal as it reads in a sentence: 50 or 12.5, never 50.00."""
    text = f"{amount:,.2f}"
    return text[:-3] if text.endswith(".00") else text


def deposit_label(rule=None):
    """How the deposit reads to customers: "50%" or "$100"."""
    rule = rule or current_rule()
    if rule.kind == DepositType.FIXED:
        return f"${_plain(rule.value)}"
    if rule.minimum > ZERO:
        return f"{_plain(rule.value)}%, at least ${_plain(rule.minimum)}"
    return f"{_plain(rule.value)}%"


def balance_due_text():
    """When the balance is due, as a sentence for the quote."""
    days = due_days()
    if days == 0:
        return "The balance is due by your event day."
    return f"The balance is due {days} day{'s' if days != 1 else ''} before your event."


def made_inside_due_window(booking):
    """True when the booking was made on or after its balance due date: it pays in full."""
    made = timezone.localdate(booking.created_at) if booking.created_at else timezone.localdate()
    return made >= balance_due_date(booking)


def flag_overdue_balances(today=None):
    """Flag for review bookings whose balance is still unpaid after its due date.

    Only when the owner chose "flag for review". Each booking is flagged once
    (a log entry records it), so a booking the owner resolved is not flagged
    again. Nothing is ever cancelled. Returns how many were flagged.
    """
    from django.db import transaction

    from apps.bookings.models import Booking, BookingLogEntry
    from apps.payments.services import ledger

    if not flags_unpaid_balances():
        return 0
    today = today or timezone.localdate()
    candidates = (
        Booking.objects.filter(
            status=Booking.Status.DEPOSIT_PAID, event_date__gte=today, balance_due_date__lt=today
        )
        .exclude(log__action=BookingLogEntry.BALANCE_OVERDUE)
        .values_list("pk", flat=True)
    )
    flagged = 0
    for booking_id in list(candidates):
        with transaction.atomic():
            booking = ledger.lock_booking(booking_id)
            if (
                booking.balance_due <= ZERO
                or booking.log.filter(action=BookingLogEntry.BALANCE_OVERDUE).exists()
            ):
                continue
            booking.needs_attention = True
            booking.save(update_fields=["needs_attention", "updated_at"])
            BookingLogEntry.objects.create(
                booking=booking,
                action=BookingLogEntry.BALANCE_OVERDUE,
                note=f"Balance of ${booking.balance_due:,.2f} unpaid after its due date "
                f"({balance_due_date(booking):%b %d, %Y}). Flagged for review.",
            )
            flagged += 1
    return flagged


def is_overdue(booking, today=None):
    """True when a part-paid booking's balance due date has passed."""
    from apps.bookings.models import Booking

    today = today or timezone.localdate()
    return booking.status == Booking.Status.DEPOSIT_PAID and balance_due_date(booking) < today


def follow_event_date(booking, old_event_date):
    """Move a booking's balance due date with its event date, keeping the same notice."""
    if not booking.balance_due_date or not old_event_date:
        return
    booking.balance_due_date += booking.event_date - old_event_date
    booking.save(update_fields=["balance_due_date", "updated_at"])
