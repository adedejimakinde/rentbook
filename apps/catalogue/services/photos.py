"""Managing an item's photos from the dashboard: upload, choose the main photo, delete."""

from django.db import transaction
from django.db.models import Max

from apps.catalogue.models import Item, ItemImage


@transaction.atomic
def add_photos(item, files):
    """Add uploaded photos to an item, after its existing ones. Returns the new ItemImages.

    The first photo becomes the main photo when the item has none. Each upload goes
    through the usual pipeline: metadata is stripped on save and sizes are made in the
    background.
    """
    item = Item.objects.select_for_update().get(pk=item.pk)
    last = item.images.aggregate(last=Max("sort_order"))["last"]
    order = 0 if last is None else last + 1
    needs_primary = not item.images.filter(is_primary=True).exists()
    added = []
    for upload in files:
        photo = ItemImage(
            item=item,
            image=upload,
            alt_text=item.name,
            sort_order=order,
            is_primary=needs_primary and not added,
        )
        photo.full_clean(exclude=["source_hash"])
        photo.save()
        added.append(photo)
        order += 1
    return added


@transaction.atomic
def set_primary(photo):
    """Make this photo the item's main photo (shown on cards and first in the gallery)."""
    list(ItemImage.objects.select_for_update().filter(item_id=photo.item_id))
    ItemImage.objects.filter(item_id=photo.item_id, is_primary=True).exclude(pk=photo.pk).update(
        is_primary=False
    )
    if not photo.is_primary:
        photo.is_primary = True
        photo.save(update_fields=["is_primary", "updated_at"])


@transaction.atomic
def delete_photo(photo):
    """Delete a photo and its files. Deleting the main photo promotes the next one."""
    item_id, was_primary = photo.item_id, photo.is_primary
    photo.delete()
    if was_primary:
        following = ItemImage.objects.filter(item_id=item_id).order_by("sort_order", "pk").first()
        if following is not None:
            set_primary(following)
