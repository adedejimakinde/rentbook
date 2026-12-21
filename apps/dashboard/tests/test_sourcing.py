"""Sourcing on the staff screens: Today, the Sourcing page, the booking, crew and Money."""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.bookings.models import Booking, SourcingNeed
from apps.bookings.services import sourcing
from apps.bookings.tests.factories import BookingItemFactory, ItemFactory, ItemVariantFactory
from apps.core import site_settings
from apps.core.models import SiteSettings, SiteSettingsChange
from apps.dashboard.services import crew as crew_service
from apps.dashboard.services import runsheet
from apps.dashboard.tests.conftest import make_booking

pytestmark = pytest.mark.django_db
S = SourcingNeed.Status
B = Booking.Status
DAY = date(2027, 6, 12)


def client_for(user):
    client = Client()
    client.force_login(user)
    return client


def short_booking(status=B.PAID, event_date=DAY, quantity=3, stock=0, name="Popcorn machine", **kw):
    """A booking of `quantity` units of an item she owns `stock` of, with its need created."""
    variant = ItemVariantFactory(item=ItemFactory(name=name), stock_quantity=stock)
    booking = make_booking(status, event_date, **kw)
    BookingItemFactory(booking=booking, variant=variant, quantity=quantity)
    sourcing.sync_needs([variant.pk])
    return booking


def arranged(booking, **details):
    need = booking.sourcing_needs.get()
    defaults = {
        "status": S.ARRANGED,
        "vendor_name": "Party Hub",
        "vendor_phone": "214-555-0199",
        "cost": Decimal("61.37"),
    }
    return sourcing.update_need(need.pk, **{**defaults, **details})


def set_switches(**values):
    SiteSettings.objects.update_or_create(pk=1, defaults=values)
    site_settings.forget()


# Today


def test_today_shows_items_to_source_soonest_first_with_urgent_and_awaiting_payment(owner_client):
    today = timezone.localdate()
    short_booking(event_date=today + timedelta(days=10), name="Golf simulator")
    short_booking(
        B.HELD,
        event_date=today + timedelta(days=2),
        name="Cotton candy machine",
        hold_expires_at=timezone.now() + timedelta(hours=24),
        payment_choice="zelle",
    )

    html = owner_client.get(reverse("dashboard:home")).content.decode()

    assert "Items to source" in html
    assert html.index("Cotton candy machine") < html.index("Golf simulator")
    assert "Urgent" in html
    assert "Awaiting payment" in html


def test_today_leaves_out_carts_still_at_checkout(owner_client):
    short_booking(
        B.HELD,
        event_date=timezone.localdate() + timedelta(days=2),
        hold_expires_at=timezone.now() + timedelta(minutes=15),
        payment_choice="stripe",
    )

    assert "Items to source" not in owner_client.get(reverse("dashboard:home")).content.decode()


# The Sourcing page


def test_sourcing_page_filters_by_status(owner_client):
    needed = short_booking(customer_name="Needed Nia")
    done = short_booking(customer_name="Arranged Ade")
    arranged(done)

    html = owner_client.get(reverse("dashboard:sourcing")).content.decode()
    assert "Needed Nia" in html and "Arranged Ade" not in html
    for label in ("Needed", "Arranged", "Received", "Returned to vendor"):
        assert f">{label}<" in html

    html = owner_client.get(reverse("dashboard:sourcing") + "?filter=arranged").content.decode()
    assert "Arranged Ade" in html and "Needed Nia" not in html
    assert needed.pk


def test_sourcing_page_htmx_returns_only_the_results(owner_client):
    short_booking()
    response = owner_client.get(
        reverse("dashboard:sourcing") + "?filter=needed",
        HTTP_HX_REQUEST="true",
        HTTP_HX_TARGET="sourcing-results",
    )
    html = response.content.decode()
    assert html.startswith('<div id="sourcing-results"')
    assert len(response.content) < 15_000


def test_sourcing_page_query_count_stays_flat(owner_client):
    for index in range(6):
        short_booking(customer_name=f"Customer {index}", name=f"Machine {index}")
    url = reverse("dashboard:sourcing")
    owner_client.get(url)
    with CaptureQueriesContext(connection) as few:
        owner_client.get(url)
    for index in range(6, 12):
        short_booking(customer_name=f"Customer {index}", name=f"Machine {index}")
    with CaptureQueriesContext(connection) as many:
        owner_client.get(url)
    assert len(many) == len(few)
    assert len(many) <= 12


