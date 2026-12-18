"""iPhone Safari audit: the main pages in WebKit with real iPhone device profiles.

Each page is loaded in Playwright's WebKit as an iPhone SE, an iPhone 13 and an iPhone 15
Pro Max (their real viewports, pixel ratios, touch and mobile user agents) and checked for:

- no sideways scroll, and no element sticking out past the edge of the screen;
- every section visible once scrolled to, also with scroll-driven animations switched off,
  as on iOS versions without ``animation-timeline``;
- no automatic text zoom: a correct viewport tag, ``text-size-adjust`` at 100% and every
  form control at 16px or more, so Safari does not zoom in on focus;
- tap targets at least 44px by 44px (inline links inside a sentence are exempt);
- no text under 12px, and WCAG AA contrast for all text against what is drawn behind it,
  tinted panels, gradients and photos included (``tests/text_audit.py``).

Set ``IOS_SCREENSHOT_DIR`` to also save a full-page screenshot of every page per device,
for example ``IOS_SCREENSHOT_DIR=screenshots/ios pytest tests/test_ios_safari.py``.

Needs the Python Playwright package and its WebKit build (``playwright install webkit``);
skipped, with the reason shown, where those are missing.
"""

import os
import re
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse

from apps.bookings.models import Booking
from apps.catalogue.models import Item
from apps.dashboard import navigation
from apps.dashboard.services import booking_detail
from tests.founder_audit import FOUNDER_WIDTHS, founder_problems
from tests.text_audit import audit_text

sync_api = pytest.importorskip("playwright.sync_api", reason="Python Playwright is not installed")

pytestmark = pytest.mark.django_db(transaction=True)

DEVICES = ("iPhone SE", "iPhone 13", "iPhone 15 Pro Max")
MIN_TAP = 44
MIN_INPUT_FONT = 16


@pytest.fixture(scope="module")
def webkit():
    """A WebKit browser and Playwright's device descriptors."""
    os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"
    with sync_api.sync_playwright() as playwright:
        try:
            browser = playwright.webkit.launch()
        except sync_api.Error as error:  # pragma: no cover - depends on the machine
            pytest.skip(f"WebKit is not available: {error}")
        yield browser, playwright.devices
        browser.close()


@pytest.fixture
def pages(site):
    """Every page to audit, in order, as (name, path, session)."""
    base, session, paths = site
    owner = get_user_model().objects.create_superuser("owner", "o@example.com", "pw")
    client = Client()
    client.force_login(owner)
    # The site fixture lists the payment pages last: manual payment, booking status,
    # payment success and balance payment.
    item_path = next(path for path in paths if path.startswith("/items/"))
    manual_path, _status_path, success_path, balance_path = paths[-4:]
    sign_in_path, _sent, continue_path, my_bookings_path, detail_path = [
        path for path in paths if path.startswith("/my-bookings/")
    ]
    return base, [
        ("home", "/", session),
        ("catalogue", "/rentals/", session),
        ("item", item_path, session),
        ("cart", "/cart/", session),
        ("checkout-1-event", "/book/event/", session),
        ("checkout-2-delivery", "/book/delivery/", session),
        ("checkout-3-contact", "/book/contact/", session),
        ("checkout-4-review", "/book/review/", session),
        ("checkout-5-manual-payment", manual_path, session),
        ("checkout-6-payment-success", success_path, session),
        ("checkout-7-balance-payment", balance_path, session),
        ("my-bookings-sign-in", sign_in_path, session),
        ("my-bookings-continue", continue_path, session),
        ("my-bookings", my_bookings_path, session),
        ("my-bookings-detail", detail_path, session),
        ("about", "/about/", session),
    ] + [(f"owner-{name}", path, client.cookies["sessionid"].value) for name, path in staff_paths()]


def staff_paths():
    """The owner's staff screens: each tab, a booking's sections and every More page."""
    booking = reverse("dashboard:booking", args=[Booking.objects.first().pk])
    more = [entry[3] for entry in navigation.MORE_ENTRIES]
    return [
        ("today", reverse("admin:index")),
        ("bookings", reverse("dashboard:bookings")),
        *((f"booking-{key}", f"{booking}?section={key}") for key in booking_detail.SECTIONS),
        ("calendar", reverse("dashboard:calendar")),
        ("calendar-week", reverse("dashboard:calendar") + "?view=week"),
        ("items", reverse("dashboard:items")),
        ("item", reverse("dashboard:item", args=[Item.objects.first().pk])),
        ("categories", reverse("dashboard:categories")),
        ("more", reverse("dashboard:more")),
        *((name.split(":")[1].replace("_", "-"), reverse(name)) for name in more),
    ]


