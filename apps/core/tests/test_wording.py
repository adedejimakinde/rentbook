"""Customer-facing wording: "Check out" and "Add to cart" instead of "Book" and "Book now"."""

import re
from pathlib import Path

import pytest
from django.conf import settings
from django.urls import reverse

from apps.bookings.tests.flow_helpers import add, catalogue, set_details

pytestmark = pytest.mark.django_db

ROOT = Path(settings.BASE_DIR)
# The rental terms, privacy page and SMS consent wording are legal text and are changed
# only on purpose, so they are not checked here.
LEGAL = {"terms.html", "privacy.html"}
# "Book again" (My bookings: the same rentals back in the cart) is the one "Book" action.
BOOK_ACTION = re.compile(r"\bBook( now)?\b(?!ing| again)|\bbook (now|online|once|one|by)\b")


def customer_templates():
    folders = [ROOT / "templates", *(ROOT / "apps").glob("*/templates")]
    for folder in folders:
        for path in folder.rglob("*"):
            if path.suffix not in (".html", ".txt") or path.name in LEGAL:
                continue
            if "admin" in path.parts or "dashboard" in path.parts:
                continue
            yield path


def test_no_customer_template_says_book_for_the_checkout_action():
    offenders = [
        f"{path.relative_to(ROOT)}: {match.group(0)}"
        for path in customer_templates()
        for match in BOOK_ACTION.finditer(path.read_text())
    ]
    assert offenders == []


def test_header_button_reads_shop_rentals_and_opens_the_catalogue(client):
    html = client.get("/").content.decode()
    header = html[html.index("<header") : html.index("</header>")]
    assert f'<a href="{reverse("catalogue:list")}" class="btn btn-primary' in header
    assert ">Shop rentals</a>" in header and "Book now" not in header


def test_public_pages_never_say_book_now(client):
    items = catalogue()
    add(client, "variant", items["chair"].pk, 2)
    for url in (
        "/",
        "/rentals/",
        "/about/",
        "/faq/",
        "/links/",
        "/packages/",
        items["chair"].item.get_absolute_url(),
        reverse("bookings:cart"),
    ):
        html = client.get(url).content.decode()
        assert "Book now" not in html and ">Book<" not in html, url


def test_cart_and_review_buttons_say_check_out(client, event_date):
    items = catalogue()
    add(client, "variant", items["chair"].pk, 2)
    html = set_details(client, event_date).content.decode()
    assert "Check out" in html and "Continue to booking" not in html


def test_the_order_is_still_called_a_booking(client):
    html = client.get(reverse("core:faq")).content.decode()
    assert "place my booking" in html
