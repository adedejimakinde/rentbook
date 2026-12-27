"""From eight categories to five: the data migration, the seed, redirects and hero links."""

from decimal import Decimal
from importlib import import_module

import pytest
from django.apps import apps as live_apps
from django.db import connection
from django.db.migrations.loader import MigrationLoader
from django.urls import reverse
from django.utils.text import slugify

from apps.bookings.models import BookingItem
from apps.bookings.tests.factories import BookingFactory, CategoryFactory, ItemFactory
from apps.catalogue import tasks
from apps.catalogue.models import Category, Item, ItemImage, ItemVariant
from apps.catalogue.services.content import load_items
from apps.catalogue.services.seed import CATEGORY_DESCRIPTIONS, seed_catalogue
from apps.core.services import EVENT_TABS, event_tabs

pytestmark = pytest.mark.django_db

migration = import_module("apps.catalogue.migrations.0008_five_categories")

# The catalogue as the server holds it: (category, seeded description, item slugs), in order.
OLD_CATALOGUE = [
    (
        "Inflatables",
        "Bounce houses, water slides and obstacle courses, delivered, staked down "
        "and set up by our crew.",
        [
            "titan-splash-water-slide",
            "royal-blue-castle-bounce-house",
            "jungle-rush-obstacle-course",
        ],
    ),
    (
        "Games & attractions",
        "Interactive games and rides that get every guest playing.",
        ["all-star-sports-challenge", "mechanical-bull", "golf-simulator"],
    ),
    (
        "Kids",
        "Soft play, kid-sized chairs and tables for the littlest guests.",
        ["toddler-soft-play", "kids-chiavari-chair", "kids-table-chair-set"],
    ),
    (
        "Seating",
        "Chairs in the colours and styles that suit your event.",
        ["chiavari-chair", "resin-chair", "folding-chair", "utility-chair"],
    ),
    (
        "Tables",
        "Banquet tables for guest seating, buffets and gifts.",
        ["round-table", "rectangle-table"],
    ),
    ("Tents", "Cover and shade for weddings, graduations and outdoor parties.", ["frame-tent"]),
    (
        "Backdrops & decor",
        "Backdrops and photo booths that make the photos.",
        ["royal-romance-heart-backdrop", "photo-booth-360"],
    ),
    (
        "Concessions",
        "Treat machines your guests will line up for.",
        ["cotton-candy-machine", "slushie-machine"],
    ),
]

NEW_CATALOGUE = {
    "Bounce Houses & Inflatables": {
        "titan-splash-water-slide",
        "royal-blue-castle-bounce-house",
        "jungle-rush-obstacle-course",
        "all-star-sports-challenge",
        "mechanical-bull",
        "golf-simulator",
        "toddler-soft-play",
    },
    "Chairs & Tables": {
        "chiavari-chair",
        "resin-chair",
        "folding-chair",
        "utility-chair",
        "round-table",
        "rectangle-table",
        "kids-chiavari-chair",
        "kids-table-chair-set",
    },
    "Tents": {"frame-tent"},
    "Decorations & Backdrops": {"royal-romance-heart-backdrop"},
    "Add-ons": {"cotton-candy-machine", "slushie-machine", "photo-booth-360"},
}


@pytest.fixture
def old_catalogue():
    """The eight categories with every item and variant, as seed_catalogue first made them."""
    specs = {spec.slug: spec for spec in load_items()}
    for order, (name, description, slugs) in enumerate(OLD_CATALOGUE, start=1):
        category = Category.objects.create(
            name=name, slug=slugify(name), description=description, sort_order=order
        )
        for slug in slugs:
            item = Item.objects.create(
                category=category, slug=slug, name=specs[slug].name, base_price=0
            )
            for option in specs[slug].options or ["Default"]:
                ItemVariant.objects.create(
                    item=item, name=option, stock_quantity=0, stock_confirmed=False
                )


