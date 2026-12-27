"""Shared data for the browser audits: a public site mid-booking, and a busy staff day.

The Chromium responsive audits and the WebKit (iPhone Safari) audit load the same pages
with the same data, so these fixtures live here and are exposed through conftest.py.
"""

import hashlib
import secrets
from datetime import time, timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.files import File
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify

from apps.bookings.models import Booking, BookingRequest, SourcingNeed
from apps.bookings.services import links, sourcing
from apps.bookings.tests.factories import (
    BookingItemFactory,
    CategoryFactory,
    DeliveryZoneFactory,
    ItemFactory,
    ItemVariantFactory,
    PackageFactory,
    PackageItemFactory,
)
from apps.catalogue import tasks
from apps.catalogue.services import content
from apps.core import site_settings
from apps.core.models import Review, SiteImage, TeamMember
from apps.customers.models import SignInLink
from apps.dashboard import roles
from apps.dashboard.tests.conftest import make_booking

LONG_NAME = "Maximiliana Alexandrina Featherstonehaugh-Worthington-Smythe the Third"
LONG_EMAIL = (
    "maximiliana.alexandrina.featherstonehaugh.worthington@"
    "extraordinarily-long-event-planning-company-domain.example.com"
)
LONG_STREET = "12345 Extraordinarily Long Boulevard Northwest, Building C, Suite 4500, Gate 7"
ZIP = "75204"
INSTAGRAM_URL = "https://www.instagram.com/atglace.events"
S = Booking.Status


def founder_and_instagram(settings, tmp_path):
    """The real founder photo, processed and served, her name, and an Instagram link."""
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.ROOT_URLCONF = "tests.media_urls"
    row = site_settings.get()
    row.founder_name = "Joy Iyore"
    row.instagram_url = INSTAGRAM_URL
    row.save()
    with content.FOUNDER_PHOTO.open("rb") as handle:
        photo = SiteImage.objects.create(
            settings=row,
            slot=SiteImage.Slot.FOUNDER,
            image=File(handle, name="founder.jpg"),
            alt_text="Joy Iyore",
        )
    tasks.process_image(photo._meta.label_lower, photo.pk)


@pytest.fixture
def site(live_server, settings, tmp_path):
    """A small catalogue, a zone, a review, a cart and a booking with very long details.

    The About page has the founder photo and name, and the footer and home page an
    Instagram link. Returns the live server URL, the session cookie of a visitor half-way
    through booking, and every public path to check.
    """
    founder_and_instagram(settings, tmp_path)
    settings.STRIPE_SECRET_KEY = "sk_test_responsive"  # noqa: S105
    settings.ZELLE_RECIPIENT = "pay@example.com"
    settings.ZELLE_NAME = "Atglace Events"
    category = CategoryFactory(
        name="Bounce Houses & Inflatables", slug="bounce-houses-inflatables", sort_order=1
    )
    # The other real categories, so their names are measured in the chips and home tiles.
    for order, name in enumerate(
        ("Chairs & Tables", "Tents", "Decorations & Backdrops", "Add-ons"), start=2
    ):
        other = CategoryFactory(name=name, slug=slugify(name), sort_order=order)
        ItemVariantFactory(item=ItemFactory(category=other, name=f"{name} rental"))
    items = []
    for number in range(6):
        item = ItemFactory(
            category=category,
            name=f"Extra large combo bounce house with slide number {number}",
            slug=f"bounce-{number}",
            short_description="Bounce area plus a slide in one unit, for mixed-age parties.",
            base_price=Decimal("1234.50"),
            caution_fee=Decimal("50.00"),
            is_featured=True,
        )
        items.append(ItemVariantFactory(item=item, stock_quantity=10))
    # Options, so the "Goes well with" shelf shows the option picker button too.
    ItemVariantFactory(
        item=items[1].item, name="Extraordinarily long colour name", stock_quantity=5
    )
    TeamMember.objects.create(name=LONG_NAME, role="Events manager and crew lead", sort_order=1)
    package = PackageFactory(name="Backyard birthday mega package", package_price=Decimal("499"))
    PackageItemFactory(package=package, variant=items[0], quantity=1)
    DeliveryZoneFactory(name="Dallas core", zip_codes=[ZIP], delivery_fee=Decimal("45.00"))
    Review.objects.create(
        customer_name=LONG_NAME,
        city="Grand Prairie",
        text="They delivered early, set everything up and the kids loved it. " * 3,
        rating=5,
        review_date=timezone.localdate(),
        is_published=True,
    )

    event_date = timezone.localdate() + timedelta(days=45)
    visitor = Client()
    steps = {
        "event": {
            "event_date": event_date.isoformat(),
            "start_time": "14:00",
            "setup_by_time": "12:30",
            "event_type": "birthday",
        },
        "delivery": {
            "address": f"{LONG_STREET}, Grand Prairie, TX {ZIP}",
            "surface": "grass",
            "crew_notes": "Please call when you are ten minutes away. " * 4,
        },
        "contact": {"name": LONG_NAME, "email": LONG_EMAIL, "phone": "469-555-0100"},
    }

    def fill_cart_and_steps():
        for kind, pk, quantity in (("variant", items[0].pk, 2), ("package", package.pk, 1)):
            visitor.post(
                reverse("bookings:cart_add"), {"kind": kind, "id": pk, "quantity": quantity}
            )
        visitor.post(
            reverse("bookings:cart_details"),
            {"date": event_date.isoformat(), "address": f"{LONG_STREET}, Grand Prairie, TX {ZIP}"},
        )
        for step, data in steps.items():
            response = visitor.post(reverse("bookings:step", args=[step]), data)
            assert response.status_code == 302, (step, response.content.decode()[:500])

    # Book once with Zelle (a held booking with long details), then fill the cart again
    # so the cart and booking steps have something to show.
    fill_cart_and_steps()
    booked = visitor.post(
        reverse("bookings:step", args=["review"]),
        {"accept_terms": "on", "plan": "deposit", "choice": "zelle"},
    )
    assert booked.status_code == 302, booked.content.decode()[:500]
    manual_path = booked["Location"]
    booking = Booking.objects.latest("pk")
    fill_cart_and_steps()

    paths = [
        "/",
        "/rentals/",
        category.get_absolute_url(),
        items[0].item.get_absolute_url(),
        "/packages/",
        package.get_absolute_url(),
        "/gallery/",
        "/about/",
        "/faq/",
        "/contact/",
        "/links/",
        "/rental-terms/",
        "/privacy/",
        "/cart/",
        "/book/event/",
        "/book/delivery/",
        "/book/contact/",
        "/book/review/",
        manual_path,
        reverse("bookings:status", args=[links.make_token(booking, links.STATUS)]),
        reverse("payments:success", args=[links.make_token(booking, links.SUCCESS)]),
    ]
    booking.status = Booking.Status.DEPOSIT_PAID
    booking.save(update_fields=["status"])
    BookingRequest.objects.create(
        booking=booking,
        kind=BookingRequest.Kind.CHANGE,
        message="Could the crew arrive an hour earlier? " * 3,
        status=BookingRequest.Status.APPROVED,
        reply="Yes, we will be there at 7:30 am. " * 2,
    )
    # My bookings: sign the visitor in with a one-time link, and keep one unused link
    # so its Continue page can be audited too.
    sign_in_path = reverse("customers:link", args=[sign_in_token(LONG_EMAIL)])
    continue_path = reverse("customers:link", args=[sign_in_token(LONG_EMAIL)])
    assert visitor.post(sign_in_path).status_code == 302
    my_bookings = [
        reverse("customers:sign_in"),
        reverse("customers:sent"),
        continue_path,
        reverse("customers:home"),
        reverse("customers:detail", args=[booking.pk]),
    ]
    # The payment pages stay last: the iPhone audit picks them out by position.
    paths[-3:-3] = my_bookings
    paths.append(reverse("payments:balance", args=[links.make_token(booking, links.BALANCE)]))
    return live_server.url, visitor.cookies["sessionid"].value, paths


