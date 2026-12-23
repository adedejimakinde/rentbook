"""Browser checks for the staff screens at phone widths (320, 360, 390, 412 and 430px).

Every staff screen (Today, Bookings, a booking's sections, Calendar, Items, More and its
sub-pages) is loaded as the owner, and the screens crew can open as crew, with very long
names, addresses and notes. They must not scroll sideways, tap targets must be at
least 44px, and text must be 12px or larger with WCAG AA contrast (``tests/text_audit.py``).
Needs the Python Playwright package and Chromium; skipped with the reason shown where those
are missing.
"""

import os
import re

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from apps.bookings.models import Booking
from apps.catalogue.models import Item
from apps.dashboard.services import booking_detail
from tests.text_audit import audit_text

sync_api = pytest.importorskip("playwright.sync_api", reason="Python Playwright is not installed")

pytestmark = pytest.mark.django_db(transaction=True)

WIDTHS = (320, 360, 390, 412, 430)
# Text is also checked on a tablet and a desktop.
TEXT_WIDTHS = (*WIDTHS, 768, 1280)


@pytest.fixture(scope="module")
def browser():
    os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"
    with sync_api.sync_playwright() as playwright:
        try:
            chromium = playwright.chromium.launch(args=["--disable-dev-shm-usage"])
        except sync_api.Error as error:  # pragma: no cover - depends on the machine
            pytest.skip(f"Chromium is not available: {error}")
        yield chromium
        chromium.close()


SMALL_TARGETS_SCRIPT = """() => [...document.querySelectorAll('a[href], button')]
  .filter(el => el.offsetParent !== null || getComputedStyle(el).position === 'fixed')
  .map(el => {
    const box = el.getBoundingClientRect();
    return [el.tagName, el.textContent.trim().slice(0, 30), Math.round(box.width),
            Math.round(box.height)];
  })
  .filter(([, , width, height]) => height < 44 && height > 0)"""


def open_page(browser, base, session, width, **options):
    context = browser.new_context(viewport={"width": width, "height": 800}, **options)
    host = re.sub(r"^https?://", "", base).split(":")[0]
    context.add_cookies([{"name": "sessionid", "value": session, "domain": host, "path": "/"}])
    return context, context.new_page()


MORE_PAGES = (
    "more",
    "settings_site",
    "settings_payment_plan",
    "delivery_areas",
    "promo_codes",
    "packages",
    "home_photos",
    "about_team",
    "contacts",
    "messages",
    "people",
    "money",
    "help",
)


def owner_paths(today):
    """Every staff screen the owner opens, sections and views included."""
    booking = reverse("dashboard:booking", args=[Booking.objects.first().pk])
    return [
        reverse("admin:index"),
        reverse("dashboard:bookings"),
        reverse("dashboard:bookings") + "?filter=attention",
        reverse("dashboard:bookings") + "?q=nobody",
        *(f"{booking}?section={section}" for section in booking_detail.SECTIONS),
        reverse("dashboard:calendar"),
        reverse("dashboard:calendar") + "?view=week",
        reverse("dashboard:crew_day", args=[today.isoformat()]),
        reverse("dashboard:items"),
        reverse("dashboard:item", args=[Item.objects.first().pk]),
        reverse("dashboard:categories"),
        reverse("dashboard:sourcing"),
        reverse("dashboard:sourcing") + "?filter=arranged",
        reverse("dashboard:sourcing") + "?filter=received",
        reverse("dashboard:sourcing") + "?filter=returned",
        *(reverse(f"dashboard:{name}") for name in MORE_PAGES),
    ]


def crew_paths(today):
    """The screens crew can open."""
    booking = reverse("dashboard:booking", args=[Booking.objects.first().pk])
    return [
        reverse("dashboard:crew"),
        reverse("dashboard:crew_day", args=[today.isoformat()]),
        reverse("dashboard:bookings"),
        booking,
        f"{booking}?section=delivery",
        reverse("dashboard:more"),
        reverse("dashboard:help"),
    ]


