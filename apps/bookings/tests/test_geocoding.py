"""Delivery addresses: the Census lookup, its cache, and the ZIP fallback on every step."""

import socket
from decimal import Decimal
from unittest import mock

import pytest
from django.urls import reverse

from apps.bookings.models import Booking
from apps.bookings.services import booking_flow, geocoding
from apps.bookings.tests.flow_helpers import (
    HX,
    ZIP,
    add,
    catalogue,
    contact_data,
    event_data,
    review_data,
    set_details,
    step_url,
)
from apps.payments.services import stripe as stripe_service

pytestmark = pytest.mark.django_db

REAL_FETCH = geocoding._fetch  # saved before the autouse fake replaces it

# Trimmed from a real reply of the Census "onelineaddress" endpoint.
CENSUS_REPLY = {
    "result": {
        "input": {"address": {"address": "1500 marilla st dallas tx"}},
        "addressMatches": [
            {
                "matchedAddress": "1500 MARILLA ST, DALLAS, TX, 75201",
                "coordinates": {"x": -96.79698, "y": 32.776447},
                "addressComponents": {"city": "DALLAS", "state": "TX", "zip": "75201"},
            }
        ],
    }
}


@pytest.fixture
def items():
    return catalogue()


# The lookup service


def test_a_match_gives_zip_city_street_and_coordinates(census):
    census_reply = mock.Mock(return_value=CENSUS_REPLY)
    with mock.patch.object(geocoding, "_fetch", census_reply):
        status, address = geocoding.lookup("1500 Marilla St, Dallas TX")

    assert status == geocoding.FOUND
    assert (address.street, address.city, address.state, address.zip_code) == (
        "1500 Marilla St",
        "Dallas",
        "TX",
        "75201",
    )
    assert address.coordinates() == (Decimal("32.776447"), Decimal("-96.796980"))
    assert address.matched


def test_results_are_cached_by_the_address_as_typed(census):
    geocoding.lookup("1 Main St, Dallas, TX 75001")
    geocoding.lookup("  1 main st,   Dallas, TX 75001 ")
    assert len(census.calls) == 1


def test_no_match_is_cached_too(census):
    assert geocoding.lookup("1 Nowhere Rd") == (geocoding.NOT_FOUND, None)
    assert geocoding.lookup("1 Nowhere Rd") == (geocoding.NOT_FOUND, None)
    assert len(census.calls) == 1


def test_a_timeout_or_network_error_is_reported_as_failed_and_never_raises(census):
    census.fail = True
    assert geocoding.lookup("1 Main St, Dallas, TX 75001") == (geocoding.FAILED, None)


def test_the_request_gives_up_after_three_seconds(monkeypatch):
    monkeypatch.setattr(geocoding, "_fetch", REAL_FETCH)
    with mock.patch("urllib.request.urlopen", side_effect=socket.timeout) as urlopen:
        assert geocoding.lookup("1 Main St, Dallas, TX 75001")[0] == geocoding.FAILED
    assert urlopen.call_args.kwargs["timeout"] == 3
    url = urlopen.call_args.args[0].full_url
    assert url.startswith("https://geocoding.geo.census.gov/geocoder/locations/onelineaddress?")


def test_an_unexpected_reply_is_a_failure_not_an_error(census):
    with mock.patch.object(geocoding, "_fetch", return_value={"oops": True}):
        assert geocoding.lookup("1 Main St")[0] == geocoding.FAILED


def test_resolve_asks_for_the_zip_when_the_lookup_fails_and_suggests_a_typed_one(census):
    census.fail = True
    resolution = geocoding.resolve("1 Main St, Plano, TX 75074")
    assert resolution.needs_zip and resolution.address is None
    assert resolution.zip_hint == "75074"
    assert "could not check that address" in resolution.error


def test_resolve_with_a_zip_skips_the_lookup_and_keeps_the_address_as_typed(census):
    resolution = geocoding.resolve("12 Elm St, Plano", "75074")
    assert not census.calls
    address = resolution.address
    assert (address.street, address.city, address.zip_code, address.matched) == (
        "12 Elm St",
        "Plano",
        "75074",
        False,
    )
    assert address.coordinates() == (None, None)


def test_resolve_rejects_a_bad_fallback_zip(census):
    assert geocoding.resolve("12 Elm St", "123").error == "Enter a 5-digit ZIP code."


# Quote steps: home quick check and cart


