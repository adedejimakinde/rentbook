"""Customer pages while the owner hides stock: no stock wording, prices only."""

import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.bookings.tests.factories import (
    BookingFactory,
    BookingItemFactory,
    ItemFactory,
    ItemVariantFactory,
)

pytestmark = pytest.mark.django_db

STOCK_WORDS = re.compile(
    r"\b(Available for this date|Only \d+ (left|available)|Unavailable|Sold out|"
    r"\d+ free on|Free on|live availability|Call to confirm|what's free|"
    r"See what is available|what is free)\b",
    re.IGNORECASE,
)


def make_item(stock=2, can_source=True, **kwargs):
    item = ItemFactory(can_source_from_vendors=can_source, **kwargs)
    variant = ItemVariantFactory(item=item, stock_quantity=stock)
    return item, variant


def book(variant, quantity, event_date):
    booking = BookingFactory(event_date=event_date)
    BookingItemFactory(booking=booking, variant=variant, quantity=quantity)


def visible_text(html):
    html = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html, flags=re.S)
    return re.sub(r"<[^>]+>", " ", html)


def test_catalogue_shows_no_stock_even_for_sold_out_and_unconfirmed_items(client, event_date):
    _, full = make_item(name="Booked up chairs", slug="booked")
    _, low = make_item(stock=5, name="Low tables", slug="low")
    make_item(stock=0, name="Unconfirmed linen", slug="linen")
    book(full, 2, event_date)
    book(low, 3, event_date)

    response = client.get(f"/rentals/?date={event_date:%Y-%m-%d}")
    text = visible_text(response.content.decode())

    assert "Booked up chairs" in text and "Low tables" in text
    assert not STOCK_WORDS.search(text), STOCK_WORDS.search(text)
    assert "is-off" not in response.content.decode()


def test_item_that_cannot_be_sourced_says_not_available_on_this_date(client, event_date):
    _, variant = make_item(can_source=False, name="Golf simulator", slug="golf")
    book(variant, 2, event_date)

    html = client.get(f"/rentals/?date={event_date:%Y-%m-%d}").content.decode()

    assert "Not available on this date" in html
    assert not STOCK_WORDS.search(visible_text(html))


def test_item_page_shows_price_and_no_stock_for_a_booked_up_date(client, event_date):
    item, variant = make_item(name="Bounce castle", slug="castle")
    book(variant, 2, event_date)

    page = client.get(f"{item.get_absolute_url()}?date={event_date:%Y-%m-%d}").content.decode()
    partial = client.get(
        f"{item.get_absolute_url()}availability/?variant={variant.pk}&quantity=40"
    ).content.decode()

    for html in (page, partial):
        assert not STOCK_WORDS.search(visible_text(html)), STOCK_WORDS.search(visible_text(html))
        assert "Not available" not in html
    assert "booking-form" in page
    assert len(partial.encode()) < 15_000


def test_item_page_for_an_item_that_cannot_be_sourced(client, event_date):
    item, variant = make_item(can_source=False, name="Golf simulator", slug="golf")
    url = f"{item.get_absolute_url()}availability/?variant={variant.pk}"

    client.get(f"{item.get_absolute_url()}?date={event_date:%Y-%m-%d}")
    assert "Not available" not in client.get(f"{url}&quantity=2").content.decode()
    html = client.get(f"{url}&quantity=3").content.decode()
    assert "Not available on this date" in html
    assert "Only" not in html


def test_item_page_without_a_date_asks_for_it_to_see_the_price(client):
    item, _ = make_item()

    html = client.get(item.get_absolute_url()).content.decode()

    assert "Pick your event date to see your price." in html
    assert "availability" not in visible_text(html).lower()


def test_home_and_quick_check_say_check_prices_for_your_date(client, event_date):
    home = client.get("/").content.decode()

    assert "Check prices for your date" in home
    assert "See what's free on your date" not in home
    assert "Check availability" not in home


def test_cart_without_a_date_asks_for_prices_only(client):
    _, variant = make_item()
    client.post("/cart/add/", {"kind": "variant", "id": variant.pk, "quantity": 1})

    text = visible_text(client.get("/cart/").content.decode())

    assert "availability" not in text.lower()


def test_catalogue_with_a_date_stays_within_the_query_budget(client, event_date):
    for index in range(14):
        make_item(name=f"Item {index}", slug=f"item-{index}", can_source=index % 2 == 0)
    client.get(f"/rentals/?date={event_date:%Y-%m-%d}")

    with CaptureQueriesContext(connection) as queries:
        client.get("/rentals/")

    assert len(queries) <= 10


def test_turning_the_switch_off_brings_back_the_stock_display(client, event_date, stock_limits):
    _, variant = make_item(stock=5, name="Low tables", slug="low")
    book(variant, 3, event_date)

    html = client.get(f"/rentals/?date={event_date:%Y-%m-%d}").content.decode()

    assert "Only 2 left for this date" in html
    assert "See what&#x27;s free on your date" in client.get("/").content.decode() or (
        "See what's free on your date" in client.get("/").content.decode()
    )
