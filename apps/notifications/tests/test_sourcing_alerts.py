"""Owner alerts about items to source: one per booking, when needs appear or grow."""

from datetime import date, datetime, timedelta
from unittest import mock

import pytest
from django.utils import timezone

from apps.bookings.models import Booking, SourcingNeed
from apps.bookings.services import availability, sourcing
from apps.bookings.tests.factories import (
    BookingFactory,
    BookingItemFactory,
    ItemFactory,
    ItemVariantFactory,
)
from apps.bookings.tests.flow_helpers import catalogue, ready_to_review, review_data, step_url
from apps.core import site_settings
from apps.core.models import SiteSettingsChange
from apps.notifications.models import Notification
from apps.notifications.services import dispatch
from apps.notifications.tests.helpers import at, rows
from apps.payments.models import Payment
from apps.payments.services import ledger
from apps.payments.services import stripe as stripe_service

pytestmark = pytest.mark.django_db
B = Booking.Status
S = SourcingNeed.Status
OWNER_PHONE = "+14695550199"
TODAY = date(2026, 11, 18)
LATER = TODAY + timedelta(days=30)


@pytest.fixture
def daytime(clock):
    clock.set(datetime(2026, 11, 18, 12, 0))
    return clock


@pytest.fixture
def owner_texts(twilio, settings):
    """Owner alerts on, with her phone set: texts go out by SMS."""
    settings.OWNER_PHONE = OWNER_PHONE
    return twilio


@pytest.fixture
def committed(run_tasks, django_capture_on_commit_callbacks):
    def block():
        return django_capture_on_commit_callbacks(execute=True)

    return block


def variant(name, stock=0):
    return ItemVariantFactory(item=ItemFactory(name=name), stock_quantity=stock)


def booking_with(lines, status=B.PAID, event_date=LATER, **kwargs):
    """A booking with (variant, quantity) lines, synced as the admin would."""
    booking = BookingFactory(status=status, event_date=event_date, **kwargs)
    for line_variant, quantity in lines:
        BookingItemFactory(booking=booking, variant=line_variant, quantity=quantity)
    sourcing.sync_needs([line_variant.pk for line_variant, _ in lines])
    return booking


def set_quantity(booking, line_variant, quantity):
    booking.items.filter(variant=line_variant).update(quantity=quantity)
    sourcing.sync_needs([line_variant.pk])


def owner_emails(mailoutbox):
    return [mail for mail in mailoutbox if "Items to source" in mail.subject]


def alert_rows(booking=None, **filters):
    return rows(booking, kind="owner_sourcing", **filters)


def test_one_alert_per_booking_lists_every_item(
    daytime, owner_texts, committed, mailoutbox, settings
):
    popcorn, chairs = variant("Popcorn machine"), variant("Chiavari chair", stock=10)
    with committed():
        booking = booking_with([(popcorn, 2), (chairs, 14)])

    (mail,) = owner_emails(mailoutbox)
    assert mail.to == [settings.BUSINESS_EMAIL]
    assert mail.subject == f"Items to source for booking #{booking.pk}, event Fri, Dec 18"
    assert "2 × Popcorn machine" in mail.body
    assert "4 × Chiavari chair" in mail.body
    assert f"/bookings/{booking.pk}/?section=items" in mail.body
    (text,) = owner_texts.to(OWNER_PHONE)
    assert text["body"].startswith("Atglace Events: Items to source for booking")
    assert "2 × Popcorn machine" in text["body"] and "4 × Chiavari chair" in text["body"]
    assert "URGENT" not in text["body"] and "URGENT" not in mail.subject


def test_a_repeated_sync_sends_nothing_more(daytime, owner_texts, committed, mailoutbox):
    popcorn = variant("Popcorn machine")
    with committed():
        booking = booking_with([(popcorn, 2)])
    daytime.set(datetime(2026, 11, 18, 12, 5))
    with committed():
        sourcing.sync_needs([popcorn.pk])
        sourcing.alert_booking(booking)

    assert len(owner_emails(mailoutbox)) == 1
    assert len(owner_texts.to(OWNER_PHONE)) == 1


def test_a_larger_quantity_alerts_again_and_a_smaller_one_does_not(
    daytime, owner_texts, committed, mailoutbox
):
    popcorn = variant("Popcorn machine")
    with committed():
        booking = booking_with([(popcorn, 2)])

    daytime.set(datetime(2026, 11, 18, 12, 5))
    with committed():
        set_quantity(booking, popcorn, 1)
    assert len(owner_emails(mailoutbox)) == 1

    daytime.set(datetime(2026, 11, 18, 12, 10))
    with committed():
        set_quantity(booking, popcorn, 3)
    emails = owner_emails(mailoutbox)
    assert len(emails) == 2
    assert "3 × Popcorn machine" in emails[1].body
    assert len(owner_texts.to(OWNER_PHONE)) == 2