def staff_checks(owner_session, crew_session, today):
    """(session, path) for every staff screen."""
    return [(owner_session, path) for path in owner_paths(today)] + [
        (crew_session, path) for path in crew_paths(today)
    ]


@pytest.mark.parametrize("width", WIDTHS)
def test_dashboard_and_crew_schedule_do_not_scroll_sideways(browser, staff_pages, width):
    base, owner_session, crew_session, today = staff_pages
    wide = []
    for session, path in staff_checks(owner_session, crew_session, today):
        context, page = open_page(browser, base, session, width)
        response = page.goto(base + path, wait_until="load")
        assert response.status < 400, (path, response.status)
        scroll_width = page.evaluate("document.documentElement.scrollWidth")
        if scroll_width > width:
            wide.append((path, scroll_width))
        context.close()
    assert wide == [], f"Staff pages wider than {width}px: {wide}"


@pytest.mark.parametrize("width", WIDTHS)
def test_tap_targets_are_at_least_44px_on_every_staff_screen(browser, staff_pages, width):
    base, owner_session, crew_session, today = staff_pages
    small = []
    for session, paths in ((owner_session, owner_paths(today)), (crew_session, crew_paths(today))):
        context, page = open_page(browser, base, session, width)
        for path in paths:
            page.goto(base + path, wait_until="load")
            small += [[path, *row] for row in page.evaluate(SMALL_TARGETS_SCRIPT)]
        context.close()
    allowed = [row for row in small if row[1] != "INPUT"]
    assert allowed == [], allowed


@pytest.mark.parametrize("width", TEXT_WIDTHS)
def test_staff_text_is_at_least_12px_and_meets_aa_contrast(browser, staff_pages, width):
    base, owner_session, crew_session, today = staff_pages
    small, low = {}, {}
    for session, path in staff_checks(owner_session, crew_session, today):
        context, page = open_page(browser, base, session, width, reduced_motion="reduce")
        response = page.goto(base + path, wait_until="load")
        assert response.status < 400, (path, response.status)
        too_small, low_contrast = audit_text(page)
        if too_small:
            small[path] = too_small
        if low_contrast:
            low[path] = low_contrast
        context.close()
    assert small == {}, f"Text under 12px at {width}px: {small}"
    assert low == {}, f"Text under WCAG AA contrast at {width}px (text, ratio, needed): {low}"


@pytest.mark.parametrize("width", (320, 390, 1280))
def test_a_person_can_be_given_a_role_and_saved_by_hand(browser, staff_pages, width):
    """Tick a group and tap Save, as the owner does; the tab bar must not cover the button."""
    base, owner_session, _, _ = staff_pages
    context, page = open_page(browser, base, owner_session, width)
    page.goto(base + reverse("admin:auth_user_add"), wait_until="load")
    page.fill("[name=username]", "Joy")
    page.get_by_label("Crew", exact=True).check()
    page.fill("[name=password1]", "sunny-tent-4821")
    page.fill("[name=password2]", "sunny-tent-4821")
    page.click("[name=_save]", timeout=5000)
    page.wait_for_url("**/change/")
    joy = get_user_model().objects.get(username="joy")
    assert [group.name for group in joy.groups.all()] == ["Crew"]
    assert joy.is_staff
    assert page.get_by_label("Crew", exact=True).is_checked()

    page.get_by_label("Crew", exact=True).uncheck()
    page.click("[name=_save]", timeout=5000)
    page.wait_for_url("**/user/")
    assert not joy.groups.exists()
    context.close()


@pytest.mark.parametrize("width", (320, 390, 1280))
def test_the_no_access_page_fits_and_reads_well(browser, staff_pages, width):
    base, _, crew_session, _ = staff_pages
    context, page = open_page(browser, base, crew_session, width)
    page.goto(base + reverse("dashboard:items"), wait_until="load")
    assert page.get_by_role("heading", name="You don't have access to this page").is_visible()
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    if width < 768:
        assert page.evaluate(SMALL_TARGETS_SCRIPT) == []
    assert audit_text(page) == ([], [])
    context.close()
