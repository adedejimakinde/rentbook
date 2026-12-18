"""Items: the catalogue with an active switch, each item's photos, prices and options."""

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.catalogue.models import Item, ItemImage
from apps.catalogue.services import photos
from apps.dashboard.forms import ItemPricesForm, OptionFormSet, PhotoUploadForm
from apps.dashboard.services import items as item_service
from apps.dashboard.views.common import is_htmx, page_context, staff_view

VIEW = "catalogue.view_item"
CHANGE = "catalogue.change_item"


@staff_view(VIEW)
def item_list(request):
    """Every item, a page at a time, with its photo, price and whether it shows on the site."""
    page = item_service.page(
        request.GET.get("q", ""),
        request.GET.get("category", ""),
        request.GET.get("show", ""),
        request.GET.get("page", 1),
    )
    context = page_context(
        request,
        "items",
        page=page,
        query=request.GET.get("q", "").strip(),
        show=request.GET.get("show", ""),
        can_change=request.user.has_perm(CHANGE),
    )
    if is_htmx(request) and request.headers.get("HX-Target") == "item-results":
        return render(request, "dashboard/_item_results.html", context)
    return render(request, "dashboard/items.html", context)


@require_POST
@staff_view(CHANGE)
def item_active(request, item_id):
    """Show or hide one item on the website."""
    if not Item.objects.filter(pk=item_id).exists():
        raise Http404
    item = item_service.set_active(item_id, request.POST.get("on") == "1", by=request.user)
    if is_htmx(request):
        return render(request, "dashboard/_item_switch.html", {"item": item, "can_change": True})
    messages.success(request, f"{item.name} is {'shown' if item.is_active else 'hidden'}.")
    return redirect(request.POST.get("next") or "dashboard:items")


def _option_formset(item, data=None):
    formset = OptionFormSet(data, instance=item, prefix="options")
    formset.queryset = item.variants.order_by("pk")
    return formset


@staff_view(VIEW)
def item_detail(request, item_id):
    """One item: photos (upload, set main, delete), prices, options and units owned."""
    try:
        item = item_service.get_item(item_id)
    except Item.DoesNotExist:
        raise Http404 from None
    can_change = request.user.has_perm(CHANGE)
    upload = PhotoUploadForm()
    prices = ItemPricesForm(instance=item, prefix="prices")
    options = _option_formset(item)
    if request.method == "POST":
        if not can_change:
            raise PermissionDenied
        if request.POST.get("form") == "photos":
            upload = PhotoUploadForm(request.POST, request.FILES)
            if upload.is_valid():
                try:
                    added = photos.add_photos(item, upload.cleaned_data["photos"])
                except ValidationError as error:
                    upload.add_error(
                        "photos", error.messages[0] if error.messages else "Bad photo."
                    )
                else:
                    messages.success(
                        request,
                        f"Added {len(added)} photo{'s' if len(added) != 1 else ''}. "
                        "Sizes are being made; they show here in a minute.",
                    )
                    return redirect("dashboard:item", item_id=item.pk)
        elif request.POST.get("form") == "prices":
            prices = ItemPricesForm(request.POST, instance=item, prefix="prices")
            options = _option_formset(item, request.POST)
            if prices.is_valid() and options.is_valid():
                try:
                    warning = item_service.save_prices(item, prices, options, by=request.user)
                except ValidationError as error:
                    messages.error(request, " ".join(error.messages))
                else:
                    if warning:
                        messages.warning(request, warning)
                    else:
                        messages.success(request, "Prices and options saved.")
                    return redirect("dashboard:item", item_id=item.pk)
    context = page_context(
        request,
        "items",
        item=item,
        photos=list(item.images.all()),
        form=upload,
        prices=prices,
        options=options,
        can_change=can_change,
    )
    return render(request, "dashboard/item.html", context)


@require_POST
@staff_view(CHANGE)
def item_photo_action(request, item_id, photo_id, action):
    """Set a photo as the main photo, or delete it."""
    photo = get_object_or_404(ItemImage, pk=photo_id, item_id=item_id)
    if action == "primary":
        photos.set_primary(photo)
        messages.success(request, "Main photo updated.")
    elif action == "delete":
        photos.delete_photo(photo)
        messages.success(request, "Photo deleted.")
    else:
        raise Http404
    return redirect("dashboard:item", item_id=item_id)


@staff_view("catalogue.view_category")
def category_list(request):
    """Categories with how many items each holds."""
    context = page_context(
        request,
        "items",
        categories=item_service.categories(),
        can_add=request.user.has_perm("catalogue.add_category"),
        can_change=request.user.has_perm("catalogue.change_category"),
    )
    return render(request, "dashboard/categories.html", context)


def old_photo_list(request):
    """The old Item photos list now lives under Items."""
    return redirect("dashboard:items")


def old_item_photos(request, item_id):
    return redirect("dashboard:item", item_id=item_id)
