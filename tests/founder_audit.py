"""The About page founder block, measured in a browser (Chromium and WebKit audits).

On phones the 4:5 photo spans the content width (at most 420px), centred, above the
story; from 768px it sits beside the story at about 40% of the content width (at most
480px). The photo must load sharp for the screen and stay small.
"""

FOUNDER_WIDTHS = (320, 390, 768, 1280)
TABLET = 768

MEASURE_SCRIPT = """async () => {
  const figure = document.querySelector('[data-founder]');
  const img = figure.querySelector('img');
  if (!img.complete) await new Promise((done) => { img.onload = img.onerror = done; });
  const content = figure.parentElement.getBoundingClientRect();
  const story = figure.nextElementSibling.getBoundingClientRect();
  const photo = img.getBoundingClientRect();
  const frame = figure.querySelector('.founder-photo');
  const style = getComputedStyle(img);
  const entry = performance.getEntriesByName(img.currentSrc)[0];
  return {
    content: {left: content.left, width: content.width},
    figure: figure.getBoundingClientRect().toJSON(),
    photo: photo.toJSON(),
    story: story.toJSON(),
    radius: parseFloat(getComputedStyle(frame).borderTopLeftRadius),
    fit: style.objectFit,
    position: style.objectPosition,
    natural: img.naturalWidth,
    dpr: window.devicePixelRatio,
    bytes: entry ? (entry.encodedBodySize || entry.transferSize) : null,
    caption: figure.querySelector('figcaption').textContent.trim(),
  };
}"""


def founder_problems(page, width):
    """Everything wrong with the founder block on the page now open, as a list of strings."""
    m = page.evaluate(MEASURE_SCRIPT)
    problems = []
    photo, figure, story, content = m["photo"], m["figure"], m["story"], m["content"]

    def check(ok, message):
        if not ok:
            problems.append(f"{width}px: {message} ({m})")

    check(abs(photo["width"] / photo["height"] - 0.8) < 0.01, "photo is not 4:5")
    check(m["fit"] == "cover" and m["position"] == "50% 60%", "photo is not cropped to her face")
    check(m["radius"] == 24, "photo corners are not the large radius token")
    check(m["caption"] == "Joy Iyore, Founder", "caption does not read 'Joy Iyore, Founder'")
    check(m["natural"] > 0, "photo did not load")
    check(m["natural"] >= photo["width"] * min(m["dpr"], 2) * 0.95, "photo is blurry")
    check(m["bytes"] is None or m["bytes"] < 100_000, "photo is over 100 KB")
    if width < TABLET:
        expected = min(content["width"], 420)
        check(abs(figure["width"] - expected) <= 1, "photo is not full width (max 420px)")
        left_gap = figure["left"] - content["left"]
        right_gap = content["left"] + content["width"] - figure["right"]
        check(abs(left_gap - right_gap) <= 1, "photo is not centred")
        check(figure["bottom"] <= story["top"], "photo is not above the story")
    else:
        share = figure["width"] / content["width"]
        check(0.35 <= share <= 0.45 or figure["width"] == 480, "photo is not about 40% wide")
        check(figure["width"] <= 480.5, "photo is wider than 480px")
        check(figure["right"] <= story["left"], "photo is not beside the story")
        check(abs(figure["top"] - story["top"]) <= 1, "photo and story do not start level")
    return problems
