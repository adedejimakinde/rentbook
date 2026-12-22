"""Demo data for showing the site in development.

Only seed_demo calls this module, except for seed_photos and seed_site_settings: they load the
real photos and contact links, and docs/DEPLOY.md runs them on a new production server.

Prices, stock, zones and packages are set to fixed values on every run. Demo bookings are
keyed by their ``@demo.example`` email, so a second run adds nothing and leaves them alone.
Rows are written directly, so no invoice, email or text is queued for the fake customers.
"""

from dataclasses import dataclass, field
from datetime import time, timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files import File
from django.db import transaction
from django.utils import timezone

from apps.bookings.models import (
    Booking,
    BookingItem,
    BookingPackage,
    DeliveryZone,
    EventType,
    Surface,
)
from apps.bookings.services.quote import sales_tax
from apps.catalogue.models import Category, Item, ItemVariant, Package, PackageItem
from apps.catalogue.services import content, images
from apps.catalogue.services.photo_import import import_photos, style_for
from apps.catalogue.services.seed import seed_catalogue
from apps.core import site_settings
from apps.core.models import SiteImage
from apps.dashboard import roles
from apps.payments.models import Payment

DEMO_EMAIL_DOMAIN = "demo.example"
DEMO_PASSWORD = "demo1234"  # noqa: S105
OWNER_USERNAME = "owner"
FOUNDER_NAME = "Joy Iyore"
INSTAGRAM_URL = "https://www.instagram.com/atglaceevents_rental/"
CREW_USERNAME = "crew"

# item slug -> (price per unit, caution fee per unit, {variant name: stock}).
# Placeholder DFW prices for the demo only; the owner sets real prices in the dashboard.
PRICING = {
    "titan-splash-water-slide": ("325", "100", {"Default": 2}),
    "royal-blue-castle-bounce-house": ("150", "50", {"Default": 3}),
    "jungle-rush-obstacle-course": ("295", "100", {"Default": 1}),
    "all-star-sports-challenge": ("275", "100", {"Default": 3}),
    "mechanical-bull": ("495", "150", {"Default": 1}),
    "golf-simulator": ("450", "150", {"Default": 1}),
    "toddler-soft-play": ("225", "75", {"Pink": 2, "White": 1}),
    "kids-chiavari-chair": (
        "4",
        "0",
        {"Blue": 24, "Pink": 60, "Purple": 24, "Red": 24, "Yellow": 24, "White": 24},
    ),
    "kids-table-chair-set": ("25", "0", {"Default": 12}),
    "chiavari-chair": ("6", "0", {"Gold": 120, "Silver": 60, "Black": 60}),
    "resin-chair": ("4", "0", {"White": 100, "Black": 60}),
    "folding-chair": ("2.50", "0", {"White": 100, "Black": 100}),
    "utility-chair": ("3", "0", {"Default": 50}),
    "round-table": ("12", "0", {"Default": 30}),
    "rectangle-table": ("10", "0", {"Default": 40}),
    "frame-tent": ("250", "0", {"Default": 8}),
    "royal-romance-heart-backdrop": (
        "250",
        "50",
        {"Red": 1, "White": 1, "Pink": 4, "Blue": 1, "Green": 1, "Purple": 1},
    ),
    "photo-booth-360": ("299", "100", {"Default": 2}),
    "cotton-candy-machine": ("65", "25", {"Default": 3}),
    "slushie-machine": ("95", "35", {"Default": 2}),
}

ZONES = [
    (
        "Dallas core",
        ["75201", "75202", "75204", "75205", "75206", "75207", "75208", "75214", "75219", "75225"],
        "35.00",
        "40.00",
    ),
    (
        "North DFW (Plano, Frisco, McKinney)",
        ["75023", "75024", "75074", "75075", "75034", "75035", "75069", "75070", "75013", "75080"],
        "65.00",
        "50.00",
    ),
    (
        "West DFW (Fort Worth, Arlington)",
        ["76102", "76107", "76109", "76116", "76010", "76011", "76012", "76013", "76015"],
        "95.00",
        "75.00",
    ),
]

