"""Sourcing from other vendors: shortfalls become SourcingNeeds and stay in step with bookings."""

import threading
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import connection
from django.utils import timezone

from apps.bookings.models import Booking, BookingLogEntry, SourcingNeed
from apps.bookings.services import availability, lifecycle, quote, sourcing
from apps.bookings.tests.factories import (
    EVENT_DATE,
    BookingFactory,
    BookingItemFactory,
    DeliveryZoneFactory,
    ItemFactory,
    ItemVariantFactory,
    StockAdjustmentFactory,
)
from apps.inventory import services as inventory

pytestmark = pytest.mark.django_db
S = SourcingNeed.Status
B = Booking.Status

CUSTOMER = {
    "customer_name": "Ada Planner",
    "email": "ada@example.com",
    "phone": "555-0100",
    "delivery_address": "1 Main St, Dallas, TX",
}


def reserve(variant, quantity, event_date=EVENT_DATE):
    return availability.reserve([(variant, quantity)], event_date, **CUSTOMER)


def book(variant, quantity, status=B.PAID, event_date=EVENT_DATE, **kwargs):
    """A booking made outside the services (as the admin or a fixture would), then synced."""
    booking = BookingFactory(status=status, event_date=event_date, **kwargs)
    BookingItemFactory(booking=booking, variant=variant, quantity=quantity)
    sourcing.sync_needs([variant.pk])
    return booking


def open_needs(booking=None):
    needs = SourcingNeed.objects.filter(status__in=SourcingNeed.OPEN_STATUSES)
    if booking is not None:
        needs = needs.filter(booking=booking)
    return {(need.booking_id, need.variant_id): need.quantity for need in needs}


def chairs(stock=10, can_source=True):
    item = ItemFactory(name="Chiavari chair", can_source_from_vendors=can_source)
    return ItemVariantFactory(item=item, stock_quantity=stock)


# The defaults


def test_defaults_hide_stock_and_let_items_be_sourced():
    from apps.core import site_settings

    assert site_settings.hide_stock() is True
    assert ItemFactory().can_source_from_vendors is True


# Overbooking creates the right need


def test_booking_within_own_stock_needs_nothing():
    variant = chairs(stock=10)
    booking = reserve(variant, 10)

    assert booking.status == B.HELD
    assert open_needs() == {}


def test_overbooking_is_taken_and_creates_a_need_for_the_shortfall():
    variant = chairs(stock=10)
    booking = reserve(variant, 14)

    assert booking.items.get().quantity == 14
    need = SourcingNeed.objects.get()
    assert (need.booking, need.variant, need.quantity) == (booking, variant, 4)
    assert need.status == S.NEEDED
    assert need.event_date == EVENT_DATE


def test_item_with_no_stock_at_all_is_fully_sourced():
    variant = chairs(stock=0)
    booking = reserve(variant, 3)

    assert open_needs() == {(booking.pk, variant.pk): 3}


def test_overlapping_bookings_share_own_stock_first_come_first_served():
    variant = chairs(stock=10)
    book(variant, 8)
    second = reserve(variant, 5)
    third = reserve(variant, 4)

    assert open_needs() == {(second.pk, variant.pk): 3, (third.pk, variant.pk): 4}


def test_bookings_on_other_dates_do_not_count():
    variant = chairs(stock=10)
    book(variant, 10, event_date=EVENT_DATE - timedelta(days=1))
    booking = reserve(variant, 10)

    assert open_needs(booking) == {}


def test_buffer_days_make_neighbouring_dates_overlap(settings):
    settings.BOOKING_BUFFER_DAYS = 1
    variant = chairs(stock=10)
    book(variant, 7, event_date=EVENT_DATE - timedelta(days=1))
    booking = reserve(variant, 6)

    assert open_needs(booking) == {(booking.pk, variant.pk): 3}


def test_damaged_and_under_repair_units_are_not_own_stock():
    variant = chairs(stock=10)
    StockAdjustmentFactory(variant=variant, quantity=2)
    booking = reserve(variant, 9)

    assert open_needs(booking) == {(booking.pk, variant.pk): 1}


