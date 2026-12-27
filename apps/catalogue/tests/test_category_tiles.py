"""Category tiles: demo photos never overwrite uploads, and empty categories stay hidden."""

import pytest
from django.urls import reverse

from apps.bookings.services import demo
from apps.bookings.tests.factories import CategoryFactory, ItemFactory, ItemVariantFactory
from apps.catalogue import tasks
from apps.catalogue.models import Category, Item
from apps.catalogue.services import content
from apps.catalogue.services.listing import categories_with_items
from apps.catalogue.services.seed import seed_catalogue

pytestmark = pytest.mark.django_db


def active_item(category, **kwargs):
    return ItemVariantFactory(item=ItemFactory(category=category, **kwargs)).item


def test_every_seeded_category_has_a_tile_photo_that_exists():
    seed_catalogue()
    assert set(Category.objects.values_list("slug", flat=True)) == set(demo.CATEGORY_PHOTOS)
    for file_name in demo.CATEGORY_PHOTOS.values():
        assert (content.PHOTOS_DIR / file_name).exists()


def test_seed_sets_category_photos_through_the_pipeline_with_the_right_fit():
    seed_catalogue()

    assert demo.seed_category_photos() == 5

    chairs = Category.objects.get(slug="chairs-tables")
    bounce = Category.objects.get(slug="bounce-houses-inflatables")
    assert chairs.image.name.startswith("categories/chiavari-chair-gold")
    assert chairs.renditions_ready
    assert {r["format"] for r in chairs.renditions} == {"avif", "webp", "jpeg"}
    assert chairs.image_fit == "contain"
    assert bounce.image_fit == "cover"
    assert demo.seed_category_photos() == 0


def test_seed_never_replaces_an_owner_upload(upload):
    seed_catalogue()
    tables = Category.objects.get(slug="chairs-tables")
    tables.image = upload("owner-tables.jpg")
    tables.save()

    demo.seed_category_photos()

    tables.refresh_from_db()
    assert tables.image.name.startswith("categories/owner-tables")


def test_home_tile_shows_studio_photo_contained_and_scene_photo_as_cover(client, upload):
    studio = CategoryFactory(name="Seating", image=upload(), image_style="studio")
    scene = CategoryFactory(name="Inflatables", image=upload(), image_style="scene")
    for category in (studio, scene):
        tasks.process_image("catalogue.category", category.pk)
        active_item(category)

    html = client.get(reverse("core:home")).content.decode()

    tiles = html.split('class="lift relative flex aspect-[4/5]')[1:]
    by_name = {
        name: next(t for t in tiles if f">{name}</span></a>" in t)
        for name in ("Seating", "Inflatables")
    }
    assert "object-contain" in by_name["Seating"]
    assert "object-cover" in by_name["Inflatables"]
    for tile in by_name.values():
        assert "bg-linear-to-t" in tile  # phones: name on a soft gradient at the bottom
        assert "bg-linear-to-b" in tile  # tablet and desktop: the original top and bottom fade
        assert "bg-ink/45" not in tile


def test_categories_with_no_active_items_are_hidden_everywhere(client):
    live = CategoryFactory(name="Seating", slug="seating")
    active_item(live, name="Gold chair")
    old = CategoryFactory(name="Chairs", slug="chairs")
    leftover = active_item(old, name="Old demo chair")
    leftover.is_active = False
    leftover.save()

    home = client.get(reverse("core:home")).content.decode()
    rentals = client.get(reverse("catalogue:list")).content.decode()

    assert ">Seating</span></a>" in home
    assert ">Chairs<" not in home
    assert 'href="/rentals/chairs/"' not in rentals
    assert client.get(old.get_absolute_url()).status_code == 404
    assert client.get(live.get_absolute_url()).status_code == 200
    assert Item.objects.filter(pk=leftover.pk).exists()


def test_seed_switches_off_old_demo_items_so_their_category_disappears():
    seed_catalogue()
    old = active_item(CategoryFactory(name="Chairs", slug="chairs"), slug="white-folding-chair")

    demo.retire_old_items()

    old.refresh_from_db()
    assert not old.is_active
    assert "chairs" not in set(categories_with_items().values_list("slug", flat=True))
