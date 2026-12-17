"""Payment plan settings: deposit rule, balance due date, unpaid balances, instalments."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from apps.bookings.models import Booking, BookingLogEntry
from apps.bookings.services import booking_flow, links, payment_terms
from apps.bookings.services import quote as quote_service
from apps.bookings.tests.factories import BookingFactory, BookingItemFactory
from apps.core import site_settings
from apps.core.models import DepositType, UnpaidBalanceAction
from apps.invoices.services import issuing
from apps.invoices.services import pdf as pdf_service
from apps.payments.models import Payment
from apps.payments.services import ledger
from apps.payments.services import stripe as stripe_service
from apps.payments.tests.helpers import (
    URLS,
    event,
    held_booking,
    pay,
    post_event,
    session_object,
    stripe_sessions,
)

pytestmark = pytest.mark.django_db
D = Decimal
S = Booking.Status
TODAY = timezone.localdate()


def settings_row(**values):
    row = site_settings.get()
    for name, value in values.items():
        setattr(row, name, value)
    row.full_clean()
    row.save()
    return row


def instalments_on(minimum="25.00"):
    settings_row(flexible_instalments=True, instalment_minimum=D(minimum))


def deposit_paid(client, total="400.00", caution_fee="0.00", **kwargs):
    """A booking with its 50% deposit paid by card through the webhook."""
    booking = held_booking(total=total, caution_fee=caution_fee, **kwargs)
    payment_terms.apply_terms(booking)
    booking.save()
    pay(client, booking, Payment.Kind.DEPOSIT)
    assert booking.status == S.DEPOSIT_PAID
    return booking


def instalment(client, booking, amount):
    """Pay amount toward the balance through Checkout and the webhook. Returns the payment."""
    session = stripe_service.create_checkout_session(
        booking, Payment.Kind.BALANCE, requested=amount, **URLS
    )
    payment = booking.payments.get(stripe_checkout_session_id=session["id"])
    stripe_sessions().complete(session["id"])
    assert (
        post_event(client, event("checkout.session.completed", session_object(payment))).status_code
        == 200
    )
    payment.refresh_from_db()
    booking.refresh_from_db()
    return payment


@pytest.fixture
def jobs_at_commit(monkeypatch):
    """Hand queued jobs over at once, as if each transaction had committed."""
    from types import SimpleNamespace

    from apps.core import queue

    monkeypatch.setattr(
        queue, "transaction", SimpleNamespace(on_commit=lambda job, robust=False: job())
    )


# The deposit rule.


def test_the_default_deposit_is_half_with_no_minimum():
    rule = payment_terms.current_rule()
    assert (rule.kind, rule.value, rule.minimum) == (DepositType.PERCENT, D("50"), D("0"))
    assert payment_terms.deposit_for(D("333.33"), rule) == D("166.67")


def test_a_percent_deposit_respects_its_minimum_but_never_exceeds_the_total():
    settings_row(deposit_percent=D("20"), deposit_minimum=D("100.00"))
    rule = payment_terms.current_rule()
    assert payment_terms.deposit_for(D("1000.00"), rule) == D("200.00")
    assert payment_terms.deposit_for(D("300.00"), rule) == D("100.00")
    assert payment_terms.deposit_for(D("80.00"), rule) == D("80.00")


def test_a_fixed_deposit():
    settings_row(deposit_type=DepositType.FIXED, deposit_fixed_amount=D("150.00"))
    rule = payment_terms.current_rule()
    assert payment_terms.deposit_for(D("900.00"), rule) == D("150.00")
    assert payment_terms.deposit_for(D("120.00"), rule) == D("120.00")
    assert payment_terms.deposit_label() == "$150"


def test_a_fixed_deposit_needs_an_amount():
    from django.core.exceptions import ValidationError

    with pytest.raises(ValidationError):
        settings_row(deposit_type=DepositType.FIXED, deposit_fixed_amount=D("0"))


def test_the_percent_must_be_between_1_and_100():
    from django.core.exceptions import ValidationError

    for bad in (D("0"), D("101")):
        with pytest.raises(ValidationError):
            settings_row(deposit_percent=bad)


def test_the_deposit_checkout_charges_the_rule(client):
    settings_row(deposit_type=DepositType.FIXED, deposit_fixed_amount=D("75.00"))
    booking = held_booking(total="400.00")
    payment_terms.apply_terms(booking)
    booking.save()
    payment = pay(client, booking, Payment.Kind.DEPOSIT)
    assert payment.amount == D("75.00")
    assert booking.status == S.DEPOSIT_PAID


def test_a_booking_keeps_its_terms_when_the_owner_changes_them():
    booking = held_booking(total="400.00", event_date=TODAY + timedelta(days=40))
    payment_terms.apply_terms(booking)
    booking.save()
    settings_row(
        deposit_type=DepositType.FIXED,
        deposit_fixed_amount=D("300.00"),
        balance_due_days=21,
    )
    booking.refresh_from_db()
    assert booking.deposit_amount == D("200.00")
    assert booking.balance_due_by == TODAY + timedelta(days=33)
    fresh = held_booking(total="400.00", event_date=TODAY + timedelta(days=40))
    assert fresh.deposit_amount == D("300.00")
    assert fresh.balance_due_by == TODAY + timedelta(days=19)


def test_online_bookings_copy_the_terms(items_for_quote):
    settings_row(deposit_percent=D("30"), balance_due_days=10)
    event_date = TODAY + timedelta(days=45)
    booking = quote_service.create_booking_from_quote(
        items_for_quote,
        event_date,
        "75201",
        customer_name="Ada",
        email="ada@example.com",
        phone="4695550101",
        delivery_address="1 Main St",
    )
    assert (booking.deposit_type, booking.deposit_value) == ("percent", D("30.00"))
    assert booking.balance_due_date == event_date - timedelta(days=10)


@pytest.fixture
def items_for_quote():
    from apps.bookings.tests.factories import DeliveryZoneFactory, ItemVariantFactory

    DeliveryZoneFactory(zip_codes=["75201"])
    variant = ItemVariantFactory(stock_quantity=5)
    return [quote_service.LineRequest(quantity=2, variant_id=variant.pk)]


def test_admin_bookings_copy_the_terms_and_follow_a_moved_date(admin_client):
    from apps.bookings.tests.test_admin import booking_form

    settings_row(balance_due_days=14)
    event_date = TODAY + timedelta(days=60)
    data = booking_form(Booking.Status.ENQUIRY, [], event_date=event_date)
    response = admin_client.post(reverse("admin:bookings_booking_add"), data)
    assert response.status_code == 302, response.content.decode()[:2000]
    booking = Booking.objects.latest("pk")
    assert booking.balance_due_date == event_date - timedelta(days=14)
    assert booking.deposit_type == "percent"


def test_the_quote_and_faq_show_the_deposit_rule(client):
    settings_row(deposit_percent=D("25"), deposit_minimum=D("50"))
    assert "25%, at least $50" in client.get(reverse("core:faq")).content.decode()


# Bookings made inside the balance window pay in full.


def test_inside_the_window_a_new_booking_must_pay_in_full():
    settings_row(balance_due_days=7)
    assert payment_terms.must_pay_in_full(TODAY + timedelta(days=7))
    assert payment_terms.must_pay_in_full(TODAY + timedelta(days=2))
    assert not payment_terms.must_pay_in_full(TODAY + timedelta(days=8))
    with pytest.raises(booking_flow.NotAllowed, match="pay in full"):
        booking_flow.check_allowed("deposit", "stripe", TODAY + timedelta(days=5))
    booking_flow.check_allowed("full", "stripe", TODAY + timedelta(days=5))


def test_the_review_form_offers_only_full_payment_inside_the_window():
    from apps.bookings.flow_forms import ReviewForm

    form = ReviewForm(full_only=True)
    assert [value for value, _ in form.fields["plan"].choices] == ["full"]
    assert {value for value, _ in ReviewForm().fields["plan"].choices} == {"deposit", "full"}


def test_a_deposit_checkout_is_refused_for_a_booking_made_inside_the_window():
    settings_row(balance_due_days=10)
    booking = held_booking(total="400.00", event_date=TODAY + timedelta(days=6))
    payment_terms.apply_terms(booking)
    booking.save()
    with pytest.raises(ledger.PaymentError, match="pay in full"):
        stripe_service.create_checkout_session(booking, Payment.Kind.DEPOSIT, **URLS)
    stripe_service.create_checkout_session(booking, Payment.Kind.FULL, **URLS)


def test_a_booking_made_before_the_window_may_still_pay_its_deposit():
    booking = held_booking(total="400.00", event_date=TODAY + timedelta(days=3))
    booking.balance_due_date = TODAY - timedelta(days=4)
    booking.save()
    Booking.objects.filter(pk=booking.pk).update(created_at=timezone.now() - timedelta(days=10))
    booking.refresh_from_db()
    amount, _ = stripe_service.amount_due(booking, Payment.Kind.DEPOSIT)
    assert amount == D("200.00")


# Unpaid at the due date.


def overdue_booking(**kwargs):
    booking = BookingFactory(
        status=S.DEPOSIT_PAID,
        event_date=TODAY + timedelta(days=3),
        balance_due_date=TODAY - timedelta(days=1),
        **kwargs,
    )
    BookingItemFactory(booking=booking, quantity=1, unit_price=D("400.00"))
    Payment.objects.create(
        booking=booking,
        amount=D("200.00"),
        kind=Payment.Kind.DEPOSIT,
        method=Payment.Method.ZELLE,
        status=Payment.Status.SUCCEEDED,
    )
    return booking


def test_remind_only_is_the_default_and_flags_nothing():
    assert site_settings.get().unpaid_balance_action == UnpaidBalanceAction.REMIND
    booking = overdue_booking()
    assert payment_terms.flag_overdue_balances() == 0
    booking.refresh_from_db()
    assert not booking.needs_attention


def test_flag_for_review_flags_once_and_never_cancels(owner_user):
    from apps.bookings.services import lifecycle

    settings_row(unpaid_balance_action=UnpaidBalanceAction.FLAG)
    booking = overdue_booking()
    not_due_yet = overdue_booking()
    Booking.objects.filter(pk=not_due_yet.pk).update(balance_due_date=TODAY)
    assert payment_terms.flag_overdue_balances() == 1
    booking.refresh_from_db()
    assert booking.needs_attention and booking.status == S.DEPOSIT_PAID
    assert booking.log.filter(action=BookingLogEntry.BALANCE_OVERDUE).count() == 1
    lifecycle.resolve_attention(booking, "Called, paying Friday.", owner_user)
    assert payment_terms.flag_overdue_balances() == 0
    booking.refresh_from_db()
    assert not booking.needs_attention


def test_a_paid_off_booking_is_not_flagged():
    settings_row(unpaid_balance_action=UnpaidBalanceAction.FLAG)
    booking = overdue_booking()
    Payment.objects.create(
        booking=booking,
        amount=D("200.00"),
        kind=Payment.Kind.BALANCE,
        method=Payment.Method.ZELLE,
        status=Payment.Status.SUCCEEDED,
    )
    Booking.objects.filter(pk=booking.pk).update(status=S.PAID)
    assert payment_terms.flag_overdue_balances() == 0


def test_the_reminder_run_flags_and_the_dashboard_says_why(owner_user):
    from apps.dashboard.services import overview
    from apps.notifications.services import reminders

    settings_row(unpaid_balance_action=UnpaidBalanceAction.FLAG)
    booking = overdue_booking()
    reminders.run()
    (row,) = [row for row in overview.attention_rows() if row.booking.pk == booking.pk]
    assert row.reason == "Balance unpaid after its due date. Follow up."


@pytest.fixture
def owner_user():
    from django.contrib.auth import get_user_model

    return get_user_model().objects.create_superuser("owner", "o@example.com", "pw")


# Flexible instalments.


def test_instalments_are_off_by_default(client):
    booking = deposit_paid(client)
    with pytest.raises(ledger.PaymentError, match="not available"):
        stripe_service.create_checkout_session(
            booking, Payment.Kind.BALANCE, requested="50", **URLS
        )


def test_an_instalment_below_the_minimum_or_above_the_balance_is_refused(client):
    instalments_on()
    booking = deposit_paid(client)
    for amount, message in (
        ("24.99", "smallest payment is \\$25.00"),
        ("200.01", "more than the balance of \\$200.00"),
        ("0", "smallest"),
        ("-50", "smallest"),
        ("abc", "Enter an amount"),
        ("NaN", "Enter an amount"),
        ("Infinity", "Enter an amount"),
        ("1e999999", "Enter an amount"),
    ):
        with pytest.raises(ledger.PaymentError, match=message):
            stripe_service.create_checkout_session(
                booking, Payment.Kind.BALANCE, requested=amount, **URLS
            )
    assert booking.payments.filter(kind=Payment.Kind.BALANCE).count() == 0


def test_instalments_until_paid_each_with_a_receipt(client, queued_tasks, jobs_at_commit):
    instalments_on()
    booking = deposit_paid(client, total="400.00")
    first = instalment(client, booking, "50")
    assert first.amount == D("50.00") and first.kind == Payment.Kind.BALANCE
    assert booking.status == S.DEPOSIT_PAID and booking.balance_due == D("150.00")
    instalment(client, booking, "100.25")
    assert booking.balance_due == D("49.75")
    last = instalment(client, booking, "49.75")
    assert booking.status == S.PAID and booking.balance_due == D("0.00")
    receipts = [args[0] for name, args in queued_tasks if name.endswith("payment_documents")]
    paid_ids = set(booking.payments.filter(kind=Payment.Kind.BALANCE).values_list("pk", flat=True))
    assert len(paid_ids) == 3 and paid_ids <= set(receipts)
    assert last.amount == D("49.75")


def test_a_small_remaining_balance_can_be_paid_below_the_minimum(client):
    instalments_on()
    booking = deposit_paid(client, total="400.00")
    instalment(client, booking, "190")
    assert booking.balance_due == D("10.00")
    assert instalment(client, booking, "10").amount == D("10.00")
    assert booking.status == S.PAID


def test_caution_is_collected_with_the_payment_that_clears_the_balance(client):
    instalments_on()
    booking = deposit_paid(client, total="400.00", caution_fee="75.00")
    part = instalment(client, booking, "100")
    assert part.caution_amount == D("0.00")
    final = instalment(client, booking, "100")
    assert final.caution_amount == D("75.00")
    assert booking.caution_held == D("75.00")


def test_an_instalment_can_never_exceed_what_is_left(client):
    instalments_on()
    booking = deposit_paid(client, total="400.00")
    session = stripe_service.create_checkout_session(
        booking, Payment.Kind.BALANCE, requested="150", **URLS
    )
    stripe_sessions().complete(session["id"])
    with pytest.raises(ledger.PaymentError):
        stripe_service.create_checkout_session(
            booking, Payment.Kind.BALANCE, requested="150", **URLS
        )
    payment = booking.payments.get(stripe_checkout_session_id=session["id"])
    post_event(client, event("checkout.session.completed", session_object(payment)))
    booking.refresh_from_db()
    with pytest.raises(ledger.PaymentError, match="more than the balance of \\$50.00"):
        stripe_service.create_checkout_session(
            booking, Payment.Kind.BALANCE, requested="150", **URLS
        )


def test_a_new_instalment_replaces_an_unfinished_one(client):
    instalments_on()
    booking = deposit_paid(client, total="400.00")
    first = stripe_service.create_checkout_session(
        booking, Payment.Kind.BALANCE, requested="60", **URLS
    )
    second = stripe_service.create_checkout_session(
        booking, Payment.Kind.BALANCE, requested="80", **URLS
    )
    assert first["id"] != second["id"]
    assert stripe_sessions().sessions[first["id"]]["status"] == "expired"
    assert booking.payments.get(stripe_checkout_session_id=first["id"]).status == "failed"


def test_simultaneous_instalments_never_take_more_than_the_balance(client, transactional_db):
    from apps.payments.tests.helpers import run_together

    instalments_on()
    booking = deposit_paid(client, total="400.00")

    def start(amount):
        return lambda: stripe_service.create_checkout_session(
            Booking.objects.get(pk=booking.pk), Payment.Kind.BALANCE, requested=amount, **URLS
        )

    run_together(start("150"), start("200"))
    open_payments = booking.payments.filter(kind=Payment.Kind.BALANCE, status="pending")
    assert open_payments.count() == 1
    assert open_payments.get().amount <= D("200.00")


def test_a_duplicate_instalment_webhook_counts_once(client):
    instalments_on()
    booking = deposit_paid(client, total="400.00")
    session = stripe_service.create_checkout_session(
        booking, Payment.Kind.BALANCE, requested="40", **URLS
    )
    stripe_sessions().complete(session["id"])
    payment = booking.payments.get(stripe_checkout_session_id=session["id"])
    payload = event("checkout.session.completed", session_object(payment))
    post_event(client, payload)
    post_event(client, payload)
    booking.refresh_from_db()
    assert booking.amount_paid == D("240.00")


def test_a_failed_instalment_leaves_the_balance(client):
    instalments_on()
    booking = deposit_paid(client, total="400.00")
    session = stripe_service.create_checkout_session(
        booking, Payment.Kind.BALANCE, requested="40", **URLS
    )
    payment = booking.payments.get(stripe_checkout_session_id=session["id"])
    post_event(client, event("checkout.session.expired", session_object(payment, "unpaid")))
    booking.refresh_from_db()
    payment.refresh_from_db()
    assert payment.status == Payment.Status.FAILED
    assert booking.balance_due == D("200.00") and booking.status == S.DEPOSIT_PAID


def test_an_instalment_charged_a_different_amount_is_not_credited(client):
    instalments_on()
    booking = deposit_paid(client, total="400.00")
    session = stripe_service.create_checkout_session(
        booking, Payment.Kind.BALANCE, requested="40", **URLS
    )
    payment = booking.payments.get(stripe_checkout_session_id=session["id"])
    post_event(
        client,
        event("checkout.session.completed", session_object(payment, amount_total=999900)),
    )
    booking.refresh_from_db()
    assert booking.amount_paid == D("200.00") and booking.needs_attention


def test_an_instalment_can_be_refunded_like_any_payment(client, refunds):
    instalments_on()
    booking = deposit_paid(client, total="400.00")
    part = instalment(client, booking, "60")
    stripe_service.refund_rental(part, D("60.00"))
    booking.refresh_from_db()
    assert booking.amount_paid == D("200.00")
    with pytest.raises(ledger.PaymentError):
        stripe_service.refund_rental(part, D("0.01"))


def test_the_invoice_shows_the_payment_history(client):
    instalments_on()
    booking = deposit_paid(client, total="400.00")
    instalment(client, booking, "50")
    instalment(client, booking, "70")
    payment = booking.payments.filter(kind=Payment.Kind.BALANCE).order_by("pk").last()
    receipt, _ = issuing.issue_receipt(payment.pk)
    history = receipt.snapshot["payment_history"]
    assert [row["amount"] for row in history] == ["200.00", "50.00", "70.00"]
    assert receipt.snapshot["balance_due_date"] == booking.balance_due_by.isoformat()
    html = render_to_string("invoices/document.html", pdf_service.document_context(receipt))
    assert "Payment history" in html
    assert "$50.00" in html and "$70.00" in html


# The balance page.


def balance_url(booking):
    return reverse("payments:balance", args=[links.make_token(booking, links.BALANCE)])


def test_without_instalments_the_balance_page_pays_the_whole_balance(client):
    booking = deposit_paid(client, total="400.00")
    page = client.get(balance_url(booking)).content.decode()
    assert 'name="amount"' not in page
    assert "Pay $200.00 by card" in page


def test_with_instalments_the_customer_chooses_the_amount(client):
    instalments_on()
    booking = deposit_paid(client, total="400.00")
    page = client.get(balance_url(booking)).content.decode()
    assert 'name="amount"' in page and "from $25.00 up to $200.00" in page
    response = client.post(balance_url(booking), {"amount": "$75.50"})
    assert response.status_code == 303
    payment = booking.payments.get(kind=Payment.Kind.BALANCE)
    assert payment.amount == D("75.50") and payment.status == Payment.Status.PENDING


def test_a_bad_amount_on_the_balance_page_shows_the_reason(client):
    instalments_on()
    booking = deposit_paid(client, total="400.00")
    for amount, message in (("10", "smallest payment is $25.00"), ("500", "more than the balance")):
        response = client.post(balance_url(booking), {"amount": amount})
        assert response.status_code == 422
        assert message in response.content.decode()
    assert not booking.payments.filter(kind=Payment.Kind.BALANCE).exists()


# Reminders follow the due date.


def test_the_first_balance_reminder_goes_out_on_the_due_date(settings, twilio_off):
    from apps.notifications.models import Notification
    from apps.notifications.services import reminders

    booking = overdue_booking()
    Booking.objects.filter(pk=booking.pk).update(
        event_date=TODAY + timedelta(days=20), balance_due_date=TODAY + timedelta(days=1)
    )
    noon = timezone.make_aware(timezone.datetime.combine(TODAY, timezone.datetime.min.time()))
    noon += timedelta(hours=12)
    reminders.run(noon)
    assert not Notification.objects.filter(booking=booking, kind="balance_due").exists()
    Booking.objects.filter(pk=booking.pk).update(balance_due_date=TODAY)
    reminders.run(noon)
    assert Notification.objects.filter(booking=booking, kind="balance_due").exists()


@pytest.fixture
def twilio_off(settings):
    settings.TWILIO_ACCOUNT_SID = ""
    settings.OWNER_PHONE = ""