def migrate():
    """Run the data migration with migration-time models, which fire no signals."""
    state = MigrationLoader(connection).project_state(
        ("catalogue", "0007_item_can_source_from_vendors")
    )
    assert state.apps.get_model("catalogue", "Category") is not live_apps.get_model(
        "catalogue", "Category"
    )
    migration.five_categories(state.apps, None)


def catalogue():
    """{category name: item slugs}, in the categories' display order."""
    return {
        category.name: set(category.items.values_list("slug", flat=True))
        for category in Category.objects.prefetch_related("items")
    }


def snapshot():
    """Every catalogue row in full, to compare before and after."""
    return [list(model.objects.order_by("pk").values()) for model in (Category, Item, ItemVariant)]


def with_photo(category, upload, name, style="studio"):
    """Give a category a processed photo, as the owner would."""
    category.image = upload(name)
    category.image_style = style
    category.save()
    tasks.process_image("catalogue.category", category.pk)
    category.refresh_from_db()
    assert category.renditions_ready
    return category


def stored_files(category):
    return [category.image.name, *(rendition["name"] for rendition in category.renditions)]


def test_the_eight_categories_become_five_in_order(old_catalogue):
    kept = {
        new: Category.objects.get(slug=old).pk
        for old, new in (
            ("inflatables", "bounce-houses-inflatables"),
            ("seating", "chairs-tables"),
            ("tents", "tents"),
            ("backdrops-decor", "decorations-backdrops"),
            ("concessions", "add-ons"),
        )
    }

    migrate()

    assert list(catalogue()) == list(NEW_CATALOGUE)
    assert catalogue() == NEW_CATALOGUE
    assert list(Category.objects.values_list("sort_order", flat=True)) == [1, 2, 3, 4, 5]
    # Renamed in place, not replaced.
    assert dict(Category.objects.values_list("slug", "pk")) == kept
    for category in Category.objects.all():
        assert category.slug == slugify(category.name)
        assert category.description == CATEGORY_DESCRIPTIONS[category.name]


def test_prices_stock_photos_and_bookings_are_left_alone(old_catalogue, upload):
    round_table = Item.objects.get(slug="round-table")
    round_table.base_price = Decimal("12.50")
    round_table.save()
    variant = round_table.variants.get()
    variant.stock_quantity, variant.stock_confirmed = 40, True
    variant.save()
    photo = ItemImage.objects.create(item=round_table, image=upload("table.jpg"), alt_text="Table")
    booking_line = BookingItem.objects.create(
        booking=BookingFactory(), variant=variant, quantity=3, unit_price=Decimal("12.50")
    )
    seating = with_photo(Category.objects.get(slug="seating"), upload, "owner-chairs.jpg")
    photo_row = ItemImage.objects.filter(pk=photo.pk).values().get()
    booking_row = BookingItem.objects.filter(pk=booking_line.pk).values().get()
    items = {row["slug"]: row for row in Item.objects.values()}
    variants = list(ItemVariant.objects.order_by("pk").values())

    migrate()

    round_table.refresh_from_db()
    assert round_table.category.slug == "chairs-tables"
    assert round_table.base_price == Decimal("12.50")
    assert list(ItemVariant.objects.order_by("pk").values()) == variants
    assert ItemImage.objects.filter(pk=photo.pk).values().get() == photo_row
    assert BookingItem.objects.filter(pk=booking_line.pk).values().get() == booking_row
    for row in Item.objects.values():
        before = items[row["slug"]]
        assert {**row, "category_id": None} == {**before, "category_id": None}
    renamed = Category.objects.get(slug="chairs-tables")
    assert renamed.pk == seating.pk
    assert stored_files(renamed) == stored_files(seating)
    assert renamed.renditions_ready and renamed.image_style == "studio"


@pytest.mark.parametrize("active", [True, False])
def test_an_owner_added_item_keeps_kids_alive_after_the_five(old_catalogue, active):
    kids = Category.objects.get(slug="kids")
    ItemFactory(category=kids, slug="mini-train", is_active=active)

    migrate()

    assert catalogue() == {**NEW_CATALOGUE, "Kids": {"mini-train"}}
    assert list(catalogue()) == [*NEW_CATALOGUE, "Kids"]
    kids.refresh_from_db()
    assert kids.description == "Soft play, kid-sized chairs and tables for the littlest guests."