# name, slug, price, [(item slug, variant name, quantity)]
PACKAGES = [
    (
        "Kids birthday bash",
        "kids-birthday-bash",
        "449.00",
        [
            ("royal-blue-castle-bounce-house", "Default", 1),
            ("kids-table-chair-set", "Default", 2),
            ("kids-chiavari-chair", "Pink", 12),
            ("all-star-sports-challenge", "Default", 1),
        ],
    ),
    (
        "Wedding reception starter",
        "wedding-reception-starter",
        "579.00",
        [
            ("round-table", "Default", 6),
            ("chiavari-chair", "Gold", 48),
            ("resin-chair", "White", 6),
            ("royal-romance-heart-backdrop", "Pink", 1),
        ],
    ),
    (
        "Carnival fun trio",
        "carnival-fun-trio",
        "389.00",
        [
            ("all-star-sports-challenge", "Default", 1),
            ("cotton-candy-machine", "Default", 1),
            ("slushie-machine", "Default", 1),
        ],
    ),
    (
        "Corporate fun day",
        "corporate-fun-day",
        "899.00",
        [
            ("golf-simulator", "Default", 1),
            ("frame-tent", "Default", 2),
            ("rectangle-table", "Default", 4),
            ("folding-chair", "Black", 20),
        ],
    ),
]

S = Booking.Status


@dataclass
class DemoBooking:
    """One demo booking: when, where, what it holds, and the money that has moved."""

    key: str
    name: str
    day: int
    status: str
    city: str
    zip_code: str
    address: str
    event_type: str
    lines: list
    zone: str
    delivery: tuple
    pickup: tuple
    notes: str = ""
    surface: str = Surface.GRASS
    packages: list = field(default_factory=list)
    paid: str = "none"  # none, deposit, full, balance_failed
    method: str = Payment.Method.CARD
    attention: bool = False
    override_note: str = ""
    organisation: bool = False


