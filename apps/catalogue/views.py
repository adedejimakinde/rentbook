"""Public catalogue pages. Views stay thin; queries and wording live in services."""

from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET
from django.views.decorators.vary import vary_on_headers

from apps.bookings.services.cart import subtotal as cart_subtotal
from apps.catalogue.models import ItemImage, Package
from apps.catalogue.services import listing
from apps.core import site_settings
from apps.core.services import get_event_date, get_event_place, set_event_date

GALLERY_PAGE_SIZE = 24


def is_htmx(request):
    """True for requests made by HTMX, which want a partial template."""
    return request.headers.get("HX-Request") == "true"


def _rental_seo(category):
    if category is None:
        return (
            "Party rental catalogue",
            "Browse bounce houses, chairs, tables, backdrops, concession machines and "
            "a golf simulator for events across DFW. Pick a date to see what is free.",
        )
    return (
        f"{category.name} rentals in DFW",
        category.description
        or f"Rent {category.name.lower()} for your party or event in the DFW area.",
    )


def _retired_category(request, slug):
    """Send an old category address to its replacement, keeping the query string, or 404.

    Temporary on purpose: browsers remember a permanent redirect, which would keep hiding
    a category that comes back later.
    """
    url = listing.retired_category_url(slug)
    if url is None:
        raise Http404
    query = request.META.get("QUERY_STRING")
    return redirect(f"{url}?{query}" if query else url)


@require_GET
@vary_on_headers("HX-Request")
def catalogue(request, category_slug=None):
    """List rentals, optionally for one category, with availability for the chosen date."""
    category = None
    if category_slug:
        category = listing.categories_with_items().filter(slug=category_slug).first()
        if category is None:
            return _retired_category(request, category_slug)
    date_error = set_event_date(request, request.GET["date"]) if "date" in request.GET else ""
    event_date = get_event_date(request)
    sort = listing.clean_sort(request.GET.get("sort"))
    page = listing.catalogue_page(category, request.GET.get("page"), sort)
    title, description = _rental_seo(category)
    context = {
        "category": category,
        "sort": sort,
        "sorts": listing.SORTS,
        "sort_query": "" if sort == listing.POPULAR else f"&sort={sort}",
        "sort_suffix": "" if sort == listing.POPULAR else f"?sort={sort}",
        "categories": listing.categories_with_items(),
        "page": page,
        "event_date": event_date,
        "event_place": get_event_place(request),
        "date_error": date_error,
        "statuses": listing.item_statuses(page.object_list, event_date) if event_date else {},
        "meta_title": title,
        "meta_description": description,
    }
    if is_htmx(request):
        return render(request, "catalogue/_results.html", context)
    context["cart_subtotal"] = cart_subtotal(request)
    return render(request, "catalogue/list.html", context)


def _availability_context(request, item):
    """Work out the variant, quantity and availability message for the item page."""
    variants = list(item.variants.all())
    try:
        selected = next(v for v in variants if str(v.pk) == request.GET.get("variant"))
    except StopIteration:
        selected = variants[0] if variants else None
    try:
        quantity = max(1, min(int(request.GET.get("quantity", 1)), 999))
    except ValueError:
        quantity = 1
    date_error = ""
    if "date" in request.GET:
        date_error = set_event_date(request, request.GET["date"])
    event_date = get_event_date(request)
    status = None
    if selected is not None and event_date:
        status = listing.selected_status(selected, event_date, quantity)
    return {
        "item": item,
        "variants": variants,
        "selected": selected,
        "quantity": quantity,
        "event_date": event_date,
        "date_error": date_error,
        "status": status,
        "line_total": listing.line_total(selected, quantity),
        "ask_price_url": (
            listing.price_enquiry_url(item.name, selected.name, event_date)
            if selected is not None and not selected.unit_price
            else ""
        ),
    }


@require_GET
def item_detail(request, slug):
    """One rental with gallery, variant picker, live availability and related items."""
    item = get_object_or_404(listing.active_items(), slug=slug)
    context = _availability_context(request, item)
    cover = item.cover_image()
    context.update(
        {
            "related": listing.related_items(item),
            "meta_title": f"{item.name} rental in DFW",
            "meta_description": item.short_description
            or f"Rent a {item.name.lower()} for your event in the DFW area.",
            "meta_image": cover,
            "meta_type": "product",
            "show_photo_note": site_settings.get().show_photo_note,
        }
    )
    return render(request, "catalogue/item_detail.html", context)


@require_GET
def option_picker(request, slug):
    """HTMX partial: a compact option picker for adding a related item to the cart."""
    item = get_object_or_404(listing.active_items(), slug=slug)
    return render(
        request, "catalogue/_option_picker.html", {"item": item, "variants": item.variants.all()}
    )


@require_GET
def item_availability(request, slug):
    """HTMX partial: availability for the chosen variant, quantity and date."""
    item = get_object_or_404(listing.active_items(), slug=slug)
    return render(request, "catalogue/_availability.html", _availability_context(request, item))


@require_GET
def package_list(request):
    """All active packages."""
    packages = Package.objects.filter(is_active=True).prefetch_related("items__variant__item")
    return render(
        request,
        "catalogue/package_list.html",
        {
            "packages": packages,
            "meta_title": "Party rental packages",
            "meta_description": "Ready-made rental bundles for DFW parties, weddings and "
            "corporate events, so you can rent one package instead of piecing items together.",
        },
    )


@require_GET
def package_detail(request, slug):
    """One package and the items it includes."""
    package = get_object_or_404(
        Package.objects.filter(is_active=True).prefetch_related("items__variant__item"), slug=slug
    )
    lines = list(package.items.all())
    if not lines:
        raise Http404
    names = ", ".join(f"{line.quantity} x {line.variant.item.name}" for line in lines[:4])
    return render(
        request,
        "catalogue/package_detail.html",
        {
            "package": package,
            "lines": lines,
            "ask_price_url": (
                ""
                if package.package_price
                else listing.price_enquiry_url(
                    f"{package.name} package", event_date=get_event_date(request)
                )
            ),
            "meta_title": f"{package.name} package",
            "meta_description": f"{package.name}: {names}. Delivered and set up across DFW.",
        },
    )


@require_GET
def gallery(request):
    """Photos of our rentals, linked to their item pages."""
    photos = ItemImage.objects.filter(renditions_ready=True).select_related("item")
    page = Paginator(photos, GALLERY_PAGE_SIZE).get_page(request.GET.get("page"))
    return render(
        request,
        "catalogue/gallery.html",
        {
            "page": page,
            "meta_title": "Gallery",
            "meta_description": "Photos of our chairs, tables, bounce houses, backdrops and "
            "machines, ready for your DFW event.",
        },
    )
