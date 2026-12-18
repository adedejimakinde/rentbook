"""The Items tab: the catalogue a page at a time, the active switch, and prices and stock.

Changes are written to the admin's change log (LogEntry), the same history the admin keeps.
Stock changes go through inventory.save_variants, which locks the rows and flags bookings
left short.
"""

from django.contrib.admin.models import CHANGE, LogEntry
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Prefetch, Q

from apps.catalogue.models import Category, Item, ItemImage
from apps.inventory import services as inventory

PER_PAGE = 24
PHOTO_ORDER = ("-is_primary", "sort_order", "pk")


def log_change(user, obj, message):
    """Record a change in the admin history, as the admin would."""
    LogEntry.objects.log_actions(
        user_id=user.pk,
        queryset=[obj],
        action_flag=CHANGE,
        change_message=message,
        single_object=True,
    )


def _with_photos(items):
    return items.select_related("category").prefetch_related(
        Prefetch("images", queryset=ItemImage.objects.order_by(*PHOTO_ORDER)),
        "variants",
    )


def page(query="", category="", show="", page_number=1):
    """One page of items: active first, then by category and name."""
    items = Item.objects.annotate(photo_count=Count("images", distinct=True))
    query = query.strip()[:100]
    if query:
        items = items.filter(Q(name__icontains=query) | Q(category__name__icontains=query))
    if category.isdigit():
        items = items.filter(category_id=int(category))
    if show == "hidden":
        items = items.filter(is_active=False)
    items = _with_photos(items).order_by("-is_active", "category__sort_order", "name")
    return Paginator(items, PER_PAGE).get_page(page_number)


def get_item(item_id):
    return (
        Item.objects.select_related("category")
        .prefetch_related(Prefetch("images", queryset=ItemImage.objects.order_by(*PHOTO_ORDER)))
        .get(pk=item_id)
    )


def set_active(item_id, active, *, by):
    """Show or hide an item on the website. Returns the item."""
    with transaction.atomic():
        item = Item.objects.select_for_update().get(pk=item_id)
        if item.is_active != active:
            item.is_active = active
            item.save(update_fields=["is_active", "updated_at"])
            log_change(by, item, "Shown on the website." if active else "Hidden from the website.")
    return item


def save_prices(item, item_form, variant_formset, *, by):
    """Save the item's prices and its options' prices and stock. Returns the shortage warning."""
    with transaction.atomic():
        changed = list(item_form.changed_data)
        item_form.save()
        variants = variant_formset.save(commit=False)
        short = inventory.save_variants(variants, deleted=variant_formset.deleted_objects)
        if variants or variant_formset.deleted_objects:
            changed.append("options")
        if changed:
            log_change(by, item, f"Changed {', '.join(changed)} on the Items screen.")
    return inventory.shortage_warning(short)


def categories():
    """Every category with how many items it holds and how many are shown."""
    return list(
        Category.objects.annotate(
            item_count=Count("items"),
            active_count=Count("items", filter=Q(items__is_active=True)),
        ).order_by("sort_order", "name")
    )
