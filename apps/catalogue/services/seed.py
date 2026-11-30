"""The starting catalogue: the client's 20 items from atglace-content/items.md, unpriced."""

from django.db import transaction
from django.utils.text import slugify

from apps.catalogue.models import Category, Item, ItemVariant
from apps.catalogue.services.content import load_items

# Shown on category pages. Categories not listed here get no description.
CATEGORY_DESCRIPTIONS = {
    "Inflatables": "Bounce houses, water slides and obstacle courses, delivered, staked down "
    "and set up by our crew.",
    "Games & attractions": "Interactive games and rides that get every guest playing.",
    "Kids": "Soft play, kid-sized chairs and tables for the littlest guests.",
    "Seating": "Chairs in the colours and styles that suit your event.",
    "Tables": "Banquet tables for guest seating, buffets and gifts.",
    "Tents": "Cover and shade for weddings, graduations and outdoor parties.",
    "Backdrops & decor": "Backdrops and photo booths that make the photos.",
    "Concessions": "Treat machines your guests will line up for.",
}

# Shown in the home page's "Guest favourites" shelf. Set only when the item is created.
FEATURED = {
    "titan-splash-water-slide",
    "royal-blue-castle-bounce-house",
    "toddler-soft-play",
    "chiavari-chair",
    "royal-romance-heart-backdrop",
    "photo-booth-360",
    "golf-simulator",
    "mechanical-bull",
}


@transaction.atomic
def seed_catalogue(specs=None):
    """Create any missing categories, items and variants. Returns counts of rows created.

    Existing rows are left exactly as they are, so prices, stock and descriptions that
    staff have edited since are never overwritten.
    """
    specs = load_items() if specs is None else specs
    created = {"categories": 0, "items": 0, "variants": 0}
    category_order = list(dict.fromkeys(spec.category for spec in specs))
    categories = {}
    for order, name in enumerate(category_order, start=1):
        category, was_created = Category.objects.get_or_create(
            slug=slugify(name),
            defaults={
                "name": name,
                "description": CATEGORY_DESCRIPTIONS.get(name, ""),
                "sort_order": order,
            },
        )
        categories[name] = category
        created["categories"] += was_created
    for spec in specs:
        item, was_created = Item.objects.get_or_create(
            slug=spec.slug,
            defaults={
                "category": categories[spec.category],
                "name": spec.name,
                "short_description": spec.short_description,
                "description": spec.description,
                "base_price": 0,
                "is_featured": spec.slug in FEATURED,
                "needs_power": spec.needs_power,
            },
        )
        created["items"] += was_created
        for variant_name in spec.options or ["Default"]:
            _, was_created = ItemVariant.objects.get_or_create(
                item=item,
                name=variant_name,
                defaults={"stock_quantity": 0, "stock_confirmed": False},
            )
            created["variants"] += was_created
    return created