AUDIT_SCRIPT = r"""() => {
  const doc = document.documentElement;
  const vw = doc.clientWidth;
  const describe = (el) => {
    const id = el.id ? '#' + el.id : '';
    const cls = typeof el.className === 'string' && el.className.trim()
      ? '.' + el.className.trim().split(/\s+/).slice(0, 3).join('.') : '';
    return el.tagName.toLowerCase() + id + cls;
  };
  const hiddenOnPurpose = (el) => el.closest(
    '.sr-only, .sr-only-focusable, .hp-field, [hidden], [aria-hidden=true], template');
  const shown = (el) => {
    const style = getComputedStyle(el);
    const box = el.getBoundingClientRect();
    return style.display !== 'none' && style.visibility !== 'hidden' && box.width > 0
      && box.height > 0;
  };
  const clippedByAncestor = (el) => {
    for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
      if (getComputedStyle(p).overflowX !== 'visible') return true;
    }
    return false;
  };

  // Nothing wider than the viewport: report the outermost element that sticks out.
  const wide = [];
  for (const el of document.body.querySelectorAll('*')) {
    if (hiddenOnPurpose(el) || !shown(el)) continue;
    const box = el.getBoundingClientRect();
    if ((box.right > vw + 1 || box.left < -1) && !clippedByAncestor(el)
        && !wide.some((outer) => outer.contains(el))) {
      wide.push(el);
    }
  }

  // Text is never zoomed: the viewport tag and 16px form controls.
  const meta = document.querySelector('meta[name=viewport]');
  const small_inputs = [...document.querySelectorAll(
      'input:not([type=hidden]):not([type=checkbox]):not([type=radio]), select, textarea')]
    .filter((el) => !hiddenOnPurpose(el) && shown(el))
    .filter((el) => parseFloat(getComputedStyle(el).fontSize) < 16)
    .map((el) => [describe(el), getComputedStyle(el).fontSize]);

  // Boxes with a fixed aspect ratio (photos and their placeholders) keep it, and photos that
  // stretch to their box are not squashed.
  const off_ratio = [];
  for (const el of document.querySelectorAll('main [style*="aspect-ratio"], main img')) {
    if (hiddenOnPurpose(el) || !shown(el)) continue;
    const box = el.getBoundingClientRect();
    let want = null;
    if (el.tagName === 'IMG') {
      if (getComputedStyle(el).objectFit !== 'fill' || !el.naturalWidth) continue;
      want = el.naturalWidth / el.naturalHeight;
    } else {
      const [w, h = '1'] = getComputedStyle(el).aspectRatio.replace('auto', '').trim()
        .split('/');
      if (!parseFloat(w)) continue;
      want = parseFloat(w) / parseFloat(h);
    }
    if (Math.abs(box.width / box.height - want) / want > 0.02) {
      off_ratio.push([describe(el), want.toFixed(3), (box.width / box.height).toFixed(3)]);
    }
  }

  return {
    viewport_width: vw,
    off_ratio,
    scroll_width: Math.max(doc.scrollWidth, document.body.scrollWidth),
    wide: wide.map((el) => [describe(el), Math.round(el.getBoundingClientRect().left),
                            Math.round(el.getBoundingClientRect().right)]),
    viewport_meta: meta ? meta.content : null,
    scale: window.visualViewport ? window.visualViewport.scale : 1,
    small_inputs,
  };
}"""