DEMO_BOOKINGS = [
    DemoBooking(
        "01",
        "Tasha Greene",
        0,
        S.RETURNED,
        "Dallas",
        "75206",
        "4210 Mockingbird Ln",
        EventType.BIRTHDAY,
        [("toddler-soft-play", "Pink", 1)],
        "Dallas core",
        (time(9, 0), time(11, 0)),
        (time(13, 0), None),
        "Gate code 4471. Park in the alley.",
        paid="full",
    ),  # fmt: skip
    DemoBooking(
        "02",
        "Grace Community Church",
        0,
        S.DELIVERED,
        "Plano",
        "75074",
        "900 W 15th St",
        EventType.CHURCH,
        [
            ("frame-tent", "Default", 4),
            ("rectangle-table", "Default", 10),
            ("folding-chair", "White", 80),
        ],
        "North DFW (Plano, Frisco, McKinney)",
        (time(8, 0), time(10, 0)),
        (time(17, 0), None),
        "Set up behind the fellowship hall. Ask for Pastor Dan.",
        paid="full",
        method=Payment.Method.ACH,
        organisation=True,
    ),  # fmt: skip
    DemoBooking(
        "03",
        "Marcus Bell",
        0,
        S.DELIVERED,
        "Dallas",
        "75208",
        "611 N Bishop Ave",
        EventType.CORPORATE,
        [],
        "Dallas core",
        (time(10, 0), time(12, 0)),
        (time(16, 0), None),
        "Balance was cash on arrival; not yet recorded.",
        surface=Surface.INDOOR,
        packages=[("corporate-fun-day", 1)],
        paid="deposit",
        attention=True,
        override_note="Delivered with balance outstanding; owner agreed to cash on the day.",
    ),  # fmt: skip
    DemoBooking(
        "04",
        "Priya Nair",
        2,
        S.PAID,
        "Frisco",
        "75034",
        "7201 Preston Rd",
        EventType.BIRTHDAY,
        [],
        "North DFW (Plano, Frisco, McKinney)",
        (time(9, 30), time(11, 30)),
        (time(15, 30), None),
        "Backyard with a side gate. Dog stays inside.",
        packages=[("kids-birthday-bash", 1)],
        paid="full",
    ),  # fmt: skip
    DemoBooking(
        "05",
        "Elena Ruiz",
        4,
        S.DEPOSIT_PAID,
        "Fort Worth",
        "76107",
        "2900 W 7th St",
        EventType.WEDDING,
        [("royal-romance-heart-backdrop", "Pink", 2), ("photo-booth-360", "Default", 1)],
        "West DFW (Fort Worth, Arlington)",
        (time(11, 0), time(14, 0)),
        (time(23, 0), None),
        "Venue loading dock is on the east side.",
        surface=Surface.CONCRETE,
        packages=[("wedding-reception-starter", 1)],
        paid="deposit",
        method=Payment.Method.ZELLE,
    ),  # fmt: skip
    DemoBooking(
        "06",
        "Jordan Hayes",
        5,
        S.HELD,
        "Dallas",
        "75204",
        "2515 McKinney Ave",
        EventType.BIRTHDAY,
        [
            ("royal-blue-castle-bounce-house", "Default", 1),
            ("all-star-sports-challenge", "Default", 1),
        ],
        "Dallas core",
        (time(10, 0), time(12, 0)),
        (time(16, 0), None),
        "Apartment courtyard.",
        surface=Surface.CONCRETE,
    ),  # fmt: skip
    DemoBooking(
        "07",
        "Lincoln Elementary PTA",
        7,
        S.PAID,
        "Arlington",
        "76010",
        "1400 Sherry St",
        EventType.SCHOOL,
        [
            ("titan-splash-water-slide", "Default", 1),
            ("jungle-rush-obstacle-course", "Default", 1),
            ("cotton-candy-machine", "Default", 1),
            ("photo-booth-360", "Default", 1),
        ],
        "West DFW (Fort Worth, Arlington)",
        (time(7, 30), time(9, 0)),
        (time(15, 30), None),
        "School field day. Check in at the front office.",
        paid="full",
        method=Payment.Method.CASHAPP,
        organisation=True,
    ),  # fmt: skip
    DemoBooking(
        "08",
        "Naomi Okafor",
        8,
        S.DEPOSIT_PAID,
        "McKinney",
        "75069",
        "1820 Virginia Pkwy",
        EventType.BIRTHDAY,
        [("toddler-soft-play", "Pink", 1), ("kids-table-chair-set", "Default", 3)],
        "North DFW (Plano, Frisco, McKinney)",
        (time(9, 0), time(11, 0)),
        (time(14, 0), None),
        "Please set up in the front yard, away from the pool.",
        paid="deposit",
    ),  # fmt: skip
    DemoBooking(
        "09",
        "Samir Patel",
        10,
        S.HELD,
        "Richardson",
        "75080",
        "310 W Arapaho Rd",
        EventType.CORPORATE,
        [("golf-simulator", "Default", 1), ("frame-tent", "Default", 2)],
        "North DFW (Plano, Frisco, McKinney)",
        (time(9, 0), time(11, 30)),
        (time(17, 30), None),
        "Loading dock behind the building.",
        surface=Surface.CONCRETE,
    ),  # fmt: skip
    DemoBooking(
        "10",
        "Hope Fellowship Church",
        12,
        S.DEPOSIT_PAID,
        "Dallas",
        "75214",
        "6300 E Mockingbird Ln",
        EventType.CHURCH,
        [
            ("frame-tent", "Default", 3),
            ("round-table", "Default", 12),
            ("folding-chair", "Black", 90),
            ("all-star-sports-challenge", "Default", 1),
            ("slushie-machine", "Default", 1),
        ],
        "Dallas core",
        (time(7, 0), time(9, 0)),
        (time(14, 0), None),
        "Church picnic on the east lawn.",
        paid="deposit",
        method=Payment.Method.BANK_DEPOSIT,
        organisation=True,
    ),  # fmt: skip
    DemoBooking(
        "11",
        "Amara and David Cole",
        14,
        S.PAID,
        "Dallas",
        "75205",
        "3300 Armstrong Ave",
        EventType.WEDDING,
        [
            ("chiavari-chair", "Silver", 40),
            ("round-table", "Default", 5),
            ("resin-chair", "White", 5),
            ("royal-romance-heart-backdrop", "Pink", 1),
        ],
        "Dallas core",
        (time(10, 0), time(13, 0)),
        (time(22, 30), None),
        "Garden ceremony. Venue coordinator will meet the crew.",
        paid="full",
    ),  # fmt: skip
    DemoBooking(
        "12",
        "Kevin Mallory",
        15,
        S.DEPOSIT_PAID,
        "Arlington",
        "76012",
        "2201 N Collins St",
        EventType.COMMUNITY,
        [("mechanical-bull", "Default", 1), ("slushie-machine", "Default", 1)],
        "West DFW (Fort Worth, Arlington)",
        (time(12, 0), time(14, 0)),
        (time(21, 0), None),
        "Block party. Machines need a dedicated outlet.",
        paid="balance_failed",
        attention=True,
    ),  # fmt: skip
    DemoBooking(
        "13",
        "Rachel Kim",
        17,
        S.HELD,
        "Plano",
        "75024",
        "5800 Legacy Dr",
        EventType.BIRTHDAY,
        [("titan-splash-water-slide", "Default", 1), ("cotton-candy-machine", "Default", 1)],
        "North DFW (Plano, Frisco, McKinney)",
        (time(10, 0), time(12, 0)),
        (time(17, 0), None),
        "Waiting on the deposit; hold ends soon.",
    ),  # fmt: skip
    DemoBooking(
        "14",
        "Oak Cliff Youth League",
        19,
        S.PAID,
        "Dallas",
        "75208",
        "1200 W Jefferson Blvd",
        EventType.COMMUNITY,
        [
            ("jungle-rush-obstacle-course", "Default", 1),
            ("royal-blue-castle-bounce-house", "Default", 2),
            ("photo-booth-360", "Default", 2),
        ],
        "Dallas core",
        (time(8, 0), time(10, 0)),
        (time(16, 0), None),
        "Season kickoff. Field behind the rec centre.",
        paid="full",
        organisation=True,
    ),  # fmt: skip
    DemoBooking(
        "15",
        "Diane Foster",
        20,
        S.DEPOSIT_PAID,
        "Fort Worth",
        "76109",
        "4801 Bryce Ave",
        EventType.OTHER,
        [
            ("kids-table-chair-set", "Default", 4),
            ("kids-chiavari-chair", "Pink", 24),
            ("all-star-sports-challenge", "Default", 1),
        ],
        "West DFW (Fort Worth, Arlington)",
        (time(11, 0), time(13, 0)),
        (time(18, 0), None),
        "Baby shower, indoors. Call on arrival.",
        surface=Surface.INDOOR,
        paid="deposit",
    ),  # fmt: skip
]


