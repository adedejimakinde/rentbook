"""Group the eight starting categories into the five the business now uses.

The names, slugs and old descriptions are copied here on purpose, so later changes to the
seed cannot change what this migration does. It never touches prices, stock, item photos
or bookings, does nothing without categories, and is safe to run again.
"""

from django.db import migrations

# In display order: (slug, name, description, old slug renamed into it, its seeded text).
CATEGORIES = [
    (
        "bounce-houses-inflatables",
        "Bounce Houses & Inflatables",
        "Bounce houses, water slides, soft play and games, delivered and set up by our crew.",
        "inflatables",
        "Bounce houses, water slides and obstacle courses, delivered, staked down "
        "and set up by our crew.",
    ),
    (
        "chairs-tables",
        "Chairs & Tables",
        "Chairs and tables for every guest, with kid-sized sets for the little ones.",
        "seating",
        "Chairs in the colours and styles that suit your event.",
    ),
    ("tents", "Tents", "", None, None),
    (
        "decorations-backdrops",
        "Decorations & Backdrops",
        "Floral backdrops that make the photos.",
        "backdrops-decor",
        "Backdrops and photo booths that make the photos.",
    ),
    (
        "add-ons",
        "Add-ons",
        "A 360 photo booth and treat machines to finish the party.",
        "concessions",
        "Treat machines your guests will line up for.",
    ),
]

# (item slug, old category slug, new category slug)
MOVES = [
    ("all-star-sports-challenge", "games-attractions", "bounce-houses-inflatables"),
    ("mechanical-bull", "games-attractions", "bounce-houses-inflatables"),
    ("golf-simulator", "games-attractions", "bounce-houses-inflatables"),
    ("toddler-soft-play", "kids", "bounce-houses-inflatables"),
    ("kids-chiavari-chair", "kids", "chairs-tables"),
    ("kids-table-chair-set", "kids", "chairs-tables"),
    ("round-table", "tables", "chairs-tables"),
    ("rectangle-table", "tables", "chairs-tables"),
    ("photo-booth-360", "backdrops-decor", "add-ons"),
]

RETIRED = ["games-attractions", "kids", "tables"]

# A photo only shows with all of these, so they are always copied together.
PHOTO_FIELDS = [
    "image",
    "image_style",
    "image_width",
    "image_height",
    "placeholder",
    "renditions",
    "renditions_ready",
]


def _find_target(Category, slug, name):
    """The new category if it already exists, by slug or else by name (its slug is fixed)."""
    target = Category.objects.filter(slug=slug).first()
    if target is None:
        target = Category.objects.filter(name__iexact=name).first()
        if target is not None:
            target.slug = slug
            target.save()
    return target


def _merge(Item, old, target):
    """Move everything in `old` to `target`, with its photo if the target has none.

    Migration models run no signals, so deleting `old` leaves its photo files in storage.
    """
    Item.objects.filter(category_id=old.pk).update(category_id=target.pk)
    if old.image and not target.image:
        for field in PHOTO_FIELDS:
            setattr(target, field, getattr(old, field))
        target.save()
    old.delete()


def five_categories(apps, schema_editor):
    Category = apps.get_model("catalogue", "Category")
    Item = apps.get_model("catalogue", "Item")
    if not Category.objects.exists():
        return

    old_slugs = [row[3] for row in CATEGORIES if row[3]] + RETIRED
    old = {category.slug: category for category in Category.objects.filter(slug__in=old_slugs)}
    details = {slug: (name, description) for slug, name, description, _, _ in CATEGORIES}
    targets = {}
    merges = []
    for slug, name, description, old_slug, old_description in CATEGORIES:
        target = _find_target(Category, slug, name)
        source = old.get(old_slug)
        if source is not None and target is None:
            source.slug, source.name = slug, name
            if source.description == old_description:
                source.description = description
            source.save()
            target = source
        elif source is not None:
            merges.append((source, target))
        if target is not None:
            targets[slug] = target

    for item_slug, old_slug, new_slug in MOVES:
        if old_slug not in old:
            continue
        items = Item.objects.filter(slug=item_slug, category_id=old[old_slug].pk)
        if not items.exists():
            continue
        if new_slug not in targets:
            name, description = details[new_slug]
            targets[new_slug] = Category.objects.create(
                slug=new_slug, name=name, description=description
            )
        items.update(category_id=targets[new_slug].pk)

    for source, target in merges:
        _merge(Item, source, target)

    for slug in RETIRED:
        if slug in old and not Item.objects.filter(category_id=old[slug].pk).exists():
            old[slug].delete()

    order = [targets[row[0]].pk for row in CATEGORIES if row[0] in targets]
    for position, row in enumerate(CATEGORIES, start=1):
        if row[0] in targets:
            Category.objects.filter(pk=targets[row[0]].pk).update(sort_order=position)
    others = Category.objects.exclude(pk__in=order).order_by("sort_order", "name")
    for position, pk in enumerate(
        list(others.values_list("pk", flat=True)), start=len(CATEGORIES) + 1
    ):
        Category.objects.filter(pk=pk).update(sort_order=position)


class Migration(migrations.Migration):
    dependencies = [("catalogue", "0007_item_can_source_from_vendors")]

    operations = [migrations.RunPython(five_categories, migrations.RunPython.noop)]
