"""The item page: "Check out" next to "Add to cart", and add to cart on "Goes well with"."""

from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.urls import reverse

from apps.bookings.services import cart as cart_service
from apps.bookings.tests.factories import CategoryFactory, ItemFactory, ItemVariantFactory

pytestmark = pytest.mark.django_db
HX = {"HX-Request": "true"}
PARTIAL_BUDGET = 15 * 1024


@pytest.fixture
def shelf():
    """A chair with two colours, plus related items: one plain, one with options, one unpriced."""
    seating = CategoryFactory(name="Seating", slug="seating")
    add_ons = CategoryFactory(name="Add-ons", slug="add-ons")
    chair = ItemFactory(category=seating, name="Chiavari", slug="chiavari", base_price=6)
    gold = ItemVariantFactory(item=chair, name="Gold", stock_quantity=50)
    ItemVariantFactory(item=chair, name="Silver", stock_quantity=50)
    plain = ItemVariantFactory(
        item=ItemFactory(category=add_ons, name="Utility", slug="utility", base_price=3)
    )
    resin = ItemFactory(category=seating, name="Resin", slug="resin", base_price=4)
    resin_white = ItemVariantFactory(item=resin, name="White")
    ItemVariantFactory(item=resin, name="Black")
    ItemVariantFactory(
        item=ItemFactory(category=seating, name="Throne", slug="throne", base_price=0)
    )
    return {"chair": chair, "gold": gold, "plain": plain, "resin": resin, "white": resin_white}


def _lines(client):
    lines = cart_service.get_lines(SimpleNamespace(session=client.session))
    return {(line["id"], line["quantity"]) for line in lines}


def test_item_page_has_add_to_cart_and_a_primary_check_out_button(client, shelf, event_date):
    url = shelf["chair"].get_absolute_url()
    html = client.get(
        f"{reverse('catalogue:availability', args=['chiavari'])}?date={event_date}"
        f"&variant={shelf['gold'].pk}&quantity=3"
    ).content.decode()
    assert 'aria-label="Add 3 to cart"' in html
    assert 'name="next" value="checkout"' in html and "btn btn-primary" in html
    assert ">Check out</button>" in html
    assert client.get(url).status_code == 200


def test_check_out_adds_the_chosen_option_and_quantity_then_opens_checkout(
    client, shelf, event_date
):
    client.get(f"{shelf['chair'].get_absolute_url()}?date={event_date.isoformat()}")
    data = {"kind": "variant", "id": shelf["gold"].pk, "quantity": 3, "next": "checkout"}

    response = client.post(reverse("bookings:cart_add"), data, headers=HX)

    assert response.status_code == 204
    assert response["HX-Redirect"] == reverse("bookings:step", args=["event"])
    assert _lines(client) == {(shelf["gold"].pk, 3)}
    event_step = client.get(response["HX-Redirect"]).content.decode()
    assert f'value="{event_date.isoformat()}"' in event_step


def test_check_out_works_without_javascript(client, shelf):
    data = {"kind": "variant", "id": shelf["gold"].pk, "quantity": 1, "next": "checkout"}
    response = client.post(reverse("bookings:cart_add"), data)
    assert response.status_code == 302
    assert response.url == reverse("bookings:step", args=["event"])


def test_check_out_on_an_unpriced_item_stays_on_the_page_with_the_reason(client, shelf):
    throne = shelf["chair"].category.items.get(slug="throne").variants.get()
    data = {"kind": "variant", "id": throne.pk, "quantity": 1, "next": "checkout"}
    response = client.post(reverse("bookings:cart_add"), data, headers=HX)
    assert response.status_code == 422
    assert "Call or WhatsApp us for a price" in response.content.decode()


def test_goes_well_with_cards_have_small_add_to_cart_buttons(client, shelf):
    html = client.get(shelf["chair"].get_absolute_url()).content.decode()
    related = html[html.index('id="related-heading"') :]

    assert f'id="related-add-{shelf["plain"].item.pk}"' in related
    assert f'name="id" value="{shelf["plain"].pk}"' in related
    assert 'name="compact" value="1"' in related
    picker = reverse("catalogue:option_picker", args=["resin"])
    assert f'hx-get="{picker}"' in related
    throne = shelf["chair"].category.items.get(slug="throne")
    assert f'id="related-add-{throne.pk}"' not in related  # "Call for price" has no button


def test_adding_a_related_item_confirms_briefly_and_updates_the_count(client, shelf):
    data = {"kind": "variant", "id": shelf["plain"].pk, "quantity": 1, "compact": "1"}
    response = client.post(reverse("bookings:cart_add"), data, headers=HX)
    html = response.content.decode()

    assert response.status_code == 200
    assert "Added." in html and "View cart" in html
    assert 'id="cart-count" href="/cart/" hx-swap-oob="true"' in html
    assert "Cart, 1 item" in html
    assert "<html" not in html and len(response.content) < PARTIAL_BUDGET


def test_items_with_options_open_a_compact_picker_first(client, shelf):
    response = client.get(reverse("catalogue:option_picker", args=["resin"]), headers=HX)
    html = response.content.decode()

    assert response.status_code == 200 and len(response.content) < PARTIAL_BUDGET
    assert "Choose an option" in html
    assert 'type="radio" name="id"' in html and ">White<" in html and ">Black<" in html
    assert f'hx-target="#related-add-{shelf["resin"].pk}"' in html

    data = {"kind": "variant", "id": shelf["white"].pk, "quantity": 1, "compact": "1"}
    client.post(reverse("bookings:cart_add"), data, headers=HX)
    assert _lines(client) == {(shelf["white"].pk, 1)}


def test_option_picker_is_404_for_hidden_items(client, shelf):
    shelf["resin"].is_active = False
    shelf["resin"].save()
    assert client.get(reverse("catalogue:option_picker", args=["resin"])).status_code == 404


def test_htmx_errors_are_swapped_in_so_customers_see_them(client):
    html = client.get("/").content.decode()
    assert '"code":"(409|422)","swap":true' in html


def test_unpriced_related_price_stays_call_for_price(client, shelf):
    throne = shelf["chair"].category.items.get(slug="throne")
    assert throne.base_price == Decimal("0")
    html = client.get(shelf["chair"].get_absolute_url()).content.decode()
    assert "Call for price" in html