def _money(value):
    return Decimal(str(value)).quantize(Decimal("0.01"))


def seed_prices():
    """Price every seeded item and confirm its stock. Returns the number of variants set."""
    count = 0
    for item_slug, (price, caution, stock) in PRICING.items():
        item = Item.objects.get(slug=item_slug)
        item.base_price = _money(price)
        item.caution_fee = _money(caution)
        item.save(update_fields=["base_price", "caution_fee", "updated_at"])
        for variant_name, quantity in stock.items():
            ItemVariant.objects.filter(item=item, name=variant_name).update(
                stock_quantity=quantity, stock_confirmed=True, price_override=None
            )
            count += 1
    return count


def retire_old_items():
    """Hide items from an earlier demo catalogue that are not in items.md any more.

    They are switched off rather than deleted, so old demo bookings keep their lines.
    Returns how many were switched off.
    """
    return Item.objects.exclude(slug__in=PRICING).filter(is_active=True).update(is_active=False)


# Hero tab -> photo file from atglace-content/photos. Church & school stays empty.
HERO_PHOTOS = {
    SiteImage.Slot.HERO_BIRTHDAYS: ("toddler-soft-play-pink-1.jpg", "Pink toddler soft play set"),
    SiteImage.Slot.HERO_WEDDINGS: (
        "royal-romance-heart-backdrop-1.jpg",
        "Royal Romance floral heart backdrop",
    ),
    SiteImage.Slot.HERO_CELEBRATIONS: ("photo-booth-360-1.jpg", "360 photo booth"),
}


