"""Site-level views."""

from datetime import date

from django.conf import settings
from django.contrib import messages
from django.db import connection
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.templatetags.static import static
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.bookings.services import payment_terms
from apps.catalogue.services import listing
from apps.core import services, site_settings
from apps.core.forms import ContactForm
from apps.core.models import SiteImage

CONTACT_LIMIT_PER_HOUR = 5

FAQS = [
    (
        "Do you deliver and set up?",
        "Yes. We deliver, set up and pick up across DFW. Delivery and setup fees depend on your "
        "address, so enter it in the quick check on the home page to see whether we serve it.",
    ),
    (
        "How far ahead should I place my booking?",
        "We need at least {notice} hours' notice before the event day. Weekends in spring and "
        "fall go first, so check out as soon as you have a date.",
    ),
    (
        "How do I pay?",
        "Pay a {deposit} deposit to hold your date, or pay in full. Cards and bank transfers "
        "(ACH) go through Stripe. You can also pay by Zelle, Cash App or bank deposit, and we "
        "mark it received once it arrives. An invoice is sent automatically.",
    ),
    (
        "What do bounce houses and machines need at my venue?",
        "Inflatables need a flat area with room around them. Bounce houses, popcorn machines and "
        "cotton candy machines need electricity. If there is no outlet near your setup area, add "
        "a generator and we will bring it with the rest.",
    ),
    (
        "What if it rains or the wind picks up?",
        "Inflatables should not be used in rain or strong wind, so we may have to pause or stop "
        "one for safety on the day. Call or WhatsApp us as soon as the forecast turns and we "
        "will talk through your options.",
    ),
    (
        "Is there a deposit on the equipment itself?",
        "Some items carry a refundable caution deposit. It is shown in your quote before you pay "
        "and is returned after pickup once the equipment comes back in good condition.",
    ),
    (
        "Do you work with churches, schools and companies?",
        "Yes. We supply church events, school fun days, corporate parties and weddings, as well "
        "as backyard birthdays. For a large event, message us on WhatsApp with the date and the "
        "headcount and we will help you work out quantities.",
    ),
    (
        "Which areas do you serve?",
        "We serve the DFW area. Use the address check on the home page, or call us if your area "
        "is not listed. We may still be able to help.",
    ),
]


def _page(request, template, title, description, **extra):
    return render(
        request, template, {"meta_title": title, "meta_description": description, **extra}
    )


@require_GET
def home(request):
    """Render the home page."""
    featured = listing.featured_items()
    categories = list(listing.categories_with_items())
    event_date = services.get_event_date(request)
    return _page(
        request,
        "core/home.html",
        "Party rentals across DFW",
        "Bounce houses, chairs, tables, linen, backdrops, concession machines and a golf "
        "simulator, delivered and set up across the Dallas-Fort Worth area.",
        categories=categories,
        event_tabs=services.event_tabs(categories),
        event_types=services.EVENT_TYPES,
        reviews=services.published_reviews(),
        featured=featured,
        statuses=listing.item_statuses(featured, event_date) if event_date and featured else {},
        event_date=event_date,
        event_address=services.get_event_address(request),
    )


@require_POST
def quick_check(request):
    """Check a date and address, remember them for the session, and report delivery coverage."""
    result = services.quick_check(
        request,
        request.POST.get("date"),
        request.POST.get("address"),
        request.POST.get("zip", ""),
    )
    htmx = request.headers.get("HX-Request") == "true"
    template = "core/_quick_check_result.html" if htmx else "core/quick_check.html"
    return _page(
        request,
        template,
        "Check prices for your date" if site_settings.hide_stock() else "Check availability",
        "Check your event date and delivery address for a DFW party rental.",
        result=result,
        htmx=htmx,
    )


@require_GET
def about(request):
    row = site_settings.get()
    return _page(
        request,
        "core/about.html",
        "About us",
        "Atglace is a one-stop event rental business in Dallas-Fort Worth: inflatables, soft "
        "play, games, tables, chairs, tents, backdrops, photo booths and treat machines.",
        founder_name=row.founder_name,
        founder_photo=services.site_image(SiteImage.Slot.FOUNDER),
        team=services.active_team(),
    )


