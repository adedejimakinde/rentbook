"""The Bookings tab and one booking's screen: chips, search, sections and the Actions menu."""

from datetime import timedelta

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.bookings.models import Booking
from apps.dashboard.services import bookings_list
from apps.dashboard.tests.conftest import make_booking, staff
from apps.notifications.services import reminders

pytestmark = pytest.mark.django_db
S = Booking.Status


@pytest.fixture
def office_client(office):
    client = Client()
    client.force_login(office)
    return client


def soon(days=10):
    return timezone.localdate() + timedelta(days=days)


def page(client, **params):
    return client.get(reverse("dashboard:bookings"), params).content.decode()


def test_the_chips_show_in_order_with_upcoming_first(owner_client):
    html = page(owner_client)
    html = html[html.index('aria-label="Show bookings"') :]
    labels = ["Upcoming", "Today", "Needs attention", "Unpaid", "Completed", "Cancelled"]
    positions = [html.index(f">{label}") for label in labels]
    assert positions == sorted(positions)
    assert 'href="?filter=upcoming" hx-get="?filter=upcoming"' in html
    assert 'aria-current="page">Upcoming' in html


def test_upcoming_lists_soonest_first_and_skips_past_and_cancelled():
    later = make_booking(S.PAID, soon(20), customer_name="Later")
    sooner = make_booking(S.DEPOSIT_PAID, soon(3), customer_name="Sooner")
    make_booking(S.PAID, soon(-3), customer_name="Past")
    make_booking(S.CANCELLED, soon(5), customer_name="Gone")
    data = bookings_list.build()
    assert [card.booking.pk for card in data.cards] == [sooner.pk, later.pk]


def test_each_chip_filters_its_bookings():
    today = timezone.localdate()
    on_today = make_booking(S.PAID, today)
    unpaid = make_booking(S.DEPOSIT_PAID, soon(4), total="300.00", paid="100.00")
    flagged = make_booking(S.PAID, soon(6), needs_attention=True)
    done = make_booking(S.RETURNED, soon(-8), paid="100.00")
    cancelled = make_booking(S.CANCELLED, soon(9))

    def keys(key):
        return {card.booking.pk for card in bookings_list.build(key).cards}

    assert keys("today") == {on_today.pk}
    assert keys("unpaid") == {unpaid.pk}
    assert keys("attention") == {flagged.pk}
    assert keys("completed") == {done.pk}
    assert keys("cancelled") == {cancelled.pk}


def test_the_needs_attention_chip_shows_its_count():
    make_booking(S.PAID, soon(), needs_attention=True)
    make_booking(S.PAID, soon(), needs_attention=True)
    chip = next(chip for chip in bookings_list.build().chips if chip.key == "attention")
    assert chip.count == 2


@pytest.mark.parametrize(
    "term",
    ["Rivera", "maria@party.example", "(214) 555-0199", "214.555.0199", "2145550199"],
)
def test_search_finds_a_booking_by_name_email_or_phone_in_any_format(term):
    wanted = make_booking(
        S.PAID,
        soon(),
        customer_name="Maria Rivera",
        email="maria@party.example",
        phone="214-555-0199",
    )
    make_booking(S.PAID, soon(), customer_name="Someone Else", email="else@example.com")
    assert [card.booking.pk for card in bookings_list.build(query=term).cards] == [wanted.pk]


def test_search_finds_a_booking_by_number_with_or_without_the_hash():
    wanted = make_booking(S.RETURNED, soon(-40))
    for term in (str(wanted.pk), f"#{wanted.pk}"):
        assert wanted.pk in [card.booking.pk for card in bookings_list.build(query=term).cards]


def test_search_looks_through_every_booking_and_says_when_nothing_matches(owner_client):
    make_booking(S.CANCELLED, soon(-90), customer_name="Old Cancelled")
    assert "Old Cancelled" in page(owner_client, q="old cancelled")
    html = page(owner_client, q="nobody at all")
    assert "No bookings match" in html and "Show upcoming" in html


def test_cards_have_one_badge_and_needs_attention_wins():
    flagged = make_booking(S.PAID, soon(), needs_attention=True)
    plain = make_booking(S.PAID, soon(2))
    cards = {card.booking.pk: card for card in bookings_list.build().cards}
    assert (cards[flagged.pk].label, cards[flagged.pk].tone) == ("Needs attention", "danger")
    assert cards[plain.pk].label != "Needs attention"


def test_the_list_pages_twenty_at_a_time(owner_client):
    for day in range(25):
        make_booking(S.PAID, soon(day + 1))
    html = page(owner_client)
    assert html.count('class="app-row"') == 20
    assert "Page 1 of 2" in html
    assert page(owner_client, page=2).count('class="app-row"') == 5


def test_an_htmx_chip_tap_returns_only_the_results(owner_client):
    response = owner_client.get(
        reverse("dashboard:bookings"),
        {"filter": "unpaid"},
        HTTP_HX_REQUEST="true",
        HTTP_HX_TARGET="booking-results",
    )
    html = response.content.decode()
    assert '<div id="booking-results"' in html and "<html" not in html
    assert len(response.content) < 15_000