# Tap targets: links, buttons, summaries and controls at least 44 x 44 px. The target is
# hit-tested where a finger lands, 22px either side of its centre, so a hit area widened with
# a pseudo-element counts. A link inside a sentence is exempt (WCAG 2.5.8), and a checkbox or
# radio is measured by its label.
TAP_SCRIPT = r"""async () => {
  const half = 44 / 2 - 0.5;
  const small = [];
  const seen = new Set();
  const targets = document.querySelectorAll(
    'a[href], button, summary, select, input:not([type=hidden]), textarea, [role=button]');
  for (let el of targets) {
    if (el.closest('.sr-only, .sr-only-focusable, .hp-field, [hidden], [aria-hidden=true]')) {
      continue;
    }
    if (el.matches('input[type=checkbox], input[type=radio]')) {
      el = el.closest('label') || (el.id && document.querySelector(`label[for="${el.id}"]`))
        || el;
    }
    // Measure a control at rest, not half-way through a transition (the WhatsApp button
    // shrinks away while it would cover something).
    await Promise.race([Promise.all(el.getAnimations().map((a) => a.finished)),
                        new Promise((done) => setTimeout(done, 400))]);
    const style = getComputedStyle(el);
    if (seen.has(el) || style.display === 'none' || style.visibility === 'hidden'
        || style.pointerEvents === 'none') continue;
    seen.add(el);
    if (el.tagName === 'A' && style.display === 'inline'
        && el.parentElement.textContent.trim().length > el.textContent.trim().length) continue;
    let box = el.getBoundingClientRect();
    if (!box.width || !box.height) continue;
    if (box.width >= 44 - 0.5 && box.height >= 44 - 0.5) continue;
    if (style.position !== 'fixed') {
      el.scrollIntoView({block: 'center', inline: 'nearest'});
      await new Promise((done) => requestAnimationFrame(done));
      box = el.getBoundingClientRect();
    }
    const x = box.left + box.width / 2;
    const y = box.top + box.height / 2;
    const reaches = [[x - half, y], [x + half, y], [x, y - half], [x, y + half]].every(
      ([px, py]) => {
        // The screen edge counts as part of a target that touches it.
        const hit = document.elementFromPoint(
          Math.min(Math.max(px, 0), innerWidth - 1), Math.min(Math.max(py, 0), innerHeight - 1));
        return hit && (hit === el || el.contains(hit));
      });
    if (!reaches) {
      small.push([el.tagName.toLowerCase() + (el.id ? '#' + el.id : '')
                    + (typeof el.className === 'string' && el.className
                       ? '.' + el.className.split(/\s+/).slice(0, 2).join('.') : ''),
                  (el.textContent || el.value || el.getAttribute('aria-label') || '')
                    .trim().slice(0, 30),
                  Math.round(box.width), Math.round(box.height)]);
    }
  }
  window.scrollTo(0, 0);
  return small;
}"""

# Safari on iPhone enlarges text it thinks is too small unless the page sets
# text-size-adjust. Desktop WebKit ignores the property, so read it from the stylesheets.
TEXT_SIZE_ADJUST_SCRIPT = r"""async () => {
  for (const link of document.querySelectorAll('link[rel=stylesheet]')) {
    const css = await (await fetch(link.href)).text();
    if (/-webkit-text-size-adjust:\s*100%/.test(css)) return true;
  }
  return [...document.querySelectorAll('style')].some(
    (style) => /-webkit-text-size-adjust:\s*100%/.test(style.textContent));
}"""

# Every section and every animated block, scrolled to in turn, must end up fully visible.
SECTIONS_SCRIPT = r"""async () => {
  const blocks = [...document.querySelectorAll(
      'main section, main > *, .reveal, .reveal-stagger > *, .rise, footer')]
    .filter((el) => getComputedStyle(el).display !== 'none'
      && !el.closest('[hidden], .sr-only, template'));
  const faint = [];
  for (const el of blocks) {
    el.scrollIntoView({block: 'center'});
    await new Promise((done) => setTimeout(done, 250));
    let opacity = 1;
    for (let p = el; p; p = p.parentElement) opacity *= parseFloat(getComputedStyle(p).opacity);
    const box = el.getBoundingClientRect();
    if (opacity < 0.99 || box.height === 0 || getComputedStyle(el).visibility === 'hidden') {
      faint.push([el.tagName.toLowerCase() + (el.className ? '.' + el.className : ''),
                  opacity.toFixed(2), Math.round(box.height)]);
    }
  }
  window.scrollTo(0, 0);
  return faint;
}"""

# Older iOS Safari has no scroll-driven animations: drop every rule that needs them.
DROP_SCROLL_TIMELINES = r"""() => {
  let dropped = 0;
  const strip = (owner) => {
    for (let i = owner.cssRules.length - 1; i >= 0; i--) {
      const rule = owner.cssRules[i];
      if (/timeline/.test(rule.conditionText || '')
          || (rule.style && /timeline/.test(rule.style.cssText))) {
        owner.deleteRule(i);
        dropped++;
      } else if (rule.cssRules) {
        strip(rule);
      }
    }
  };
  for (const sheet of document.styleSheets) {
    try { strip(sheet); } catch (error) { /* a sheet from another origin */ }
  }
  return dropped;
}"""


def open_device(webkit, device, base, session):
    browser, devices = webkit
    context = browser.new_context(**devices[device])
    host = re.sub(r"^https?://", "", base).split(":")[0]
    context.add_cookies([{"name": "sessionid", "value": session, "domain": host, "path": "/"}])
    return context, context.new_page()


def slug(device):
    return device.lower().replace(" ", "-")