def test_owner_marks_a_need_arranged_with_vendor_details(owner_client, owner):
    booking = short_booking()
    need = booking.sourcing_needs.get()

    response = owner_client.post(
        reverse("dashboard:sourcing_update", args=[need.pk]),
        {
            "status": "arranged",
            "vendor_name": "Party Hub",
            "vendor_phone": "214-555-0199",
            "cost": "75.50",
            "notes": "Back door",
        },
        HTTP_HX_REQUEST="true",
    )

    assert response.status_code == 200
    need.refresh_from_db()
    assert need.status == S.ARRANGED
    assert (need.vendor_name, need.cost, need.updated_by) == (
        "Party Hub",
        Decimal("75.50"),
        owner,
    )
    html = response.content.decode()
    assert html.startswith(f'<li id="need-{need.pk}"')
    assert "Mark received" in html
    assert "$75.50" in html


def test_refused_move_shows_an_error(owner_client):
    booking = short_booking()
    need = booking.sourcing_needs.get()

    response = owner_client.post(
        reverse("dashboard:sourcing_update", args=[need.pk]),
        {"status": "returned", "vendor_name": "", "vendor_phone": "", "notes": ""},
        HTTP_HX_REQUEST="true",
    )

    assert 'role="alert"' in response.content.decode()
    need.refresh_from_db()
    assert need.status == S.NEEDED


def test_office_updates_vendor_details_but_never_sees_or_changes_the_cost(office):
    booking = short_booking()
    arranged(booking, cost=Decimal("80.00"))
    need = booking.sourcing_needs.get()
    client = client_for(office)

    page = client.get(reverse("dashboard:sourcing") + "?filter=arranged").content.decode()
    assert "Party Hub" in page
    assert "$80" not in page and 'name="cost"' not in page

    client.post(
        reverse("dashboard:sourcing_update", args=[need.pk]),
        {"vendor_name": "Event Pros", "vendor_phone": "", "notes": "", "cost": "1"},
    )
    need.refresh_from_db()
    assert (need.vendor_name, need.cost) == ("Event Pros", Decimal("80.00"))


def test_crew_cannot_open_or_change_sourcing(crew_client):
    booking = short_booking()
    need = booking.sourcing_needs.get()

    assert crew_client.get(reverse("dashboard:sourcing")).status_code == 403
    response = crew_client.post(
        reverse("dashboard:sourcing_update", args=[need.pk]), {"status": "arranged"}
    )
    assert response.status_code == 403
    need.refresh_from_db()
    assert need.status == S.NEEDED


# The booking


def items_section(client, booking):
    return client.get(
        reverse("dashboard:booking", args=[booking.pk]) + "?section=items"
    ).content.decode()


def test_booking_shows_its_needs_and_cost_to_the_owner(owner_client):
    booking = short_booking()
    arranged(booking)

    html = items_section(owner_client, booking)

    assert "From other vendors" in html
    assert "Party Hub" in html
    assert "Cost of sourcing" in html and "$61.37" in html


def test_booking_hides_vendor_cost_from_office_and_needs_from_crew(office, crew_client):
    booking = short_booking()
    arranged(booking)

    office_html = items_section(client_for(office), booking)
    assert "Party Hub" in office_html
    assert "Cost of sourcing" not in office_html and "$61.37" not in office_html

    crew_html = items_section(crew_client, booking)
    assert "From other vendors" not in crew_html and "Party Hub" not in crew_html


def test_bookings_tab_links_to_sourcing_with_the_count(owner_client, crew_client):
    short_booking()
    html = owner_client.get(reverse("dashboard:bookings")).content.decode()
    assert reverse("dashboard:sourcing") in html
    assert 'aria-label="1 to source"' in html
    assert (
        reverse("dashboard:sourcing")
        not in crew_client.get(reverse("dashboard:bookings")).content.decode()
    )


# Crew and run sheet


def test_crew_card_says_pick_up_from_vendor_with_the_vendor_details(crew, owner):
    booking = short_booking(pickup_date=DAY + timedelta(days=1))
    arranged(booking, notes="Ask for Sam")
    set_switches(crew_sees_customer_phone=True, crew_sees_money=False)

    card = crew_service.schedule(DAY, crew)[0]
    line = card.sourced[0]

    assert line.action == "Pick up from vendor"
    assert (line.quantity, line.name, line.vendor_name) == (3, "Popcorn machine", "Party Hub")
    assert line.vendor_phone == "214-555-0199"
    assert line.cost is None
    owner_line = crew_service.schedule(DAY, owner)[0].sourced[0]
    assert owner_line.cost == Decimal("61.37")