def test_crew_see_bookings_without_money(crew_client):
    make_booking(S.PAID, soon(), total="432.10")
    html = page(crew_client)
    assert "Ada Planner" in html and "$432.10" not in html


def test_the_owner_sees_the_total(owner_client):
    make_booking(S.PAID, soon(), total="432.10")
    assert "$432.10" in page(owner_client)


# One booking


def detail(client, booking, section=""):
    url = reverse("dashboard:booking", args=[booking.pk])
    return client.get(url, {"section": section} if section else {})


def test_the_owner_sees_all_six_sections(owner_client):
    html = detail(owner_client, make_booking()).content.decode()
    names = ["Summary", "Items", "Delivery", "Payments", "Messages", "History"]
    for name in names:
        assert f"section={name.lower()}" in html


def test_crew_see_only_summary_items_and_delivery(crew_client):
    booking = make_booking()
    html = detail(crew_client, booking).content.decode()
    for name in ("summary", "items", "delivery"):
        assert f"section={name}" in html
    for name in ("payments", "messages", "history"):
        assert f"section={name}" not in html
    assert "Print run sheet" in html
    for action in ("Record a payment", "Refund a payment", "Send balance link", "Cancel"):
        assert action not in html
    assert "Payments" not in detail(crew_client, booking, "payments").content.decode()


@pytest.mark.parametrize(
    "section", ["summary", "items", "delivery", "payments", "messages", "history"]
)
def test_every_section_loads_for_the_owner(owner_client, section):
    booking = make_booking()
    assert detail(owner_client, booking, section).status_code == 200
    response = owner_client.get(
        reverse("dashboard:booking", args=[booking.pk]),
        {"section": section},
        HTTP_HX_REQUEST="true",
        HTTP_HX_TARGET="booking-section",
    )
    assert response.status_code == 200 and "<html" not in response.content.decode()
    assert len(response.content) < 15_000


def test_the_owner_has_refund_in_the_actions_menu_and_office_does_not(owner_client, office_client):
    booking = make_booking()
    owner_html = detail(owner_client, booking).content.decode()
    office_html = detail(office_client, booking).content.decode()
    assert "Refund a payment" in owner_html and "Record a payment" in owner_html
    assert "Refund a payment" not in office_html and "Record a payment" in office_html
    assert "Tax exemption" not in office_html


def test_the_actions_menu_offers_the_run_sheet_and_balance_link(owner_client):
    booking = make_booking(S.DEPOSIT_PAID, soon(), total="300.00", paid="100.00")
    html = detail(owner_client, booking).content.decode()
    assert "Send balance link" in html and "Print run sheet" in html


def test_send_balance_link_from_the_booking(owner_client, monkeypatch):
    sent = []
    monkeypatch.setattr(reminders, "send_balance_link", lambda b: sent.append(b.pk) or True)
    booking = make_booking(S.DEPOSIT_PAID, soon(), total="300.00", paid="100.00")
    response = owner_client.post(reverse("dashboard:booking_send_balance", args=[booking.pk]))
    assert response.status_code == 302
    assert response["Location"] == reverse("dashboard:booking", args=[booking.pk])
    assert sent == [booking.pk]


def test_send_balance_link_says_when_nothing_is_owed(owner_client):
    booking = make_booking(S.PAID, soon())
    response = owner_client.post(
        reverse("dashboard:booking_send_balance", args=[booking.pk]), follow=True
    )
    assert "Nothing is owed on this booking" in response.content.decode()


@pytest.mark.parametrize(
    "name",
    ["booking_send_balance", "booking_send_invoice", "booking_resend_reminder", "booking_sync"],
)
def test_booking_actions_are_post_only_and_closed_to_crew(owner_client, crew_client, name):
    booking = make_booking()
    url = reverse(f"dashboard:{name}", args=[booking.pk])
    assert owner_client.get(url).status_code == 405
    assert crew_client.post(url).status_code == 403


def test_send_invoice_without_an_invoice_says_so(owner_client, monkeypatch):
    from apps.notifications.services import emails

    monkeypatch.setattr(emails, "queue_latest_invoice", lambda booking: False)
    booking = make_booking()
    response = owner_client.post(
        reverse("dashboard:booking_send_invoice", args=[booking.pk]), follow=True
    )
    assert "No invoice yet" in response.content.decode()
    assert response.redirect_chain[-1][0].endswith("?section=payments")


def test_resend_reminder_returns_to_messages(owner_client, monkeypatch):
    monkeypatch.setattr(reminders, "resend_last", lambda booking: True)
    booking = make_booking()
    response = owner_client.post(reverse("dashboard:booking_resend_reminder", args=[booking.pk]))
    assert response["Location"].endswith("?section=messages")


def test_an_unknown_booking_is_not_found(owner_client):
    assert owner_client.get(reverse("dashboard:booking", args=[999999])).status_code == 404


def test_a_staff_member_with_no_group_is_refused():
    client = Client()
    client.force_login(staff("nobody"))
    assert client.get(reverse("dashboard:bookings")).status_code == 403
