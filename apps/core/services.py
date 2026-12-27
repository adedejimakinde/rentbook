"""Shared site services: the visitor's chosen event date and address, and contact email."""

import time
from datetime import date

from django.conf import settings
from django.core.cache import cache
from django.core.mail import EmailMessage

from apps.bookings.services import geocoding
from apps.bookings.services.availability import notice_problem
from apps.bookings.services.quote import zone_for_zip

EVENT_DATE_KEY = "event_date"
ZIP_KEY = "event_zip"
ADDRESS_KEY = "event_address"


def parse_date(text):
    """Parse a YYYY-MM-DD string from a date input, or return None."""
    try:
        return date.fromisoformat((text or "").strip())
    except ValueError:
        return None


def get_event_date(request):
    """The event date chosen earlier in this session, if it is still bookable."""
    chosen = parse_date(request.session.get(EVENT_DATE_KEY))
    if chosen is None or notice_problem(chosen):
        return None
    return chosen


def set_event_date(request, text):
    """Store the date from a form field in the session. Returns an error message or "".

    An empty value clears the stored date.
    """
    if not (text or "").strip():
        if EVENT_DATE_KEY in request.session:
            del request.session[EVENT_DATE_KEY]
        return ""
    chosen = parse_date(text)
    if chosen is None:
        return "Enter the event date as month, day and year."
    problem = notice_problem(chosen)
    if problem:
        return problem
    if request.session.get(EVENT_DATE_KEY) != chosen.isoformat():
        request.session[EVENT_DATE_KEY] = chosen.isoformat()
    return ""


def get_event_zip(request):
    """The delivery ZIP chosen earlier in this session, or ""."""
    return request.session.get(ZIP_KEY, "")


def get_event_address(request):
    """The delivery Address chosen earlier in this session, or None."""
    data = request.session.get(ADDRESS_KEY)
    return geocoding.Address.from_session(data) if isinstance(data, dict) else None


def get_event_place(request):
    """A short label for where the event is: the city, else "ZIP 75204", else ""."""
    address = get_event_address(request)
    if address and address.city:
        return address.city
    zip_code = get_event_zip(request)
    return f"ZIP {zip_code}" if zip_code else ""


def remember_address(request, address):
    """Store a checked delivery address and its ZIP for the rest of the visit."""
    request.session[ADDRESS_KEY] = address.to_session()
    request.session[ZIP_KEY] = address.zip_code


def set_event_address(request, address_text, zip_text=""):
    """Check a typed delivery address and remember it. Returns a geocoding.Resolution.

    When the lookup fails, ``needs_zip`` is set and the page asks for the ZIP; with
    ``zip_text`` filled in, the address is kept as typed with that ZIP.
    """
    current = get_event_address(request)
    text = geocoding.clean_text(address_text)
    if current and current.text == text and not (zip_text or "").strip():
        return geocoding.Resolution(address=current)
    resolution = geocoding.resolve(text, zip_text)
    if resolution.address is not None:
        remember_address(request, resolution.address)
    return resolution


def quick_check(request, date_text, address_text, zip_text=""):
    """Validate an event date and delivery address from the home page, remembering both.

    Returns a dict with ``event_date``, ``address``, ``zip_code``, ``zone`` (the
    DeliveryZone serving the ZIP, or None), ``needs_zip`` when the address lookup failed,
    and an error message for each part that failed.
    """
    date_error = set_event_date(request, date_text)
    if not (date_text or "").strip():
        date_error = "Choose your event date."
    resolution = set_event_address(request, address_text, zip_text)
    address = resolution.address
    zip_code = address.zip_code if address else ""
    return {
        "event_date": get_event_date(request) if not date_error else None,
        "date_error": date_error,
        "address_text": geocoding.clean_text(address_text),
        "address": address,
        "zip_code": zip_code,
        "address_error": resolution.error,
        "needs_zip": resolution.needs_zip,
        "zip_hint": (zip_text or "").strip() or resolution.zip_hint,
        "zone": zone_for_zip(zip_code) if zip_code else None,
    }


def contact_rate_limited(request, limit_per_hour):
    """Record a contact submission in the session; True when over the hourly limit."""
    now = time.time()
    recent = [t for t in request.session.get("contact_sent", []) if now - t < 3600]
    if len(recent) >= limit_per_hour:
        return True
    request.session["contact_sent"] = [*recent, now]
    return False


def send_contact_message(*, name, email, phone, event_date, message):
    """Email an enquiry from the contact form to the business, replying to the customer."""
    lines = [
        f"Name: {name}",
        f"Email: {email}",
        f"Phone: {phone or 'not given'}",
        f"Event date: {event_date or 'not given'}",
        "",
        message,
    ]
    EmailMessage(
        subject=f"Website enquiry from {name}",
        body="\n".join(lines),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[settings.BUSINESS_EMAIL],
        reply_to=[email],
    ).send()


