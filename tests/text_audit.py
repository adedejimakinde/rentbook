"""Text audit shared by the browser tests: no text under 12px and WCAG AA contrast.

Contrast is measured against what is really drawn behind the text, so tinted panels,
gradients and photos are covered as well as flat colours. The page is scrolled one screen
at a time; on each screen the text is listed, then made transparent, the screen is
captured, and every piece of text is compared with the pixels under its own boxes.

- Normal text needs 4.5:1. Large text (24px, or 18.66px bold, WCAG's 18pt and 14pt bold)
  needs 3:1.
- The 5th percentile of the pixels under a text box is used, so a stray bright pixel in a
  photo does not fail a label but a light patch under it does.
- Disabled controls, text hidden on purpose (screen-reader only, spam trap), and the
  content of a closed <details> (not shown until it is opened) are exempt, as WCAG allows.
"""

import io

MIN_FONT_PX = 12
NORMAL_RATIO = 4.5
LARGE_RATIO = 3.0
PERCENTILE = 0.05

# Lists visible text on the current screen: each element that holds text directly, with
# its font, colour, effective opacity and the viewport boxes of its text.
LIST_TEXT_SCRIPT = r"""(firstScreen) => {
  const vh = innerHeight, vw = innerWidth;
  const skip = '.sr-only, .sr-only-focusable:not(:focus), .hp-field, [hidden], template, '
    + 'script, style, noscript, svg, details:not([open]) > :not(summary)';
  const out = [];
  const seen = new Set();
  const opacityOf = (el) => {
    let o = 1;
    for (let p = el; p; p = p.parentElement) o *= parseFloat(getComputedStyle(p).opacity);
    return o;
  };
  const describe = (el) => el.tagName.toLowerCase()
    + (typeof el.className === 'string' && el.className.trim()
       ? '.' + el.className.trim().split(/\s+/).slice(0, 3).join('.') : '');
  // Covered when any point of a grid across a text box is under another element, such as a
  // sticky bar or the floating WhatsApp button; it is then measured on another screen.
  const grid = [];
  for (const fx of [0.02, 0.25, 0.5, 0.75, 0.98]) {
    for (const fy of [0.02, 0.5, 0.98]) grid.push([fx, fy]);
  }
  const covered = (el, r) => grid
    .some(([fx, fy]) => {
      const x = Math.min(Math.max(r.left + r.width * fx, 0), vw - 1);
      const y = Math.min(Math.max(r.top + r.height * fy, 0), vh - 1);
      const hit = document.elementFromPoint(x, y);
      return !hit || !(hit === el || el.contains(hit) || hit.contains(el));
    });
  const add = (el, rects, color) => {
    if (seen.has(el)) return;
    const style = getComputedStyle(el);
    if (style.visibility === 'hidden' || style.display === 'none') return;
    const opacity = opacityOf(el);
    if (opacity < 0.05) return;
    const boxes = rects.filter((r) => r.width > 1 && r.height > 1);
    if (!boxes.length) return;
    const fixed = (() => {
      for (let p = el; p; p = p.parentElement) {
        if (['fixed', 'sticky'].includes(getComputedStyle(p).position)) return true;
      }
      return false;
    })();
    if (fixed && !firstScreen) return;  // measured once, on the first screen
    const inside = boxes.every((r) => r.top >= 0 && r.bottom <= vh && r.left >= -1
                                      && r.right <= vw + 1);
    seen.add(el);
    out.push({
      id: describe(el) + ' "' + (el.innerText || el.value || el.placeholder || '')
        .trim().slice(0, 40) + '"',
      size: parseFloat(style.fontSize),
      weight: parseInt(style.fontWeight, 10),
      // Outlined text (a stroke over a pale fill) reads by its stroke.
      color: color || (parseFloat(style.webkitTextStrokeWidth) >= 1
        ? style.webkitTextStrokeColor : style.color),
      opacity,
      disabled: !!el.closest('[disabled], [aria-disabled=true]'),
      measurable: inside && !boxes.some((r) => covered(el, r)),
      pos: fixed ? 'fixed' : Math.round(boxes[0].left) + ',' + Math.round(boxes[0].top + scrollY),
      boxes: boxes.map((r) => [r.left, r.top, r.right, r.bottom]),
    });
  };
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, {
    acceptNode: (node) => node.textContent.trim() && !node.parentElement.closest(skip)
      ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_REJECT,
  });
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const range = document.createRange();
    range.selectNodeContents(node);
    add(node.parentElement, [...range.getClientRects()]);
  }
  // Values and placeholders of form controls are text too.
  for (const el of document.querySelectorAll('input:not([type=hidden], [type=checkbox], '
      + '[type=radio], [type=range], [type=color], [type=file]), select, textarea')) {
    if (el.closest(skip) || el.closest('.sr-only')) continue;
    const empty = !el.value && el.placeholder;
    if (!el.value && !el.placeholder) continue;
    const r = el.getBoundingClientRect();
    const s = getComputedStyle(el);
    const box = new DOMRect(r.left + parseFloat(s.paddingLeft) + parseFloat(s.borderLeftWidth),
      r.top + r.height / 2 - parseFloat(s.fontSize) * 0.6,
      Math.max(1, Math.min(r.width / 2, 120)), parseFloat(s.fontSize) * 1.2);
    add(el, [box], empty ? getComputedStyle(el, '::placeholder').color : null);
  }
  return out;
}"""

