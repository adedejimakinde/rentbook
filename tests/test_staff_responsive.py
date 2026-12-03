"""Browser checks for the staff screens: no sideways scrolling at 320px and 412px.

The dashboard, the crew schedule and the calendar are loaded as the owner and as crew with
very long names, addresses and notes. Needs the Python Playwright package and Chromium;
skipped with the reason shown where those are missing.
"""

import os
import re

import pytest
from django.urls import reverse

from apps.catalogue.models import Item

sync_api = pytest.importorskip("playwright.sync_api", reason="Python Playwright is not installed")

pytestmark = pytest.mark.django_db(transaction=True)

WIDTHS = (320, 412)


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


def open_page(browser, base, session, width):
    context = browser.new_context(viewport={"width": width, "height": 800})
    host = re.sub(r"^https?://", "", base).split(":")[0]
    context.add_cookies([{"name": "sessionid", "value": session, "domain": host, "path": "/"}])
    return context, context.new_page()


@pytest.mark.parametrize("width", WIDTHS)
def test_dashboard_and_crew_schedule_do_not_scroll_sideways(browser, staff_pages, width):
    base, owner_session, crew_session, today = staff_pages
    crew_path = reverse("dashboard:crew_day", args=[today.isoformat()])
    checks = [
        (owner_session, reverse("admin:index")),
        (owner_session, reverse("dashboard:calendar")),
        (owner_session, crew_path),
        (crew_session, crew_path),
        (owner_session, reverse("dashboard:photo_items")),
        (owner_session, reverse("dashboard:item_photos", args=[Item.objects.first().pk])),
    ]
    wide = []
    for session, path in checks:
        context, page = open_page(browser, base, session, width)
        response = page.goto(base + path, wait_until="load")
        assert response.status < 400, (path, response.status)
        scroll_width = page.evaluate("document.documentElement.scrollWidth")
        if scroll_width > width:
            wide.append((path, scroll_width))
        context.close()
    assert wide == [], f"Staff pages wider than {width}px: {wide}"


@pytest.mark.parametrize("width", WIDTHS)
def test_tap_targets_are_at_least_44px_on_the_dashboard(browser, staff_pages, width):
    base, owner_session, _, _ = staff_pages
    context, page = open_page(browser, base, owner_session, width)
    small = []
    for path in (
        reverse("admin:index"),
        reverse("dashboard:item_photos", args=[Item.objects.first().pk]),
    ):
        page.goto(base + path, wait_until="load")
        small += page.evaluate(SMALL_TARGETS_SCRIPT)
    context.close()
    allowed = [row for row in small if row[0] != "INPUT"]
    assert allowed == [], allowed