SECTION_FLAGS_KEY = "site_section_flags"
SECTION_FLAGS_SECONDS = 300


def section_flags():
    """{"show_packages", "show_gallery"}: whether those sections have anything to show.

    Cached so the header and footer cost no queries on most requests; the
    catalogue signals clear the cache when packages or photos change.
    """
    flags = cache.get(SECTION_FLAGS_KEY)
    if flags is None:
        from apps.catalogue.models import ItemImage, Package

        flags = {
            "show_packages": Package.objects.filter(is_active=True, items__isnull=False).exists(),
            "show_gallery": ItemImage.objects.filter(renditions_ready=True).exists(),
        }
        cache.set(SECTION_FLAGS_KEY, flags, SECTION_FLAGS_SECONDS)
    return flags


def clear_section_flags():
    """Forget the cached section flags, so the next page recomputes them."""
    cache.delete(SECTION_FLAGS_KEY)


# Cities in the DFW delivery area, shown in the home strip and the footer.
SERVICE_CITIES = [
    "Dallas",
    "Fort Worth",
    "Plano",
    "Frisco",
    "Arlington",
    "Garland",
    "Irving",
    "Mesquite",
    "Forney",
    "Rockwall",
    "McKinney",
    "Grand Prairie",
]

# Events we set up, for the home page chips.
EVENT_TYPES = [
    "Birthdays",
    "Weddings",
    "Baby showers",
    "Graduations",
    "Church events",
    "School field days",
    "Corporate picnics",
    "Holiday parties",
]

# Home hero tabs. Each links to a category (the full catalogue when it does not exist) and
# shows the owner's photo for that tab from Site settings, or the purple placeholder.
EVENT_TABS = [
    {
        "key": "birthdays",
        "label": "Birthdays",
        "eyebrow": "Backyard birthdays",
        "title": "Big party. Zero hauling.",
        "text": "Bounce houses, water slides and soft play delivered, set up and picked up "
        "across DFW.",
        "cta": "Shop bounce houses",
        "category": "bounce-houses-inflatables",
        "slot": "hero_birthdays",
    },
    {
        "key": "weddings",
        "label": "Weddings",
        "eyebrow": "Weddings and receptions",
        "title": "Seat every guest beautifully.",
        "text": "Chiavari chairs, banquet tables, tents and floral backdrops, set up before "
        "you arrive.",
        "cta": "Shop chairs & tables",
        "category": "chairs-tables",
        "slot": "hero_weddings",
    },
    {
        "key": "church-school",
        "label": "Church & school",
        "eyebrow": "Church and school events",
        "title": "Fun days made easy.",
        "text": "Inflatables, games, tents, tables and chairs for fairs, field days and picnics.",
        "cta": "Shop chairs & tables",
        "category": "chairs-tables",
        "slot": "hero_church_school",
    },
    {
        "key": "celebrations",
        "label": "Celebrations",
        "eyebrow": "Graduations, showers and more",
        "title": "Make it a celebration.",
        "text": "A 360 photo booth, cotton candy and slushies, delivered ready to go.",
        "cta": "Shop add-ons",
        "category": "add-ons",
        "slot": "hero_celebrations",
    },
]


def site_image(slot):
    """The processed SiteImage for a slot, or None."""
    from apps.core.models import SiteImage

    return SiteImage.objects.filter(slot=slot, renditions_ready=True).first()


def hero_images():
    """{slot: SiteImage} for the hero tabs that have a processed photo. One query."""
    from apps.core.models import SiteImage

    slots = [tab["slot"] for tab in EVENT_TABS]
    return {
        image.slot: image
        for image in SiteImage.objects.filter(slot__in=slots, renditions_ready=True)
    }


def event_tabs(categories):
    """The hero tabs, each with its category link and its photo (or None)."""
    by_slug = {category.slug: category for category in categories}
    photos = hero_images()
    tabs = []
    for tab in EVENT_TABS:
        category = by_slug.get(tab["category"])
        tabs.append(
            {
                **tab,
                "url": category.get_absolute_url() if category else "",
                "image": photos.get(tab["slot"]),
                "image_name": tab["label"],
            }
        )
    return tabs


def active_team():
    """Active team members for the About page, in the owner's order."""
    from apps.core.models import TeamMember

    return list(TeamMember.objects.filter(is_active=True))


def published_reviews(limit=12):
    """Published customer reviews, newest first. Empty when staff have published none."""
    from apps.core.models import Review

    return list(Review.objects.filter(is_published=True)[:limit])


def client_ip(request):
    """The visitor's IP: the trusted proxy's header (CLIENT_IP_HEADER), or the connection's."""
    header = settings.CLIENT_IP_HEADER
    if header:
        value = request.headers.get(header, "").split(",")[0].strip()
        if value:
            return value
    return request.META.get("REMOTE_ADDR", "")