def test_quick_check_falls_back_to_the_zip_when_the_lookup_fails(client, items, event_date, census):
    census.fail = True
    data = {"date": event_date.isoformat(), "address": "1 Main St, Dallas 75001"}

    html = client.post(reverse("core:quick_check"), data, headers=HX).content.decode()
    assert 'id="qc-zip-wrap" hx-swap-oob="true"' in html
    assert 'name="zip" value="75001"' in html
    assert "We deliver to" not in html

    html = client.post(
        reverse("core:quick_check"), {**data, "zip": "75001"}, headers=HX
    ).content.decode()
    assert "We deliver to Dallas, 75001 (Dallas)" in html
    assert client.session["event_zip"] == "75001"


def test_cart_quotes_by_the_looked_up_zip(client, items, event_date):
    add(client, "variant", items["chair"].pk, 2)
    html = set_details(client, event_date).content.decode()
    assert "Delivery to 1 Main St, Dallas, TX 75001" in html
    assert "$40.00" in html  # Dallas delivery fee
    assert client.session["event_zip"] == ZIP


def test_cart_asks_for_the_zip_when_the_lookup_fails_then_quotes(client, items, event_date, census):
    add(client, "variant", items["chair"].pk, 2)
    census.fail = True

    html = set_details(client, event_date).content.decode()
    assert 'id="cart-zip"' in html and f'value="{ZIP}"' in html
    assert "could not check that address" in html

    response = client.post(
        reverse("bookings:cart_details"),
        {"date": event_date.isoformat(), "address": "1 Main St, Dallas", "zip_code": ZIP},
        headers=HX,
    )
    html = response.content.decode()
    assert "Delivery to 1 Main St, Dallas, TX 75001" in html
    assert "Check out" in html


# Checkout: delivery step and the booking


def _to_delivery(client, items, event_date):
    add(client, "variant", items["chair"].pk, 2)
    set_details(client, event_date)
    client.post(step_url("event"), event_data(event_date))


def test_delivery_step_is_prefilled_with_the_address_from_the_quote(client, items, event_date):
    _to_delivery(client, items, event_date)
    html = client.get(step_url("delivery")).content.decode()
    assert 'value="1 Main St, Dallas, TX 75001"' in html
    assert 'name="zip_code"' not in html


def test_delivery_step_falls_back_to_the_zip_and_checkout_goes_on(
    client, items, event_date, census
):
    _to_delivery(client, items, event_date)
    census.fail = True
    data = {"address": "9 Oak Ave, Dallas", "surface": "grass", "crew_notes": ""}

    response = client.post(step_url("delivery"), data)
    html = response.content.decode()
    assert response.status_code == 200
    assert 'name="zip_code"' in html and "could not check that address" in html

    response = client.post(step_url("delivery"), {**data, "zip_code": ZIP})
    assert response.url == step_url("contact")
    saved = client.session[booking_flow.FLOW_KEY][booking_flow.DELIVERY]
    assert (saved["street"], saved["city"], saved["zip_code"]) == ("9 Oak Ave", "Dallas", ZIP)
    assert saved["matched"] is False and saved["latitude"] == ""


def test_an_unknown_address_also_asks_for_the_zip(client, items, event_date):
    _to_delivery(client, items, event_date)
    response = client.post(
        step_url("delivery"), {"address": "1 Nowhere Rd", "surface": "grass", "crew_notes": ""}
    )
    html = response.content.decode()
    assert "could not find that address" in html and 'name="zip_code"' in html


def _book(client):
    client.post(step_url("contact"), contact_data())
    with mock.patch.object(
        stripe_service, "create_checkout_session", return_value={"url": "https://stripe.test/c"}
    ):
        client.post(step_url("review"), review_data())
    return Booking.objects.get()


def test_the_booking_stores_the_full_address_city_and_coordinates(client, items, event_date):
    _to_delivery(client, items, event_date)
    client.post(
        step_url("delivery"),
        {"address": "1 Main St, Dallas, TX 75001", "surface": "grass", "crew_notes": ""},
    )

    booking = _book(client)

    assert booking.delivery_address == "1 Main St\nDallas, TX 75001"
    assert booking.city == "Dallas" and booking.zip_code == ZIP
    assert booking.latitude == Decimal("32.776700")
    assert booking.longitude == Decimal("-96.797000")


def test_a_fallback_booking_has_the_address_as_typed_and_no_coordinates(
    client, items, event_date, census
):
    _to_delivery(client, items, event_date)
    census.fail = True
    client.post(
        step_url("delivery"),
        {"address": "9 Oak Ave, Dallas", "zip_code": ZIP, "surface": "grass", "crew_notes": ""},
    )

    booking = _book(client)

    assert booking.delivery_address == "9 Oak Ave\nDallas, TX 75001"
    assert booking.city == "Dallas" and booking.zip_code == ZIP
    assert booking.latitude is None and booking.longitude is None