def _site_image(row, slot, path, alt_text):
    if SiteImage.objects.filter(slot=slot).exists() or not path.exists():
        return 0
    with images.processing_inline(), path.open("rb") as handle:
        photo = SiteImage.objects.create(
            settings=row, slot=slot, image=File(handle, name=path.name), alt_text=alt_text
        )
    images.process_image(photo)
    return 1


# Category slug -> imported item photo shown on its tile.
CATEGORY_PHOTOS = {
    "inflatables": "royal-blue-castle-bounce-house-1.jpg",
    "games-attractions": "mechanical-bull-1.jpg",
    "kids": "toddler-soft-play-pink-1.jpg",
    "tables": "round-table-1.jpg",
    "seating": "chiavari-chair-gold-1.jpg",
    "concessions": "cotton-candy-machine-1.jpg",
    "tents": "frame-tent-1.jpg",
    "backdrops-decor": "royal-romance-heart-backdrop-1.jpg",
}


def seed_category_photos(folder=None):
    """Give each category with no image its tile photo. Never replaces an owner's upload.

    Returns how many categories got a photo.
    """
    folder = folder or content.PHOTOS_DIR
    count = 0
    for category in Category.objects.filter(slug__in=CATEGORY_PHOTOS, image=""):
        path = folder / CATEGORY_PHOTOS[category.slug]
        if not path.exists():
            continue
        category.image_style = style_for(path)
        with images.processing_inline(), path.open("rb") as handle:
            category.image = File(handle, name=path.name)
            category.save()
        images.process_image(category)
        count += 1
    return count


def seed_photos():
    """Import the item photos, then set hero, founder and category photos where missing.

    Returns the number of item photos imported.
    """
    report = import_photos(content.PHOTOS_DIR)
    row = site_settings.get()
    for slot, (file_name, alt_text) in HERO_PHOTOS.items():
        _site_image(row, slot, content.PHOTOS_DIR / file_name, alt_text)
    _site_image(row, SiteImage.Slot.FOUNDER, content.FOUNDER_PHOTO, "Our founder")
    seed_category_photos()
    return len(report.imported)


def seed_site_settings():
    """Set the founder's name and the Instagram link, keeping any the owner has already set."""
    row = site_settings.get()
    changed = []
    if not row.founder_name:
        row.founder_name = FOUNDER_NAME
        changed.append("founder_name")
    if not row.instagram_url:
        row.instagram_url = INSTAGRAM_URL
        changed.append("instagram_url")
    if changed:
        row.save(update_fields=[*changed, "updated_at"])


def seed_zones():
    """Create or reset the three delivery zones."""
    for name, zips, delivery_fee, setup_fee in ZONES:
        DeliveryZone.objects.update_or_create(
            name=name,
            defaults={
                "zip_codes": zips,
                "delivery_fee": _money(delivery_fee),
                "setup_fee": _money(setup_fee),
                "is_active": True,
            },
        )
    return len(ZONES)


