"""Template tag that renders responsive <picture> markup from stored renditions."""

from django import template
from django.utils.html import format_html, format_html_join

register = template.Library()

DEFAULT_SIZES = "(min-width: 1024px) 400px, (min-width: 640px) 50vw, 100vw"
MIME = {"avif": "image/avif", "webp": "image/webp", "jpeg": "image/jpeg"}


def _srcset(storage, renditions, key):
    return ", ".join(
        f"{storage.url(r['name'])} {r['width']}w"
        for r in sorted(renditions, key=lambda r: r["width"])
        if r["format"] == key
    )


def _ready(image):
    return image is not None and image.renditions_ready and bool(image.renditions)


@register.simple_tag
def picture(
    image, name="", alt="", sizes=DEFAULT_SIZES, eager=False, ratio="4/3", css="", fit="cover"
):
    """Render a processed image (item photo, category, site photo) as <picture>, or a box.

    Until the Celery task has produced renditions (``renditions_ready``), or when there is
    no photo, a plain ``surface-tint`` block is shown at the same aspect ratio, so the
    layout never jumps.
    Below-the-fold images are lazy; pass ``eager=True`` for the first screen only.
    ``fit="contain"`` shows a studio shot whole, padded on a white tile; the default
    ``cover`` fills the frame.
    """
    contain = fit == "contain"
    tile = "bg-white" if contain and _ready(image) else "bg-surface-tint"
    box = f"relative block overflow-hidden {tile} {css}".strip()
    style = f"aspect-ratio:{ratio}"
    if not _ready(image):
        return format_html(
            '<span class="{}" style="{}" aria-hidden="true" data-placeholder="{}"></span>',
            box,
            style,
            name,
        )
    storage = image.image.storage
    fallback = sorted(
        (r for r in image.renditions if r["format"] == "jpeg"), key=lambda r: r["width"]
    )
    default = min(fallback, key=lambda r: abs(r["width"] - 800))
    sources = format_html_join(
        "",
        '<source type="{}" srcset="{}" sizes="{}">',
        (
            (MIME[key], _srcset(storage, image.renditions, key), sizes)
            for key in ("avif", "webp")
            if any(r["format"] == key for r in image.renditions)
        ),
    )
    alt_text = alt or getattr(image, "alt_text", "") or name
    backdrop = (
        ""
        if contain
        else format_html(
            '<span class="absolute inset-0 scale-110 blur-xl" aria-hidden="true" '
            "style=\"background:url('{}') center/cover\"></span>",
            image.placeholder,
        )
    )
    img_class = "object-contain p-[8%]" if contain else "object-cover"
    return format_html(
        '<span class="{}" style="{}">{}'
        "<picture>{}"
        '<img src="{}" srcset="{}" sizes="{}" width="{}" height="{}" alt="{}" '
        'loading="{}" decoding="async" class="absolute inset-0 h-full w-full {}">'
        "</picture></span>",
        box,
        style,
        backdrop,
        sources,
        storage.url(default["name"]),
        _srcset(storage, image.renditions, "jpeg"),
        sizes,
        default["width"],
        default["height"],
        alt_text,
        "eager" if eager else "lazy",
        img_class,
    )


@register.simple_tag
def preload_picture(image, sizes=DEFAULT_SIZES):
    """A <link rel=preload> for an image's AVIF renditions, or nothing when not processed.

    Browsers without AVIF support skip it, because of its ``type``.
    """
    if not _ready(image) or not any(r["format"] == "avif" for r in image.renditions):
        return ""
    return format_html(
        '<link rel="preload" as="image" type="image/avif" imagesrcset="{}" imagesizes="{}" '
        'fetchpriority="high">',
        _srcset(image.image.storage, image.renditions, "avif"),
        sizes,
    )


@register.filter
def get_item(mapping, key):
    """Look up a key in a dict from a template, tolerating a missing dict."""
    return mapping.get(key) if mapping else None
