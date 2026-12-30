"""The staff Actions menu on phones, in Chromium and WebKit (320, 375, 390 and 430px).

On a phone the menu on a booking page is a bottom sheet over the whole screen, tab bar
included. Its first item, Refund a payment and its last item must each scroll into view with
nothing on top of them and open their page when tapped, and the dimmed background must cover
the rest of the screen and close the menu. From tablets up it stays a dropdown under its button.
Needs the Python Playwright package and each browser; skipped with the reason shown where
those are missing.
"""

import os

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from apps.bookings.models import Booking
from apps.dashboard.tests.conftest import make_booking
from tests.browser_data import session_for

sync_api = pytest.importorskip("playwright.sync_api", reason="Python Playwright is not installed")

pytestmark = pytest.mark.django_db(transaction=True)

WIDTHS = (320, 375, 390, 430)
HEIGHT = 667
TAP_TIMEOUT = 3000


@pytest.fixture(scope="module", params=("chromium", "webkit"))
def browser(request):
    os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"
    with sync_api.sync_playwright() as playwright:
        try:
            launched = getattr(playwright, request.param).launch()
        except sync_api.Error as error:  # pragma: no cover - depends on the machine
            pytest.skip(f"{request.param} is not available: {error}")
        yield launched
        launched.close()


@pytest.fixture
def open_menu(browser, live_server):
    """Open the Actions menu of a fully paid booking, as the owner, at a given width."""
    owner = get_user_model().objects.create_superuser("amara", "a@example.com", "pw")
    booking = make_booking(Booking.Status.PAID, total="500.00", crew_notes="Ring the bell. " * 80)
    url = live_server.url + reverse("dashboard:booking", args=[booking.pk])
    cookie = {"name": "sessionid", "value": session_for(owner), "url": live_server.url}
    contexts = []

    def _open(width, height=HEIGHT, touch=True):
        context = browser.new_context(
            viewport={"width": width, "height": height}, has_touch=touch, reduced_motion="reduce"
        )
        contexts.append(context)
        context.add_cookies([cookie])
        page = context.new_page()
        page.goto(url, wait_until="load")
        page.locator(".app-menu > summary").click()
        assert page.locator(".app-menu-panel").is_visible()
        return page

    yield _open
    for context in contexts:
        context.close()


# What is wrong with where an element is drawn: off the screen, or under something else at its
# centre or near a corner.
COVERED_SCRIPT = """el => {
  const box = el.getBoundingClientRect();
  const problems = [];
  if (box.top < -0.5 || box.left < -0.5 || box.bottom > innerHeight + 0.5
      || box.right > innerWidth + 0.5) {
    problems.push(`off the screen: top ${box.top}, bottom ${box.bottom} of ${innerHeight}`);
  }
  for (const [fx, fy] of [[0.5, 0.5], [0.05, 0.1], [0.95, 0.1], [0.05, 0.9], [0.95, 0.9]]) {
    const hit = document.elementFromPoint(box.left + box.width * fx, box.top + box.height * fy);
    if (!hit || !el.contains(hit)) {
      problems.push(`covered at ${fx}, ${fy} by ${hit ? hit.className || hit.tagName : 'nothing'}`);
    }
  }
  return problems;
}"""


@pytest.mark.parametrize("which", ("first", "Refund a payment", "last"))
@pytest.mark.parametrize("width", WIDTHS)
def test_menu_items_can_be_reached_and_tapped_on_a_phone(open_menu, width, which):
    page = open_menu(width)
    items = page.locator(".app-menu-item")
    item = {"first": items.first, "last": items.last}.get(which) or items.filter(has_text=which)
    href = item.get_attribute("href")
    assert href, f"{which} is not a link"

    item.evaluate("el => el.scrollIntoView({block: 'nearest'})")
    assert item.evaluate(COVERED_SCRIPT) == []
    with page.expect_request(lambda request: request.url.endswith(href), timeout=TAP_TIMEOUT):
        item.tap(timeout=TAP_TIMEOUT)


@pytest.mark.parametrize("width", WIDTHS)
def test_the_dimmed_background_covers_the_screen_and_closes_the_menu(open_menu, width):
    page = open_menu(width)
    menu = page.locator(".app-menu")
    panel = page.locator(".app-menu-panel").bounding_box()
    assert (panel["x"], panel["width"]) == (0, width)
    assert panel["y"] + panel["height"] == pytest.approx(HEIGHT, abs=0.5)
    dim = page.evaluate(
        "() => { const s = getComputedStyle(document.querySelector('.app-menu > summary'),"
        " '::before'); return [parseFloat(s.width), parseFloat(s.height)]; }"
    )
    assert dim == [width, HEIGHT]

    # The top corner, over the title, and just above the sheet.
    for x, y in ((4, 4), (width / 2, 70), (width - 4, panel["y"] - 4)):
        assert page.evaluate(
            "([x, y]) => document.elementFromPoint(x, y).matches('.app-menu > summary')", [x, y]
        ), f"the background does not reach {x}, {y}"
        page.touchscreen.tap(x, y)
        page.wait_for_function("!document.querySelector('.app-menu').open", timeout=TAP_TIMEOUT)
        page.locator(".app-menu > summary").click()
        assert menu.get_attribute("open") is not None


@pytest.mark.parametrize("width", (768, 1280))
def test_the_menu_stays_a_dropdown_from_tablets_up(open_menu, width):
    page = open_menu(width, height=1000, touch=False)
    button = page.locator(".app-menu > summary").bounding_box()
    panel = page.locator(".app-menu-panel").bounding_box()
    assert panel["width"] == 300
    assert panel["y"] == pytest.approx(button["y"] + button["height"] + 6, abs=1)
    assert panel["x"] + 300 == pytest.approx(button["x"] + button["width"], abs=1)