def seed_packages():
    """Create or reset the four packages and their contents."""
    for name, slug, price, contents in PACKAGES:
        package, _ = Package.objects.update_or_create(
            slug=slug, defaults={"name": name, "package_price": _money(price), "is_active": True}
        )
        keep = []
        for item_slug, variant_name, quantity in contents:
            variant = ItemVariant.objects.get(item__slug=item_slug, name=variant_name)
            line, _ = PackageItem.objects.update_or_create(
                package=package, variant=variant, defaults={"quantity": quantity}
            )
            keep.append(line.pk)
        package.items.exclude(pk__in=keep).delete()
    return len(PACKAGES)


def seed_users():
    """Create the Owner and Crew logins if missing. Returns how many were created."""
    user_model = get_user_model()
    created = 0
    for username, group_name, is_superuser in (
        (OWNER_USERNAME, roles.OWNER, False),
        (CREW_USERNAME, roles.CREW, False),
    ):
        user, was_created = user_model.objects.get_or_create(
            username=username,
            defaults={"email": f"{username}@{DEMO_EMAIL_DOMAIN}", "is_staff": True},
        )
        if was_created:
            user.set_password(DEMO_PASSWORD)
            user.save()
            created += 1
        user.is_staff = True
        user.is_superuser = is_superuser
        user.save(update_fields=["is_staff", "is_superuser"])
        user.groups.set([Group.objects.get(name=group_name)])
    return created


def _payment(booking, kind, amount, method, status, when, reference, staff):
    manual = method in Payment.MANUAL_METHODS
    Payment.objects.create(
        booking=booking,
        amount=amount,
        method=method,
        kind=kind,
        status=status,
        reference=reference,
        received_by=staff if manual else None,
        received_at=when if status == Payment.Status.SUCCEEDED else None,
        failure_reason=Payment.FailureReason.STRIPE_FAILED if status == "failed" else "",
    )


def _record_payments(booking, spec, staff, now):
    """Write the payments a booking's demo story calls for."""
    if spec.paid == "none":
        return
    total, deposit = booking.total, booking.deposit_amount
    method = spec.method
    ref = f"DEMO-{spec.key}"
    manual_ref = f"{method.upper()}-{spec.key}" if method in Payment.MANUAL_METHODS else ref
    if spec.paid == "full":
        _payment(
            booking,
            Payment.Kind.FULL,
            total,
            method,
            Payment.Status.SUCCEEDED,
            now - timedelta(days=3),
            manual_ref,
            staff,
        )
    else:
        _payment(
            booking,
            Payment.Kind.DEPOSIT,
            deposit,
            method,
            Payment.Status.SUCCEEDED,
            now - timedelta(days=2),
            manual_ref,
            staff,
        )
    if spec.paid == "balance_failed":
        _payment(
            booking,
            Payment.Kind.BALANCE,
            total - deposit,
            Payment.Method.CARD,
            Payment.Status.FAILED,
            now - timedelta(hours=6),
            f"{ref}-BAL",
            staff,
        )


def _create_lines(booking, spec):
    """Add the booking's loose items and packages at today's prices; return the subtotal."""
    quantities = {}
    prices = {}
    subtotal = Decimal("0.00")
    for item_slug, variant_name, quantity in spec.lines:
        variant = ItemVariant.objects.select_related("item").get(
            item__slug=item_slug, name=variant_name
        )
        quantities[variant.pk] = quantities.get(variant.pk, 0) + quantity
        prices[variant.pk] = variant.unit_price
        subtotal += variant.unit_price * quantity
    package_units = {}
    for slug, quantity in spec.packages:
        package = Package.objects.prefetch_related("items").get(slug=slug)
        BookingPackage.objects.create(
            booking=booking,
            package=package,
            name=package.name,
            quantity=quantity,
            unit_price=package.package_price,
        )
        subtotal += package.package_price * quantity
        for line in package.items.all():
            variant = line.variant
            quantities[variant.pk] = quantities.get(variant.pk, 0) + line.quantity * quantity
            prices[variant.pk] = variant.unit_price
            package_units[variant.pk] = package_units.get(variant.pk, 0) + line.quantity * quantity
    for variant_id, quantity in quantities.items():
        BookingItem.objects.create(
            booking=booking,
            variant_id=variant_id,
            quantity=quantity,
            unit_price=prices[variant_id],
            package_quantity=package_units.get(variant_id, 0),
        )
    return subtotal


