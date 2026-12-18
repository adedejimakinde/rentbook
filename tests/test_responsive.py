"""Browser checks for the public site's responsive layout.

Every public page is loaded in Chromium at phone widths (320, 360, 390, 412 and 430px) with
a cart, a booking and very long customer details, and must never scroll sideways. Its text
must be 12px or larger and meet WCAG AA contrast on whatever is drawn behind it (see
``tests/text_audit.py``). The floating WhatsApp button must
never sit on top of a control or a price, and the contact form's spam trap must stay
off screen.

These tests need the Python Playwright package and a Chromium build. They are skipped,
with the reason shown, where those are missing.
"""

import os
import re

import pytest

from tests.browser_data import ZIP
from tests.founder_audit import FOUNDER_WIDTHS, founder_problems
from tests.text_audit import audit_text

sync_api = pytest.importorskip("playwright.sync_api", reason="Python Playwright is not installed")

pytestmark = pytest.mark.django_db(transaction=True)

OVERFLOW_WIDTHS = (320, 360, 390, 412, 430)
# Text is also checked on a tablet and a desktop, which keep the larger scale.
TEXT_WIDTHS = (*OVERFLOW_WIDTHS, 768, 1280)


@pytest.fixture(scope="module")
def browser():
    # Playwright's sync API keeps an event loop on this thread; Django's database calls in
    # these tests are still synchronous, so allow them (test-only, this module only).
    os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"
    with sync_api.sync_playwright() as playwright:
        try:
            # A container's /dev/shm is small; let Chromium use /tmp instead.
            chromium = playwright.chromium.launch(args=["--disable-dev-shm-usage"])
        except sync_api.Error as error:  # pragma: no cover - depends on the machine
            pytest.skip(f"Chromium is not available: {error}")
        yield chromium
        chromium.close()
    os.environ.pop("DJANGO_ALLOW_ASYNC_UNSAFE", None)


def open_page(browser, base, session, width, height=800, **options):
    context = browser.new_context(viewport={"width": width, "height": height}, **options)
    host = re.sub(r"^https?://", "", base).split(":")[0]
    context.add_cookies([{"name": "sessionid", "value": session, "domain": host, "path": "/"}])
    return context, context.new_page()


@pytest.mark.parametrize("width", OVERFLOW_WIDTHS)
def test_no_public_page_scrolls_sideways(browser, site, width):
    base, session, paths = site
    context, page = open_page(browser, base, session, width)
    wide = []
    for path in paths:
        response = page.goto(base + path, wait_until="load")
        assert response.status < 400, (path, response.status)
        scroll_width = page.evaluate("document.documentElement.scrollWidth")
        if scroll_width > width:
            wide.append((path, scroll_width))
    context.close()
    assert wide == [], f"Pages wider than {width}px: {wide}"


@pytest.mark.parametrize("width", TEXT_WIDTHS)
def test_public_text_is_at_least_12px_and_meets_aa_contrast(browser, site, width):
    base, session, paths = site
    # Reduced motion shows every reveal in its finished state while the page is measured.
    context, page = open_page(browser, base, session, width, reduced_motion="reduce")
    small, low = {}, {}
    for path in paths:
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


COVERED_SCRIPT = """() => {
  const fab = document.getElementById('fab-wa');
  if (!fab || getComputedStyle(fab).display === 'none' || fab.classList.contains('is-covering')
      || document.body.matches(':has(:is(input, select, textarea):focus)')) return [];
  const f = fab.getBoundingClientRect();
  const hits = [];
  for (const el of document.querySelectorAll(
      'input:not([type=hidden]), select, textarea, button, .btn, .price, .chip')) {
    if (fab.contains(el) || el.closest('.sticky-bar, .sticky-pill, .sr-only, .hp-field')) continue;
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height || getComputedStyle(el).visibility === 'hidden') continue;
    if (r.left < f.right && r.right > f.left && r.top < f.bottom && r.bottom > f.top) {
      hits.push(el.outerHTML.slice(0, 80));
    }
  }
  return hits;
}"""


def test_floating_whatsapp_button_never_covers_controls_or_prices(browser, site):
    base, session, paths = site
    context, page = open_page(browser, base, session, 390, 844)
    covered = []
    for path in paths:
        page.goto(base + path, wait_until="load")
        height = page.evaluate("document.documentElement.scrollHeight")
        for top in range(0, height, 300):
            page.evaluate(f"window.scrollTo(0, {top})")
            page.wait_for_timeout(60)
            hits = page.evaluate(COVERED_SCRIPT)
            if hits:
                covered.append((path, top, hits))
    context.close()
    assert covered == [], covered[:5]


def test_contact_spam_trap_is_off_screen(browser, site):
    base, session, _ = site
    context, page = open_page(browser, base, session, 390)
    page.goto(base + "/contact/")
    box = page.locator('label[for="id_website"]').bounding_box()
    context.close()
    assert box is None or box["x"] + box["width"] <= 0


@pytest.mark.parametrize("width", OVERFLOW_WIDTHS)
def test_related_option_picker_opens_inline_and_adds_to_the_cart(browser, site, width):
    base, session, paths = site
    context, page = open_page(browser, base, session, width)
    page.goto(base + "/items/bounce-0/", wait_until="load")
    count_before = page.locator("#cart-count").get_attribute("aria-label")
    page.locator("#related-heading").scroll_into_view_if_needed()
    page.get_by_role("button", name=re.compile(r"^Add .*number 1 to cart$")).click()
    page.get_by_text("Choose an option").wait_for()
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    page.get_by_role("button", name=re.compile(r"^Add .*number 1 to cart$")).click()
    page.get_by_text("Added.").wait_for()
    assert page.locator("#cart-count").get_attribute("aria-label") != count_before
    context.close()


def test_check_out_on_the_item_page_goes_straight_to_checkout(browser, site):
    base, session, _ = site
    context, page = open_page(browser, base, session, 375)
    page.goto(base + "/items/bounce-2/", wait_until="load")
    page.get_by_role("button", name="Check out").click()
    page.wait_for_url(re.compile(r"/book/event/$"))
    assert "Event details" in page.content()
    context.close()


def test_quick_check_shows_the_zip_field_when_the_address_lookup_fails(browser, site, census):
    census.fail = True
    base, session, _ = site
    context, page = open_page(browser, base, session, 320)
    page.goto(base + "/", wait_until="load")
    page.fill("#qc-address", "1 Main St, Grand Prairie")
    page.get_by_role("button", name=re.compile("Check my date|See what")).click()
    page.locator("#qc-zip").wait_for()
    page.fill("#qc-zip", ZIP)
    page.get_by_role("button", name=re.compile("Check my date|See what")).click()
    page.get_by_text("We deliver to").wait_for()
    assert page.evaluate("document.documentElement.scrollWidth") <= 320
    context.close()


@pytest.mark.parametrize("width", FOUNDER_WIDTHS)
def test_about_founder_photo_is_a_standard_size(browser, site, width):
    base, session, _ = site
    context, page = open_page(browser, base, session, width, reduced_motion="reduce")
    page.goto(base + "/about/", wait_until="load")
    problems = founder_problems(page, width)
    context.close()
    assert problems == []