def test_an_item_the_owner_already_moved_stays_where_it_is(old_catalogue):
    Item.objects.filter(slug="photo-booth-360").update(category=Category.objects.get(slug="tents"))

    migrate()

    assert Item.objects.get(slug="photo-booth-360").category.slug == "tents"


def test_an_edited_description_is_kept(old_catalogue):
    Category.objects.filter(slug="seating").update(description="Joy's own words.")

    migrate()

    assert Category.objects.get(slug="chairs-tables").description == "Joy's own words."


@pytest.mark.parametrize("owner_item", [False, True])
def test_a_second_run_changes_nothing(old_catalogue, owner_item):
    if owner_item:
        ItemFactory(category=Category.objects.get(slug="kids"), slug="mini-train")
    migrate()
    before = snapshot()

    migrate()

    assert snapshot() == before


def test_an_empty_database_stays_empty():
    migrate()

    assert not Category.objects.exists()


@pytest.mark.parametrize("slug", ["add-ons", "extras"])
def test_an_existing_target_is_reused_whether_found_by_slug_or_name(old_catalogue, slug):
    target = CategoryFactory(name="Add-ons", slug=slug, description="Mine.")
    ItemFactory(category=target, slug="snow-cone")
    ItemFactory(category=Category.objects.get(slug="concessions"), slug="popcorn")

    migrate()

    expected = NEW_CATALOGUE["Add-ons"] | {"snow-cone", "popcorn"}
    assert catalogue() == {**NEW_CATALOGUE, "Add-ons": expected}
    target.refresh_from_db()
    assert (target.slug, target.description, target.sort_order) == ("add-ons", "Mine.", 5)


def test_a_reused_target_takes_the_whole_photo_and_the_files_stay(client, old_catalogue, upload):
    old = with_photo(Category.objects.get(slug="concessions"), upload, "popcorn.jpg")
    target = CategoryFactory(name="Add-ons", slug="add-ons")
    storage = old.image.storage
    files = stored_files(old)
    assert len(files) > 1

    migrate()

    assert not Category.objects.filter(pk=old.pk).exists()
    target.refresh_from_db()
    for field in migration.PHOTO_FIELDS:
        assert getattr(target, field) == getattr(old, field), field
    assert target.image_width and target.image_height and target.placeholder
    assert all(storage.exists(name) for name in files)
    html = client.get(reverse("core:home")).content.decode()
    tile = html[: html.index(">Add-ons</span></a>")]
    tile = tile[tile.rindex('class="lift relative') :]
    assert "<picture" in tile and "object-contain" in tile


def test_a_reused_target_keeps_its_own_photo(old_catalogue, upload):
    old = with_photo(Category.objects.get(slug="concessions"), upload, "popcorn.jpg")
    target = with_photo(
        CategoryFactory(name="Add-ons", slug="add-ons"), upload, "mine.jpg", style="scene"
    )

    migrate()

    after = Category.objects.get(slug="add-ons")
    assert stored_files(after) == stored_files(target) and after.image_style == "scene"
    assert all(old.image.storage.exists(name) for name in stored_files(old))


def test_photo_fields_cover_every_field_a_photo_is_shown_from():
    from apps.core.models import RenditionsMixin

    expected = {field.name for field in RenditionsMixin._meta.get_fields()}
    assert set(migration.PHOTO_FIELDS) == expected | {"image", "image_style"}


def test_a_missing_target_is_created_only_for_a_listed_item(old_catalogue):
    concessions = Category.objects.get(slug="concessions")
    concessions.items.all().delete()
    concessions.delete()

    migrate()

    assert catalogue() == {**NEW_CATALOGUE, "Add-ons": {"photo-booth-360"}}
    assert list(catalogue()) == list(NEW_CATALOGUE)