def sign_in_token(email):
    """A fresh one-time sign-in link token for email, as the sign-in job would make."""
    token = secrets.token_urlsafe(32)
    SignInLink.objects.create(
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        channel=SignInLink.Channel.EMAIL,
        identifier=email.lower(),
        expires_at=timezone.now() + timedelta(minutes=30),
    )
    return token


def session_for(user):
    client = Client()
    client.force_login(user)
    return client.cookies["sessionid"].value


@pytest.fixture
def staff_pages(live_server):
    """Owner and crew sessions, and a busy day full of long details."""
    user_model = get_user_model()
    owner = user_model.objects.create_superuser("amara", "a@example.com", "pw")
    crew = user_model.objects.create_user("tunde", password="pw", is_staff=True)  # noqa: S106
    group, _ = Group.objects.get_or_create(name=roles.CREW)
    group.permissions.set(
        Permission.objects.filter(
            content_type__app_label__in=[app for app, _ in roles.CREW_PERMISSIONS],
            codename__in=[code for _, code in roles.CREW_PERMISSIONS],
        )
    )
    crew.groups.add(group)
    today = timezone.localdate()
    for number in range(6):
        booking = make_booking(
            S.DEPOSIT_PAID if number % 2 else S.PAID,
            today,
            total="1234.50",
            paid="200.00",
            caution_fee="75.00",
            customer_name=LONG_NAME,
            email="maximiliana.alexandrina.featherstonehaugh@extraordinarily-long.example.com",
            phone="469-555-0142",
            delivery_address=f"{LONG_STREET}\nGrand Prairie, TX 75050",
            crew_notes="Please call when you are ten minutes away. " * 4,
            surface="grass",
            setup_by_time=time(10, 0),
            delivery_time=time(8, 30),
            pickup_date=today + timedelta(days=1),
            needs_attention=number == 0,
        )
        if number == 1:
            BookingRequest.objects.create(
                booking=booking,
                kind=BookingRequest.Kind.CANCEL,
                message="Our venue has flooded and we need to cancel the whole party. " * 3,
            )
        popcorn = ItemVariantFactory(
            item=ItemFactory(name="Extra large popcorn machine " * 2, needs_power=True)
        )
        BookingItemFactory(booking=booking, variant=popcorn, quantity=2)
        if number < 3:
            add_sourced_line(booking, number)
    return live_server.url, session_for(owner), session_for(crew), today


SOURCED_STEPS = (
    [],
    [SourcingNeed.Status.ARRANGED],
    [SourcingNeed.Status.ARRANGED, SourcingNeed.Status.RECEIVED],
)


def add_sourced_line(booking, number):
    """A line she owns none of, so it is sourced; later bookings' needs are further along."""
    chairs = ItemVariantFactory(
        item=ItemFactory(name="White resin folding chair with padded seat"),
        name="Garden ceremony",
        stock_quantity=0,
    )
    BookingItemFactory(booking=booking, variant=chairs, quantity=120)
    sourcing.sync_needs([chairs.pk])
    need = booking.sourcing_needs.get()
    for status in SOURCED_STEPS[number]:
        sourcing.update_need(
            need.pk,
            status=status,
            vendor_name="Dallas Party and Tent Rental Supply Company of North Texas",
            vendor_phone="(214) 555-0199",
            cost=Decimal("1234.50"),
            notes="Pick up at the loading dock behind the warehouse, ask for Jordan. " * 2,
        )