def test_another_booking_taking_her_stock_alerts_only_the_booking_left_short(
    daytime, owner_texts, committed, mailoutbox
):
    chairs = variant("Chiavari chair", stock=10)
    first = booking_with([(chairs, 8)])
    assert alert_rows() == []

    with committed():
        second = booking_with([(chairs, 5)])

    (mail,) = owner_emails(mailoutbox)
    assert f"#{second.pk}" in mail.subject
    assert alert_rows(first) == []


def test_a_new_item_on_a_booking_alerts_with_only_what_is_still_needed(
    daytime, owner_texts, committed, mailoutbox
):
    popcorn, candy = variant("Popcorn machine"), variant("Cotton candy machine")
    booking = booking_with([(popcorn, 1)])
    SourcingNeed.objects.filter(booking=booking).update(status=S.ARRANGED)

    daytime.set(datetime(2026, 11, 18, 12, 5))
    with committed():
        BookingItemFactory(booking=booking, variant=candy, quantity=1)
        sourcing.sync_needs([candy.pk])

    mail = owner_emails(mailoutbox)[-1]
    assert "1 × Cotton candy machine" in mail.body
    assert "Popcorn" not in mail.body


def test_urgent_when_the_event_is_within_three_days(daytime, owner_texts, committed, mailoutbox):
    popcorn = variant("Popcorn machine")
    with committed():
        soon = booking_with([(popcorn, 1)], event_date=TODAY + timedelta(days=3))
        booking_with([(popcorn, 1)], event_date=TODAY + timedelta(days=4))

    subjects = sorted(mail.subject for mail in owner_emails(mailoutbox))
    assert subjects[0].startswith(f"Items to source for booking #{soon.pk + 1}")
    assert subjects[1] == f"URGENT: Items to source for booking #{soon.pk}, event Sat, Nov 21"
    urgent = [m for m in owner_texts.to(OWNER_PHONE) if f"#{soon.pk} " in m["body"]]
    assert urgent[0]["body"].startswith("Atglace Events: URGENT: Items to source")


def test_customer_cart_holds_do_not_alert_until_paid(daytime, owner_texts, committed, mailoutbox):
    popcorn = variant("Popcorn machine")
    with committed():
        cart = availability.reserve(
            [(popcorn, 2)],
            LATER,
            customer_name="Ada Planner",
            email="ada@example.com",
            phone="555-0100",
            delivery_address="1 Main St, Dallas, TX",
        )
    assert SourcingNeed.objects.filter(booking=cart).exists()
    assert owner_emails(mailoutbox) == []
    assert alert_rows() == []

    with committed():
        ledger.record_manual_payment(
            cart,
            method=Payment.Method.ZELLE,
            amount=cart.total,
            received_at=timezone.now(),
            reference="ZL-1",
            received_by=None,
        )

    (mail,) = owner_emails(mailoutbox)
    assert "2 × Popcorn machine" in mail.body
    texts = [m for m in owner_texts.to(OWNER_PHONE) if "Items to source" in m["body"]]
    assert len(texts) == 1


def test_a_manual_payment_hold_alerts_and_its_payment_does_not_alert_again(
    daytime, owner_texts, committed, mailoutbox
):
    popcorn = variant("Popcorn machine")
    with committed():
        held = booking_with(
            [(popcorn, 2)],
            status=B.HELD,
            hold_expires_at=timezone.now() + timedelta(hours=24),
            payment_choice="zelle",
        )
    assert len(owner_emails(mailoutbox)) == 1

    daytime.set(datetime(2026, 11, 18, 13, 0))
    with committed():
        ledger.record_manual_payment(
            held,
            method=Payment.Method.ZELLE,
            amount=held.total,
            received_at=timezone.now(),
            reference="ZL-2",
            received_by=None,
        )

    assert len(owner_emails(mailoutbox)) == 1