def _create_booking(spec, today, now, staff):
    zone = DeliveryZone.objects.get(name=spec.zone)
    event_date = today + timedelta(days=spec.day)
    delivery_time, event_start = spec.delivery
    pickup_time, _ = spec.pickup
    booking = Booking.objects.create(
        customer_name=spec.name,
        email=f"booking{spec.key}@{DEMO_EMAIL_DOMAIN}",
        phone=f"469-555-01{spec.key}",
        event_date=event_date,
        delivery_address=f"{spec.address}, {spec.city}, TX {spec.zip_code}",
        city=spec.city,
        zip_code=spec.zip_code,
        status=spec.status,
        hold_expires_at=now + timedelta(hours=24) if spec.status == S.HELD else None,
        delivery_fee=zone.delivery_fee,
        setup_fee=zone.setup_fee,
        event_type=spec.event_type,
        surface=spec.surface,
        crew_notes=spec.notes,
        event_start_time=event_start,
        delivery_time=delivery_time,
        setup_by_time=event_start,
        pickup_date=event_date,
        pickup_time=pickup_time,
        payment_choice=spec.method if spec.method != Payment.Method.ACH else "stripe",
        payment_plan="full" if spec.paid == "full" else "deposit",
        terms_version=settings.TERMS_VERSION,
        terms_accepted_at=now - timedelta(days=4),
        needs_attention=spec.attention,
        delivery_override_note=spec.override_note,
        delivery_override_by=staff if spec.override_note else None,
        delivery_override_at=now if spec.override_note else None,
    )
    subtotal = _create_lines(booking, spec)
    booking.tax = _tax(subtotal, zone)
    booking.caution_fee = sum(
        (
            line.variant.item.caution_fee * line.quantity
            for line in booking.items.select_related("variant__item")
        ),
        Decimal("0.00"),
    )
    booking.save(update_fields=["tax", "caution_fee", "updated_at"])
    _record_payments(booking, spec, staff, now)
    return booking


def _tax(subtotal, zone):
    return sales_tax(subtotal, Decimal("0.00"), zone.delivery_fee, zone.setup_fee)


@transaction.atomic
def seed_demo(photos=True):
    """Seed everything the demo needs. Returns counts of what was set or created.

    With ``photos``, item photos from atglace-content/photos are imported (files
    imported before are skipped) and the hero and founder photos are set.
    """
    seed_catalogue()
    users_before = get_user_model().objects.count()
    result = {
        "retired": retire_old_items(),
        "photos": seed_photos() if photos else 0,
        "variants": seed_prices(),
        "zones": seed_zones(),
        "packages": seed_packages(),
        "users": 0,
        "bookings": 0,
    }
    seed_site_settings()
    seed_users()
    result["users"] = get_user_model().objects.count() - users_before
    staff = get_user_model().objects.get(username=OWNER_USERNAME)
    now = timezone.now()
    today = timezone.localdate()
    for spec in DEMO_BOOKINGS:
        if Booking.objects.filter(email=f"booking{spec.key}@{DEMO_EMAIL_DOMAIN}").exists():
            continue
        _create_booking(spec, today, now, staff)
        result["bookings"] += 1
    if result["bookings"]:
        from apps.bookings.services import sourcing

        sourcing.sync_needs(BookingItem.objects.values_list("variant_id", flat=True).distinct())
    return result