def test_crew_sees_vendor_cost_only_while_crew_sees_money_is_on(crew):
    booking = short_booking()
    arranged(booking)
    set_switches(crew_sees_money=True)

    assert crew_service.schedule(DAY, crew)[0].sourced[0].cost == Decimal("61.37")


def test_vendor_phone_follows_the_crew_phone_switch(crew, crew_client):
    booking = short_booking()
    arranged(booking)
    set_switches(crew_sees_customer_phone=False)

    assert crew_service.schedule(DAY, crew)[0].sourced[0].vendor_phone == ""
    html = crew_client.get(reverse("dashboard:crew_day", args=[DAY.isoformat()])).content.decode()
    assert "Pick up from vendor" in html and "Party Hub" in html
    assert "214-555-0199" not in html and "$61.37" not in html


def test_pickup_stop_says_return_to_vendor_once_received(crew):
    booking = short_booking(B.DELIVERED, pickup_date=DAY + timedelta(days=1))
    arranged(booking)
    sourcing.update_need(booking.sourcing_needs.get().pk, status=S.RECEIVED)

    cards = crew_service.schedule(DAY + timedelta(days=1), crew)

    assert [line.action for line in cards[0].sourced] == ["Return to vendor"]


def test_run_sheet_lists_sourced_items_with_the_viewers_visibility(crew, owner):
    booking = short_booking()
    arranged(booking)
    set_switches(crew_sees_customer_phone=False, crew_sees_money=False)

    crew_sheet = runsheet.render_html(DAY, crew)
    owner_sheet = runsheet.render_html(DAY, owner)

    assert "Pick up from vendor" in crew_sheet and "Party Hub" in crew_sheet
    assert "214-555-0199" not in crew_sheet and "$61.37" not in crew_sheet
    assert "214-555-0199" in owner_sheet and "$61.37" in owner_sheet
    assert "Pick up from vendor (Party Hub): 3 × Popcorn machine" in crew_sheet


def test_crew_schedule_query_count_does_not_grow_with_sourced_bookings(
    crew, django_assert_max_num_queries
):
    for index in range(5):
        arranged(short_booking(customer_name=f"Customer {index}", name=f"Machine {index}"))
    with django_assert_max_num_queries(10):
        crew_service.schedule(DAY, crew)


# Money and settings


def test_money_shows_cost_of_sourcing_to_the_owner_only(owner_client, office):
    booking = short_booking(event_date=timezone.localdate() + timedelta(days=1))
    arranged(booking, cost=Decimal("120.00"))

    html = owner_client.get(reverse("dashboard:money")).content.decode()
    assert "Cost of sourcing" in html and "$120" in html

    office_html = client_for(office).get(reverse("dashboard:money")).content.decode()
    assert "Cost of sourcing" not in office_html


def test_hide_stock_switch_is_on_the_site_settings_page_and_logged(owner_client, owner):
    html = owner_client.get(reverse("dashboard:settings_site")).content.decode()
    assert ">Hide stock from customers</span>" in html

    owner_client.post(reverse("dashboard:switch"), {"switch": "hide_stock_from_customers"})

    assert site_settings.hide_stock() is False
    change = SiteSettingsChange.objects.get()
    assert change.changed_by == owner
    assert change.changes == {"hide_stock_from_customers": [True, False]}


def test_item_screen_has_the_can_source_switch(owner_client):
    item = ItemFactory(name="Bounce house")
    variant = ItemVariantFactory(item=item, stock_quantity=2)
    url = reverse("dashboard:item", args=[item.pk])
    assert "Can source from vendors" in owner_client.get(url).content.decode()

    owner_client.post(
        url,
        {
            "form": "prices",
            "prices-base_price": "25.00",
            "prices-caution_fee": "0",
            "options-TOTAL_FORMS": "1",
            "options-INITIAL_FORMS": "1",
            "options-MIN_NUM_FORMS": "0",
            "options-MAX_NUM_FORMS": "1000",
            "options-0-id": str(variant.pk),
            "options-0-item": str(item.pk),
            "options-0-name": "Default",
            "options-0-price_override": "",
            "options-0-stock_quantity": "2",
        },
    )

    item.refresh_from_db()
    assert item.can_source_from_vendors is False
