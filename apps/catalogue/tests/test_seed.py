"""The seed command creates the client's catalogue once and never overwrites edits."""

from decimal import Decimal
from io import StringIO

import pytest
from django.core.management import call_command

from apps.catalogue.models import Category, Item, ItemVariant

pytestmark = pytest.mark.django_db


def seed():
    out = StringIO()
    call_command("seed_catalogue", stdout=out)
    return out.getvalue()


def counts():
    return Category.objects.count(), Item.objects.count(), ItemVariant.objects.count()


def test_seed_creates_the_twenty_items_from_items_md():
    seed()

    assert counts() == (8, 20, 35)
    names = set(Item.objects.values_list("name", flat=True))
    assert {"Chiavari Chair", "Inflatable Golf Simulator", "Double Slushie Machine"} <= names
    assert Item.objects.get(slug="frame-tent").category.name == "Tents"
    assert Item.objects.get(slug="all-star-sports-challenge").category.name == (
        "Games & attractions"
    )
    assert Category.objects.get(name="Concessions").slug == "concessions"
    chair = Item.objects.get(slug="chiavari-chair")
    assert chair.description.startswith("Classic Chiavari chairs")
    assert chair.short_description == chair.description
    bull = Item.objects.get(slug="mechanical-bull")
    assert bull.short_description.startswith("A Texas favorite! Our mechanical bull")


def test_seed_variants():
    seed()

    def variants(slug):
        return set(ItemVariant.objects.filter(item__slug=slug).values_list("name", flat=True))

    assert variants("folding-chair") == {"White", "Black"}
    assert variants("chiavari-chair") == {"Gold", "Silver", "Black"}
    assert variants("kids-chiavari-chair") == {"Blue", "Pink", "Purple", "Red", "Yellow", "White"}
    assert variants("royal-romance-heart-backdrop") == {
        "Red",
        "White",
        "Pink",
        "Blue",
        "Green",
        "Purple",
    }
    assert variants("slushie-machine") == {"Default"}


def test_categories_follow_the_order_in_items_md():
    seed()
    assert list(Category.objects.values_list("name", flat=True)) == [
        "Inflatables",
        "Games & attractions",
        "Kids",
        "Seating",
        "Tables",
        "Tents",
        "Backdrops & decor",
        "Concessions",
    ]


def test_seed_prices_are_zero_and_stock_is_unconfirmed():
    seed()

    assert set(Item.objects.values_list("base_price", flat=True)) == {Decimal("0.00")}
    assert not ItemVariant.objects.filter(stock_confirmed=True).exists()
    assert set(ItemVariant.objects.values_list("stock_quantity", flat=True)) == {0}
    assert not Item.objects.filter(images__isnull=False).exists()


def test_seed_is_idempotent():
    seed()
    first = counts()

    output = seed()

    assert counts() == first
    assert "Created 0 categories, 0 items and 0 variants" in output


def test_seed_never_overwrites_staff_edits():
    seed()
    item = Item.objects.get(slug="royal-blue-castle-bounce-house")
    item.base_price = Decimal("150.00")
    item.short_description = "Edited by staff"
    item.save()
    variant = item.variants.get()
    variant.stock_quantity = 4
    variant.stock_confirmed = True
    variant.save()

    seed()

    item.refresh_from_db()
    variant.refresh_from_db()
    assert item.base_price == Decimal("150.00")
    assert item.short_description == "Edited by staff"
    assert (variant.stock_quantity, variant.stock_confirmed) == (4, True)


POWERED = {
    "titan-splash-water-slide",
    "royal-blue-castle-bounce-house",
    "jungle-rush-obstacle-course",
    "all-star-sports-challenge",
    "mechanical-bull",
    "golf-simulator",
    "photo-booth-360",
    "cotton-candy-machine",
    "slushie-machine",
}


def test_seed_marks_the_items_that_need_power():
    seed()
    powered = set(Item.objects.filter(needs_power=True).values_list("slug", flat=True))
    assert powered == POWERED


def test_seed_never_overwrites_a_staff_power_edit():
    seed()
    Item.objects.filter(slug="mechanical-bull").update(needs_power=False)
    Item.objects.filter(slug="round-table").update(needs_power=True)
    seed()
    assert not Item.objects.get(slug="mechanical-bull").needs_power
    assert Item.objects.get(slug="round-table").needs_power


def test_copy_has_no_long_dashes():
    seed()
    for item in Item.objects.all():
        for text in (item.name, item.description, item.short_description):
            assert "\u2014" not in text and "\u2013" not in text, item.slug