def test_switch_off_sends_nothing_and_turning_it_on_sends_no_old_news(
    daytime, owner_texts, committed, mailoutbox, django_user_model
):
    owner = django_user_model.objects.create_user("owner", password="x")  # noqa: S106
    assert site_settings.sourcing_alerts_enabled() is True
    site_settings.set_switch("sourcing_alerts_enabled", False, by=owner)
    change = SiteSettingsChange.objects.latest("pk")
    assert change.changed_by == owner
    assert change.changes == {"sourcing_alerts_enabled": [True, False]}

    popcorn = variant("Popcorn machine")
    with committed():
        booking = booking_with([(popcorn, 2)])
    assert owner_emails(mailoutbox) == [] and owner_texts.sent == []

    site_settings.set_switch("sourcing_alerts_enabled", True, by=owner)
    daytime.set(datetime(2026, 11, 18, 12, 5))
    with committed():
        sourcing.alert_booking(booking)
    assert owner_emails(mailoutbox) == []

    with committed():
        set_quantity(booking, popcorn, 3)
    assert len(owner_emails(mailoutbox)) == 1


def test_switch_turned_off_after_queueing_skips_the_waiting_texts(
    clock, owner_texts, committed, mailoutbox
):
    clock.set(datetime(2026, 11, 18, 22, 30))
    popcorn = variant("Popcorn machine")
    with committed():
        booking = booking_with([(popcorn, 2)])
    (row,) = alert_rows(booking, channel="sms")
    assert row.status == Notification.Status.SCHEDULED

    row_settings = site_settings.get()
    row_settings.sourcing_alerts_enabled = False
    row_settings.save()
    site_settings.forget()
    clock.set(datetime(2026, 11, 19, 8, 0))
    dispatch.send_due()

    row.refresh_from_db()
    assert row.status == Notification.Status.SKIPPED
    assert owner_texts.sent == []


def test_owner_alerts_off_sends_the_email_only(daytime, owner_texts, committed, mailoutbox):
    row = site_settings.get()
    row.owner_alerts_enabled = False
    row.save()
    site_settings.forget()
    popcorn = variant("Popcorn machine")
    with committed():
        booking_with([(popcorn, 2)])

    assert len(owner_emails(mailoutbox)) == 1
    assert owner_texts.sent == []


def test_texts_in_quiet_hours_wait_until_8_am_but_the_email_goes_now(
    clock, owner_texts, committed, mailoutbox
):
    clock.set(datetime(2026, 11, 18, 22, 30))
    popcorn = variant("Popcorn machine")
    with committed():
        booking = booking_with([(popcorn, 2)])

    assert len(owner_emails(mailoutbox)) == 1
    assert owner_texts.sent == []
    (row,) = alert_rows(booking, channel="sms")
    assert row.status == Notification.Status.SCHEDULED
    assert row.send_after == at(date(2026, 11, 19), 8)

    clock.set(datetime(2026, 11, 19, 8, 0))
    assert dispatch.send_due() == 1
    assert len(owner_texts.to(OWNER_PHONE)) == 1


def test_whatsapp_goes_with_a_template(daytime, owner_texts, committed, settings):
    settings.WHATSAPP_ENABLED = True
    settings.TWILIO_WHATSAPP_FROM = "+14695550001"
    settings.WHATSAPP_TEMPLATES = {"owner_sourcing": "HX" + "1" * 32}
    popcorn = variant("Popcorn machine")
    with committed():
        booking = booking_with([(popcorn, 2)])

    (row,) = alert_rows(booking, channel="whatsapp")
    assert row.status == Notification.Status.SENT


def test_arranging_everything_before_the_email_goes_skips_it(
    daytime, owner_texts, run_tasks, mailoutbox, django_capture_on_commit_callbacks
):
    popcorn = variant("Popcorn machine")
    with django_capture_on_commit_callbacks() as callbacks:
        booking = booking_with([(popcorn, 2)])
    SourcingNeed.objects.filter(booking=booking).update(status=S.ARRANGED)
    for callback in callbacks:
        callback()

    assert owner_emails(mailoutbox) == []
    (email_row,) = alert_rows(booking, channel="email")
    assert email_row.status == Notification.Status.SKIPPED


def test_past_events_do_not_alert(daytime, owner_texts, committed, mailoutbox):
    popcorn = variant("Popcorn machine")
    with committed():
        booking_with([(popcorn, 2)], event_date=TODAY - timedelta(days=1))

    assert owner_emails(mailoutbox) == []


def test_checking_out_with_zelle_alerts_the_owner(client, settings, event_date):
    items = catalogue()
    items["table"].stock_quantity = 0
    items["table"].save(update_fields=["stock_quantity"])
    ready_to_review(client, event_date, items)

    with mock.patch.object(stripe_service, "create_checkout_session") as checkout:
        client.post(step_url("review"), review_data(choice="zelle"))

    checkout.assert_not_called()
    booking = Booking.objects.get()
    assert booking.status == B.HELD
    assert SourcingNeed.objects.get(booking=booking).quantity == 2
    (row,) = alert_rows(booking, channel="email")
    assert row.recipient == settings.BUSINESS_EMAIL