def test_damage_report_after_booking_creates_a_need():
    variant = chairs(stock=10)
    booking = book(variant, 10)

    short = inventory.save_adjustment(StockAdjustmentFactory.build(variant=variant, quantity=3))

    assert open_needs(booking) == {(booking.pk, variant.pk): 3}
    assert short == []


def test_packages_and_single_items_add_up_on_one_line():
    from apps.bookings.tests.factories import PackageFactory, PackageItemFactory

    variant = chairs(stock=10)
    package = PackageFactory(package_price=Decimal("100.00"))
    PackageItemFactory(package=package, variant=variant, quantity=8)
    DeliveryZoneFactory(zip_codes=["75201"])
    booking = quote.create_booking_from_quote(
        [{"variant_id": variant.pk, "quantity": 4}, {"package_id": package.pk, "quantity": 1}],
        EVENT_DATE,
        "75201",
        **CUSTOMER,
    )

    assert open_needs(booking) == {(booking.pk, variant.pk): 2}


@pytest.mark.django_db(transaction=True)
def test_simultaneous_checkouts_for_the_last_units_both_succeed_with_one_need():
    variant = chairs(stock=1)
    barrier = threading.Barrier(2)
    results = []

    def attempt():
        try:
            barrier.wait(timeout=10)
            reserve(variant, 1)
            results.append("reserved")
        except Exception as error:  # noqa: BLE001
            results.append(repr(error))
        finally:
            connection.close()

    threads = [threading.Thread(target=attempt) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert results == ["reserved", "reserved"]
    assert sorted(open_needs().values()) == [1]
    later = Booking.objects.order_by("created_at", "pk").last()
    assert list(open_needs()) == [(later.pk, variant.pk)]


# Cancellations, expiry and changes keep needs in step


def test_cancelling_the_booking_with_the_need_cancels_it():
    variant = chairs(stock=10)
    booking = reserve(variant, 12)
    booking.status = B.PAID
    booking.save()

    lifecycle.cancel_booking(booking)

    assert SourcingNeed.objects.get().status == S.CANCELLED
    assert open_needs() == {}


def test_cancelling_an_earlier_booking_frees_stock_for_later_ones():
    variant = chairs(stock=10)
    first = book(variant, 8)
    second = reserve(variant, 5)
    third = reserve(variant, 4)

    lifecycle.cancel_booking(first)

    assert open_needs() == {}
    assert set(SourcingNeed.objects.values_list("booking_id", "status")) == {
        (second.pk, S.CANCELLED),
        (third.pk, S.CANCELLED),
    }


def test_cancelling_part_of_the_overlap_shrinks_a_need():
    variant = chairs(stock=10)
    first = book(variant, 6)
    book(variant, 3)
    later = reserve(variant, 5)
    assert open_needs(later) == {(later.pk, variant.pk): 4}

    lifecycle.cancel_booking(first)

    assert open_needs(later) == {}


def test_arranged_need_is_kept_and_flagged_when_no_longer_needed():
    variant = chairs(stock=10)
    first = book(variant, 10)
    later = book(variant, 2)
    need = SourcingNeed.objects.get(booking=later)
    sourcing.update_need(need.pk, status=S.ARRANGED, vendor_name="Party Hub")

    lifecycle.cancel_booking(first)

    need.refresh_from_db()
    assert need.status == S.ARRANGED
    assert need.no_longer_needed is True
    rows, total = sourcing.attention_needs()
    assert total == 1 and rows[0].message == "No longer needed: let the vendor know"


def test_arranged_need_whose_quantity_grows_is_flagged():
    variant = chairs(stock=10)
    book(variant, 10)
    later = book(variant, 2)
    need = SourcingNeed.objects.get(booking=later)
    sourcing.update_need(need.pk, status=S.ARRANGED)

    lifecycle.change_item(later, variant, quantity=5)

    need.refresh_from_db()
    assert (need.quantity, need.quantity_changed, need.status) == (5, True, S.ARRANGED)
    sourcing.update_need(need.pk, vendor_name="Party Hub")
    need.refresh_from_db()
    assert need.quantity_changed is False


def test_lowering_a_quantity_below_own_stock_cancels_the_need():
    variant = chairs(stock=10)
    booking = book(variant, 13, status=B.HELD, hold_expires_at=timezone.now() + timedelta(days=1))

    lifecycle.change_item(booking, variant, quantity=9)

    assert open_needs() == {}


def test_removing_the_line_cancels_its_need():
    variant = chairs(stock=10)
    other = ItemVariantFactory(stock_quantity=10)
    booking = book(variant, 13, status=B.HELD, hold_expires_at=timezone.now() + timedelta(days=1))
    BookingItemFactory(booking=booking, variant=other, quantity=1)

    lifecycle.change_item(booking, variant, quantity=0)

    assert open_needs() == {}


def test_expired_hold_releases_its_need_and_stock():
    variant = chairs(stock=10)
    paid = book(variant, 10)
    held = reserve(variant, 3)
    Booking.objects.filter(pk=held.pk).update(hold_expires_at=timezone.now() - timedelta(minutes=1))

    released = availability.release_expired_holds()

    assert released == 1
    assert SourcingNeed.objects.get(booking=held).status == S.CANCELLED
    assert open_needs(paid) == {}


def test_reopening_a_cancelled_booking_brings_its_need_back():
    variant = chairs(stock=10)
    book(variant, 10)
    booking = book(variant, 2)
    lifecycle.cancel_booking(booking)
    assert open_needs() == {}

    lifecycle.reopen_booking(booking)

    assert open_needs() == {(booking.pk, variant.pk): 2}


def test_returned_booking_keeps_its_received_need():
    variant = chairs(stock=10)
    book(variant, 10, event_date=timezone.localdate() + timedelta(days=1))
    booking = book(
        variant, 2, status=B.DELIVERED, event_date=timezone.localdate() + timedelta(days=1)
    )
    need = SourcingNeed.objects.get(booking=booking)
    sourcing.update_need(need.pk, status=S.RECEIVED)

    lifecycle.mark_returned(booking)

    need.refresh_from_db()
    assert (need.status, need.no_longer_needed) == (S.RECEIVED, False)


def test_past_events_are_left_alone():
    variant = chairs(stock=10)
    booking = book(variant, 12)
    Booking.objects.filter(pk=booking.pk).update(
        event_date=timezone.localdate() - timedelta(days=3)
    )
    SourcingNeed.objects.update(event_date=timezone.localdate() - timedelta(days=3))
    Booking.objects.filter(pk=booking.pk).update(status=B.RETURNED)

    sourcing.sync_needs([variant.pk])

    assert SourcingNeed.objects.get().status == S.NEEDED


def test_sync_is_idempotent():
    variant = chairs(stock=10)
    reserve(variant, 12)

    assert sourcing.sync_needs([variant.pk]) == 0
    assert SourcingNeed.objects.count() == 1


# The per-item switch and the owner's hide-stock switch


def test_item_that_cannot_be_sourced_keeps_the_stock_limit():
    variant = chairs(stock=10, can_source=False)
    reserve(variant, 10)

    with pytest.raises(availability.InsufficientStockError):
        reserve(variant, 1)
    assert SourcingNeed.objects.count() == 0


def test_quote_refuses_only_items_that_cannot_be_sourced():
    DeliveryZoneFactory(zip_codes=["75201"])
    limited = chairs(stock=1, can_source=False)
    sourced = ItemVariantFactory(stock_quantity=1)

    built = quote.build_quote(
        [{"variant_id": limited.pk, "quantity": 2}, {"variant_id": sourced.pk, "quantity": 50}],
        EVENT_DATE,
        "75201",
    )

    available = {line.variant_id: line.available for line in built.lines}
    assert available == {limited.pk: False, sourced.pk: True}
    assert not built.is_bookable


def test_turning_hide_stock_off_brings_back_the_stock_limit_for_every_item(stock_limits):
    variant = chairs(stock=10)

    with pytest.raises(availability.InsufficientStockError):
        reserve(variant, 11)


def test_stock_cut_with_hide_stock_off_still_records_what_to_source(stock_limits):
    variant = chairs(stock=10)
    booking = book(variant, 10)

    short = inventory.save_adjustment(StockAdjustmentFactory.build(variant=variant, quantity=2))

    assert open_needs(booking) == {(booking.pk, variant.pk): 2}
    assert short == [booking]


def test_sourceable_shortfalls_are_not_reported_as_short_bookings():
    variant = chairs(stock=10)
    limited = chairs(stock=10, can_source=False)
    sourced_booking = book(variant, 12)
    limited_booking = book(limited, 10)
    StockAdjustmentFactory(variant=limited, quantity=1)

    short = availability.bookings_left_short([variant.pk, limited.pk])

    assert short == [limited_booking]
    assert sourced_booking not in short


# Which needs the owner works from


def manual_hold(variant, quantity, choice="zelle"):
    return book(
        variant,
        quantity,
        status=B.HELD,
        hold_expires_at=timezone.now() + timedelta(hours=24),
        payment_choice=choice,
    )


def test_customer_cart_holds_are_left_out_of_items_to_source():
    variant = chairs(stock=0)
    cart = book(
        variant,
        2,
        status=B.HELD,
        hold_expires_at=timezone.now() + timedelta(minutes=15),
        payment_choice="stripe",
    )
    fresh_cart = reserve(variant, 1)

    assert open_needs(cart) and open_needs(fresh_cart)
    assert sourcing.attention_needs()[1] == 0
    assert sourcing.needs_page("needed") == []


def test_manual_payment_holds_are_listed_as_awaiting_payment():
    variant = chairs(stock=0)
    booking = manual_hold(variant, 2)

    rows, total = sourcing.attention_needs()

    assert total == 1
    assert rows[0].need.booking == booking
    assert rows[0].awaiting_payment is True


def test_staff_holds_and_card_bookings_clearing_ach_are_listed():
    variant = chairs(stock=0)
    staff_hold = book(
        variant, 1, status=B.HELD, hold_expires_at=timezone.now() + timedelta(hours=48)
    )
    clearing = book(
        variant,
        1,
        status=B.HELD,
        hold_expires_at=timezone.now() + timedelta(days=7),
        payment_choice="stripe",
    )

    listed = {need.booking_id for need in sourcing.needs_page("needed")}

    assert listed == {staff_hold.pk, clearing.pk}


def test_expired_manual_hold_cancels_its_need():
    variant = chairs(stock=0)
    booking = manual_hold(variant, 2)
    Booking.objects.filter(pk=booking.pk).update(
        hold_expires_at=timezone.now() - timedelta(minutes=1)
    )

    availability.release_expired_holds()

    assert SourcingNeed.objects.get().status == S.CANCELLED
    assert sourcing.attention_needs()[1] == 0


def test_items_to_source_puts_the_soonest_event_first_and_marks_urgent():
    variant = chairs(stock=0)
    today = timezone.localdate()
    later = book(variant, 1, event_date=today + timedelta(days=20))
    soon = book(variant, 1, event_date=today + timedelta(days=3))
    week = book(variant, 1, event_date=today + timedelta(days=4))

    rows, total = sourcing.attention_needs()

    assert total == 3
    assert [row.need.booking_id for row in rows] == [soon.pk, week.pk, later.pk]
    assert [row.urgent for row in rows] == [True, False, False]


def test_arranged_needs_leave_items_to_source():
    variant = chairs(stock=0)
    booking = book(variant, 1)
    sourcing.update_need(SourcingNeed.objects.get().pk, status=S.ARRANGED)

    assert sourcing.attention_needs()[1] == 0
    assert [n.booking for n in sourcing.needs_page("arranged")] == [booking]
    assert sourcing.filter_counts() == {"needed": 0, "arranged": 1, "received": 0, "returned": 0}


# The owner's updates


def test_owner_walks_a_need_through_its_statuses_with_vendor_details(django_user_model):
    owner = django_user_model.objects.create_user("amara")
    variant = chairs(stock=0)
    booking = book(variant, 4)
    need = SourcingNeed.objects.get()

    sourcing.update_need(
        need.pk,
        status=S.ARRANGED,
        vendor_name="Party Hub",
        vendor_phone=" 214-555-0199 ",
        cost=Decimal("60.00"),
        notes="Pick up from the back door",
        by=owner,
    )
    sourcing.update_need(need.pk, status=S.RECEIVED, by=owner)
    sourcing.update_need(need.pk, status=S.RETURNED, by=owner)

    need.refresh_from_db()
    assert need.status == S.RETURNED
    assert (need.vendor_name, need.vendor_phone, need.cost) == (
        "Party Hub",
        "214-555-0199",
        Decimal("60.00"),
    )
    assert need.updated_by == owner
    log = list(booking.log.filter(action=BookingLogEntry.SOURCING).order_by("pk"))
    assert len(log) == 3
    assert "Needed → Arranged" in log[0].note
    assert "60" not in " ".join(entry.note for entry in log)


def test_repeating_a_status_changes_nothing():
    variant = chairs(stock=0)
    booking = book(variant, 1)
    need = SourcingNeed.objects.get()
    sourcing.update_need(need.pk, status=S.ARRANGED)

    sourcing.update_need(need.pk, status=S.ARRANGED)

    assert booking.log.filter(action=BookingLogEntry.SOURCING).count() == 1


@pytest.mark.parametrize(
    ("start", "target"),
    [(S.NEEDED, S.RETURNED), (S.RETURNED, S.NEEDED), (S.RECEIVED, S.NEEDED)],
)
def test_moves_that_skip_or_reverse_too_far_are_refused(start, target):
    variant = chairs(stock=0)
    book(variant, 1)
    SourcingNeed.objects.update(status=start)

    with pytest.raises(sourcing.SourcingError):
        sourcing.update_need(SourcingNeed.objects.get().pk, status=target)


def test_only_a_need_that_is_no_longer_needed_can_be_cancelled_by_hand():
    variant = chairs(stock=10)
    first = book(variant, 10)
    later = book(variant, 1)
    need = SourcingNeed.objects.get(booking=later)
    sourcing.update_need(need.pk, status=S.ARRANGED)

    with pytest.raises(sourcing.SourcingError):
        sourcing.update_need(need.pk, status=S.CANCELLED)

    lifecycle.cancel_booking(first)
    sourcing.update_need(need.pk, status=S.CANCELLED)
    need.refresh_from_db()
    assert need.status == S.CANCELLED
    with pytest.raises(sourcing.SourcingError):
        sourcing.update_need(need.pk, vendor_name="Too late")


def test_negative_cost_is_refused():
    variant = chairs(stock=0)
    book(variant, 1)

    with pytest.raises(sourcing.SourcingError):
        sourcing.update_need(SourcingNeed.objects.get().pk, cost=Decimal("-1"))


# Money


def test_cost_of_sourcing_counts_every_need_but_cancelled_ones():
    variant = chairs(stock=0)
    today = timezone.localdate()
    month_start = today.replace(day=1)
    month_after = (month_start + timedelta(days=32)).replace(day=1)
    kept = book(variant, 1, event_date=today + timedelta(days=1))
    dropped = book(variant, 1, event_date=today + timedelta(days=1))
    far = book(variant, 1, event_date=month_after + timedelta(days=5))
    for booking, cost in ((kept, "40.00"), (dropped, "25.00"), (far, "10.00")):
        need = SourcingNeed.objects.get(booking=booking)
        sourcing.update_need(need.pk, cost=Decimal(cost))
    lifecycle.cancel_booking(dropped)

    totals = sourcing.cost_summary(month_start, month_after, today)

    expected_month = Decimal("40.00") if kept.event_date < month_after else Decimal("0.00")
    assert totals["month"] == expected_month
    assert totals["upcoming"] == Decimal("50.00")
    assert sourcing.cost_of(sourcing.booking_needs(kept)) == Decimal("40.00")
