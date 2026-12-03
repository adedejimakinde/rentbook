"""Bulk photo import: attach a folder of photos to items by file name.

A file is named after the item's slug, an optional option (one of the item's variant
names, slugified) and a trailing number: ``chiavari-chair-gold-1.jpg`` is the first
photo of the Gold Chiavari chair, ``round-table-2.jpg`` the second of the round table.

Each photo goes through the same pipeline as an admin upload (EXIF rotation, metadata
stripping, downscaling and renditions). A file whose bytes were imported before is
skipped. The first photo imported for an item with no main photo becomes its main photo,
and that photo decides whether the item is shown as a studio or a scene shot.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path

from django.core.files import File
from django.db import transaction
from django.utils.text import slugify
from PIL import Image, UnidentifiedImageError

from apps.catalogue.models import Item, ItemImage
from apps.catalogue.services import images

EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
NAME_PATTERN = re.compile(r"^(?P<base>[a-z0-9]+(?:-[a-z0-9]+)*)-(?P<number>\d+)$")


@dataclass
class Match:
    path: Path
    item: Item
    option: str
    number: int


@dataclass
class Report:
    """What an import did (or, on a dry run, would do), file by file."""

    imported: list = field(default_factory=list)  # (file name, item name, option)
    skipped: list = field(default_factory=list)  # (file name, reason)
    unmatched: list = field(default_factory=list)  # (file name, reason)
    styles: dict = field(default_factory=dict)  # item name -> studio/scene


def _items_by_slug():
    items = Item.objects.prefetch_related("variants")
    return {item.slug: item for item in items}


def match_file(path, items_by_slug):
    """The Match for a photo file, or a string saying why it matches no item."""
    stem = path.stem.lower()
    parsed = NAME_PATTERN.match(stem)
    if parsed is None:
        return "name does not end in -<number>, e.g. round-table-1.jpg"
    base, number = parsed["base"], int(parsed["number"])
    if base in items_by_slug:
        return Match(path, items_by_slug[base], "", number)
    for slug in sorted(items_by_slug, key=len, reverse=True):
        if not base.startswith(f"{slug}-"):
            continue
        option = base[len(slug) + 1 :]
        item = items_by_slug[slug]
        names = {slugify(variant.name): variant.name for variant in item.variants.all()}
        if option in names:
            return Match(path, item, names[option], number)
        return f'"{option}" is not an option of {item.name}'
    return "no item has this slug"


def _variant_order(match):
    order = [variant.name for variant in sorted(match.item.variants.all(), key=lambda v: v.pk)]
    return order.index(match.option) if match.option in order else -1


def _alt_text(match):
    return f"{match.item.name}, {match.option}" if match.option else match.item.name


def _import_one(match, file_hash, make_primary, sort_order):
    with transaction.atomic(), images.processing_inline(), match.path.open("rb") as handle:
        photo = ItemImage(
            item=match.item,
            image=File(handle, name=match.path.name),
            alt_text=_alt_text(match),
            sort_order=sort_order,
            is_primary=make_primary,
            source_hash=file_hash,
        )
        photo.save()
    images.process_image(photo)
    return photo


def style_for(path):
    """Studio or scene, judged from the photo file's background."""
    with Image.open(path) as source:
        source.load()
        upright = images.sanitise(source)
    return Item.ImageStyle.STUDIO if images.is_studio_shot(upright) else Item.ImageStyle.SCENE


def import_photos(folder, *, dry_run=False):
    """Import every photo in folder (not recursive). Returns a Report."""
    folder = Path(folder)
    report = Report()
    items_by_slug = _items_by_slug()
    known_hashes = set(
        ItemImage.objects.exclude(source_hash="").values_list("source_hash", flat=True)
    )
    matches = []
    for path in sorted(p for p in folder.iterdir() if p.is_file() and not p.name.startswith(".")):
        if path.suffix.lower() not in EXTENSIONS:
            report.unmatched.append((path.name, "not a JPEG, PNG or WebP photo"))
            continue
        result = match_file(path, items_by_slug)
        if isinstance(result, str):
            report.unmatched.append((path.name, result))
        else:
            matches.append(result)

    matches.sort(key=lambda m: (m.item.slug, m.option != "", _variant_order(m), m.number))
    has_primary = set(ItemImage.objects.filter(is_primary=True).values_list("item_id", flat=True))
    next_order = {}
    for match in matches:
        with match.path.open("rb") as handle:
            digest = images.file_hash(handle)
        if digest in known_hashes:
            report.skipped.append((match.path.name, "already imported"))
            continue
        try:
            style = style_for(match.path)
        except (UnidentifiedImageError, OSError):
            report.unmatched.append((match.path.name, "not a readable image"))
            continue
        known_hashes.add(digest)
        item = match.item
        make_primary = item.pk not in has_primary
        if item.pk not in next_order:
            last = item.images.order_by("-sort_order").values_list("sort_order", flat=True).first()
            next_order[item.pk] = 0 if last is None else last + 1
        report.imported.append((match.path.name, item.name, match.option))
        if make_primary:
            has_primary.add(item.pk)
            report.styles[item.name] = style
        if dry_run:
            continue
        _import_one(match, digest, make_primary, next_order[item.pk])
        next_order[item.pk] += 1
        if make_primary and item.image_style != style:
            item.image_style = style
            item.save(update_fields=["image_style", "updated_at"])
    return report