def test_seeding_after_the_migration_creates_nothing(old_catalogue):
    migrate()
    before = snapshot()

    assert seed_catalogue() == {"categories": 0, "items": 0, "variants": 0}
    assert snapshot() == before


def test_a_fresh_seed_gives_the_same_five_categories():
    seed_catalogue()

    assert catalogue() == NEW_CATALOGUE
    assert list(catalogue()) == list(NEW_CATALOGUE)
    migrate()
    assert catalogue() == NEW_CATALOGUE


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("inflatables", "/rentals/bounce-houses-inflatables/"),
        ("games-attractions", "/rentals/bounce-houses-inflatables/"),
        ("seating", "/rentals/chairs-tables/"),
        ("tables", "/rentals/chairs-tables/"),
        ("backdrops-decor", "/rentals/decorations-backdrops/"),
        ("concessions", "/rentals/add-ons/"),
        ("kids", "/rentals/"),
    ],
)
def test_old_addresses_redirect_for_now_and_keep_the_query(client, old, new):
    seed_catalogue()

    plain = client.get(f"/rentals/{old}/")
    assert (plain.status_code, plain["Location"]) == (302, new)
    query = "date=2027-06-12&sort=price-high"
    assert client.get(f"/rentals/{old}/?{query}")["Location"] == f"{new}?{query}"
    assert client.get(f"/rentals/{old}/", follow=True).status_code == 200


def test_an_old_address_still_in_use_is_not_redirected(client):
    kids = CategoryFactory(name="Kids", slug="kids")
    item = ItemFactory(category=kids)
    assert client.get("/rentals/kids/").status_code == 200

    item.is_active = False
    item.save()
    assert client.get("/rentals/kids/").status_code == 302


def test_every_hero_tab_links_to_a_seeded_category(client):
    seed_catalogue()

    tabs = {tab["label"]: (tab["cta"], tab["url"]) for tab in event_tabs(Category.objects.all())}

    chairs = ("Shop chairs & tables", "/rentals/chairs-tables/")
    assert tabs == {
        "Birthdays": ("Shop bounce houses", "/rentals/bounce-houses-inflatables/"),
        "Weddings": chairs,
        "Church & school": chairs,
        "Celebrations": ("Shop add-ons", "/rentals/add-ons/"),
    }
    html = client.get("/").content.decode()
    assert all(client.get(url).status_code == 200 for _, url in tabs.values())
    assert len(EVENT_TABS) == 4 and "Shop bounce houses</a>" in html


def goes_well_with(client, slug):
    return [i.slug for i in client.get(f"/items/{slug}/").context["related"]]


def test_goes_well_with_fills_up_with_add_ons(client):
    seed_catalogue()
    add_ons = ["photo-booth-360", "cotton-candy-machine", "slushie-machine"]

    assert goes_well_with(client, "frame-tent") == add_ons
    assert goes_well_with(client, "royal-romance-heart-backdrop") == add_ons
    chair = goes_well_with(client, "chiavari-chair")
    assert chair[:2] == ["utility-chair", "kids-chiavari-chair"] and chair[2:] == add_ons[:2]
    assert goes_well_with(client, "photo-booth-360") == add_ons[1:]
    for slug in Item.objects.values_list("slug", flat=True):
        shown = goes_well_with(client, slug)
        assert len(shown) == len(set(shown)) <= 4 and slug not in shown


def test_goes_well_with_skips_hidden_items(client):
    seed_catalogue()
    Item.objects.filter(slug="photo-booth-360").update(is_active=False)

    assert goes_well_with(client, "frame-tent") == ["cotton-candy-machine", "slushie-machine"]


def test_linen_is_not_advertised(client):
    seed_catalogue()

    for url in ("/", "/rentals/"):
        head = client.get(url).content.decode().split("</head>")[0].lower()
        assert 'name="description"' in head and "linen" not in head
    assert "linen" not in client.get("/").content.decode().lower().split("</header>")[0]