@require_GET
def faq(request):
    deposit = payment_terms.deposit_label()
    faqs = [
        (
            question,
            answer.format(notice=settings.MIN_NOTICE_HOURS, deposit=deposit),
        )
        for question, answer in FAQS
    ]
    return _page(
        request,
        "core/faq.html",
        "FAQs",
        "Answers about delivery, setup, deposits, payment, power and weather for party rentals "
        "in the Dallas-Fort Worth area.",
        faqs=faqs,
    )


@require_http_methods(["GET", "POST"])
def contact(request):
    """Show the enquiry form and email it to the business."""
    form = ContactForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if form.cleaned_data["website"]:
            return redirect("core:contact")
        if services.contact_rate_limited(request, CONTACT_LIMIT_PER_HOUR):
            form.add_error(None, "You have sent a lot of messages. Please call us instead.")
        else:
            data = form.cleaned_data
            services.send_contact_message(
                name=data["name"],
                email=data["email"],
                phone=data["phone"],
                event_date=data["event_date"],
                message=data["message"],
            )
            messages.success(request, "Thanks, we have your message and will reply soon.")
            return redirect("core:contact")
    return _page(
        request,
        "core/contact.html",
        "Contact us",
        "Message Atglace Event Rental about your DFW party rental, or call or WhatsApp us "
        "for a quick answer on dates and delivery.",
        form=form,
    )


TERMS_SECTIONS = [
    ("cancellation", "Cancellation and changes"),
    ("weather", "Weather"),
    ("damage", "Damage, loss and the caution deposit"),
    ("setup", "Setup requirements"),
]


@require_GET
def terms(request):
    """Rental terms customers accept at checkout. TERMS_VERSION names this version."""
    return _page(
        request,
        "core/terms.html",
        "Rental terms",
        "The rental terms for bookings with Atglace Event Rental: cancellation, weather, "
        "damage and setup requirements.",
        sections=TERMS_SECTIONS,
        terms_version=settings.TERMS_VERSION,
    )


PRIVACY_UPDATED = date(2026, 12, 18)


@require_GET
def privacy(request):
    """How we collect and use customer information."""
    return _page(
        request,
        "core/privacy.html",
        "Privacy policy",
        "How Atglace Event Rental collects, uses and protects your information when you "
        "browse, check out and pay.",
        updated=PRIVACY_UPDATED,
    )


@require_GET
def links(request):
    """Link-in-bio page with big buttons for social profiles."""
    return _page(
        request,
        "core/links.html",
        "Links",
        "Shop party rentals, browse our catalogue, chat on WhatsApp or call Atglace Events & "
        "Rentals in DFW.",
    )


@require_GET
def manifest(request):
    """Web app manifest listing the site icons."""
    data = {
        "name": settings.BUSINESS_NAME,
        "short_name": "Atglace",
        "start_url": "/",
        "display": "browser",
        "theme_color": "#6A0DAD",
        "background_color": "#FFFFFF",
        "icons": [
            {"src": static("brand/icon-192.png"), "sizes": "192x192", "type": "image/png"},
            {"src": static("brand/icon-512.png"), "sizes": "512x512", "type": "image/png"},
        ],
    }
    return JsonResponse(data, content_type="application/manifest+json")


@require_GET
def robots(request):
    """robots.txt pointing crawlers at the sitemap and away from private paths."""
    lines = [
        "User-agent: *",
        "Disallow: /payments/",
        "Disallow: /cart/",
        "Disallow: /book/",
        "Disallow: /booking/",
        "Disallow: /health/",
        "Disallow: /check/",
        f"Sitemap: {settings.SITE_URL}/sitemap.xml",
        "",
    ]
    return HttpResponse("\n".join(lines), content_type="text/plain")


@never_cache
@require_GET
def health(request):
    """Report liveness and database connectivity for load balancers and uptime checks."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except Exception:
        return JsonResponse({"status": "error", "database": "down"}, status=503)
    return JsonResponse({"status": "ok", "database": "up"})