@pytest.mark.parametrize("device", DEVICES)
def test_pages_fit_iphone_screens_in_safari(webkit, pages, device):
    base, page_list = pages
    shot_dir = os.environ.get("IOS_SCREENSHOT_DIR")
    problems = {}
    for name, path, session in page_list:
        context, page = open_device(webkit, device, base, session)
        response = page.goto(base + path, wait_until="load")
        assert response.status < 400, (name, path, response.status)
        page.wait_for_timeout(1000)  # let entrance animations finish
        found = page.evaluate(AUDIT_SCRIPT)
        found["text_size_adjust"] = page.evaluate(TEXT_SIZE_ADJUST_SCRIPT)
        found["small_targets"] = page.evaluate(TAP_SCRIPT)
        page.evaluate("window.scrollTo(400, 0)")
        found["scroll_x"] = page.evaluate("window.scrollX")
        found["faint_sections"] = page.evaluate(SECTIONS_SCRIPT)
        found["dropped_rules"] = page.evaluate(DROP_SCROLL_TIMELINES)
        found["faint_without_timelines"] = page.evaluate(SECTIONS_SCRIPT)
        # Reduced motion shows reveals in their finished state while text is measured.
        page.emulate_media(reduced_motion="reduce")
        page.reload(wait_until="load")
        page.wait_for_timeout(300)
        found["small_text"], found["low_contrast"] = audit_text(page)
        if shot_dir:
            target = Path(shot_dir) / f"{name}-{slug(device)}.png"
            target.parent.mkdir(parents=True, exist_ok=True)
            # A full-page shot does not scroll; reveals are already in their finished state.
            page.screenshot(path=str(target), full_page=True, scale="css")
        context.close()

        issues = []
        if found["scroll_width"] > found["viewport_width"] or found["scroll_x"] != 0:
            issues.append(f"scrolls sideways: {found['scroll_width']}px wide")
        if found["wide"]:
            issues.append(f"wider than the screen: {found['wide'][:5]}")
        meta = found["viewport_meta"] or ""
        if "width=device-width" not in meta or "initial-scale=1" not in meta:
            issues.append(f"viewport tag: {meta!r}")
        if "viewport-fit=cover" not in meta:
            issues.append(f"viewport tag lacks viewport-fit=cover, so env() insets are 0: {meta!r}")
        if re.search(r"user-scalable\s*=\s*(no|0)|maximum-scale\s*=\s*1(\.0)?\b", meta):
            issues.append(f"viewport tag blocks pinch zoom: {meta!r}")
        if not found["text_size_adjust"]:
            issues.append("no -webkit-text-size-adjust: 100%, so Safari may enlarge text")
        if found["scale"] != 1:
            issues.append(f"page loads zoomed: scale {found['scale']}")
        if found["off_ratio"]:
            issues.append(f"images out of their aspect ratio: {found['off_ratio'][:5]}")
        if found["small_inputs"]:
            issues.append(f"inputs under {MIN_INPUT_FONT}px zoom on focus: {found['small_inputs']}")
        if found["small_targets"]:
            issues.append(f"tap targets under {MIN_TAP}px: {found['small_targets'][:8]}")
        if found["small_text"]:
            issues.append(f"text under 12px: {found['small_text'][:8]}")
        if found["low_contrast"]:
            issues.append(
                f"text under AA contrast (text, ratio, needed): {found['low_contrast'][:8]}"
            )
        if found["faint_sections"]:
            issues.append(f"sections not visible: {found['faint_sections'][:5]}")
        if found["faint_without_timelines"]:
            issues.append(
                "sections not visible without scroll-driven animations: "
                f"{found['faint_without_timelines'][:5]}"
            )
        if issues:
            problems[name] = issues
    assert problems == {}, "\n".join(
        f"{device} {name}: {issue}" for name, issues in problems.items() for issue in issues
    )


def test_date_input_fits_its_field_on_an_iphone(webkit, pages):
    """Safari gives date inputs an intrinsic width; the event date must fill its column."""
    base, page_list = pages
    session = page_list[0][2]
    context, page = open_device(webkit, "iPhone SE", base, session)
    page.goto(base + "/book/event/", wait_until="load")
    date = page.locator("input[type=date]").first
    box = date.bounding_box()
    parent = date.evaluate("el => el.parentElement.getBoundingClientRect().width")
    styles = date.evaluate(
        "el => [getComputedStyle(el).fontSize, getComputedStyle(el).minHeight,"
        " getComputedStyle(el).webkitAppearance || getComputedStyle(el).appearance]"
    )
    context.close()
    assert box["width"] <= parent + 0.5
    assert box["width"] >= parent - 0.5, (box["width"], parent)
    assert box["height"] >= MIN_TAP
    assert float(styles[0].rstrip("px")) >= MIN_INPUT_FONT, styles


@pytest.mark.parametrize("width", FOUNDER_WIDTHS)
def test_about_founder_photo_is_a_standard_size_in_safari(webkit, site, width):
    base, session, _ = site
    browser, _devices = webkit
    context = browser.new_context(viewport={"width": width, "height": 900}, reduced_motion="reduce")
    page = context.new_page()
    page.goto(base + "/about/", wait_until="load")
    problems = founder_problems(page, width)
    context.close()
    assert problems == []