# Hides all text (and anything that could animate) so only the backgrounds are captured.
HIDE_TEXT_CSS = """
*, *::before, *::after {
  color: transparent !important;
  -webkit-text-fill-color: transparent !important;
  text-shadow: none !important;
  -webkit-text-stroke-color: transparent !important;
  caret-color: transparent !important;
  transition: none !important;
  animation: none !important;
}
::placeholder { color: transparent !important; }
"""

WAIT_FOR_IMAGES = """async () => {
  const visible = [...document.images].filter((img) => {
    const r = img.getBoundingClientRect();
    return r.bottom > -50 && r.top < innerHeight + 50 && r.width > 0;
  });
  await Promise.all(visible.map((img) => img.complete ? null
    : new Promise((done) => { img.onload = img.onerror = done; setTimeout(done, 3000); })));
}"""


def _rgba(value):
    """Parse a computed CSS colour such as rgb(1, 2, 3) or rgba(1, 2, 3, 0.5)."""
    if value.startswith("color(srgb"):
        parts = value[value.index("(") + 5 : value.index(")")].replace("/", " ").split()
        r, g, b = (float(p) * 255 for p in parts[:3])
        return r, g, b, float(parts[3]) if len(parts) > 3 else 1.0
    inner = value[value.index("(") + 1 : value.index(")")].replace("/", ",")
    parts = [p.strip() for p in inner.replace(" ", ",").split(",") if p.strip()]
    r, g, b = (float(p) for p in parts[:3])
    a = float(parts[3]) if len(parts) > 3 else 1.0
    return r, g, b, a


def _luminance(r, g, b):
    def channel(c):
        c = c / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast(fg, bg):
    """WCAG contrast ratio of two RGB colours."""
    a, b = _luminance(*fg), _luminance(*bg)
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


def _ratio_over(image, boxes, color, opacity):
    r, g, b, a = _rgba(color)
    alpha = a * opacity
    ratios = []
    width, height = image.size
    for left, top, right, bottom in boxes:
        box = (
            max(0, int(left)),
            max(0, int(top)),
            min(width, int(right + 0.999)),
            min(height, int(bottom + 0.999)),
        )
        if box[2] <= box[0] or box[3] <= box[1]:
            continue
        crop = image.crop(box)
        # Sample at most about 400 pixels per box; enough for gradients and photos.
        step = max(1, int((crop.size[0] * crop.size[1] / 400) ** 0.5))
        pixels = crop.load()
        for x in range(0, crop.size[0], step):
            for y in range(0, crop.size[1], step):
                bg = pixels[x, y][:3]
                fg = tuple(alpha * c + (1 - alpha) * k for c, k in zip((r, g, b), bg, strict=True))
                ratios.append(contrast(fg, bg))
    if not ratios:
        return None
    ratios.sort()
    return ratios[int(len(ratios) * PERCENTILE)]


def audit_text(page):
    """Scroll through the page and return (too_small, low_contrast) lists of findings."""
    from PIL import Image

    too_small, low_contrast = [], []
    measured = set()
    height = page.evaluate("innerHeight")
    total = page.evaluate("document.documentElement.scrollHeight")
    step = max(200, height - 160)
    first = True
    y = 0
    while True:
        page.evaluate(f"window.scrollTo(0, {y})")
        page.evaluate(WAIT_FOR_IMAGES)
        page.wait_for_timeout(120)
        # Text with pointer-events: none must still be found by the coverage check.
        probe = page.add_style_tag(content="* { pointer-events: auto !important; }")
        texts = page.evaluate(LIST_TEXT_SCRIPT, first)
        probe.evaluate("el => el.remove()")
        handle = page.add_style_tag(content=HIDE_TEXT_CSS)
        page.wait_for_timeout(60)
        image = Image.open(io.BytesIO(page.screenshot(scale="css"))).convert("RGB")
        handle.evaluate("el => el.remove()")
        for text in texts:
            key = f"{text['id']} @{text['pos']}"
            if text["size"] < MIN_FONT_PX - 0.01 and text["id"] not in {k for k, _ in too_small}:
                too_small.append((text["id"], round(text["size"], 2)))
            if key in measured or text["disabled"] or not text["measurable"]:
                continue
            ratio = _ratio_over(image, text["boxes"], text["color"], text["opacity"])
            if ratio is None:
                continue
            measured.add(key)
            large = text["size"] >= 24 or (text["size"] >= 18.66 and text["weight"] >= 700)
            need = LARGE_RATIO if large else NORMAL_RATIO
            if ratio < need - 0.005:
                low_contrast.append((text["id"], round(ratio, 2), need))
        first = False
        if y + height >= total:
            break
        y = min(y + step, total - height)
    page.evaluate("window.scrollTo(0, 0)")
    return too_small, low_contrast
