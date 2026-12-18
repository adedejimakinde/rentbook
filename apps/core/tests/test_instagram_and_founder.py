"""Client feedback round 2: the home Instagram section, footer link, founder block, privacy."""

import io
import re

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from PIL import Image

from apps.catalogue import tasks
from apps.core import site_settings
from apps.core.models import SiteImage

pytestmark = pytest.mark.django_db
INSTAGRAM = "https://www.instagram.com/atglace.events"


@pytest.fixture(autouse=True)
def media_root(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"


def set_instagram(url):
    row = site_settings.get()
    row.instagram_url = url
    row.save()


def footer(html):
    return html[html.index("<footer") : html.index("</footer>")]


def test_home_shows_the_instagram_section_when_the_link_is_set(client):
    set_instagram(INSTAGRAM)
    html = client.get("/").content.decode()

    section = html[html.index('aria-labelledby="ig-heading"') :]
    section = section[: section.index("</section>")]
    assert "See our latest setups" in section
    assert "Follow us on Instagram for real events, new rentals and offers." in section
    assert f'href="{INSTAGRAM}"' in section and ">Follow us on Instagram</a>" in section
    assert '<rect x="4" y="4" width="16" height="16" rx="5"/>' in section  # Instagram icon
    assert "Planning something big?" not in html and "Chat on WhatsApp" not in html


def test_home_hides_the_instagram_section_without_a_link(client):
    html = client.get("/").content.decode()
    assert "ig-heading" not in html and "Follow us on Instagram" not in html
    assert "Planning something big?" not in html


def test_footer_links_instagram_only_when_set(client):
    assert "on Instagram" not in footer(client.get("/").content.decode())

    set_instagram(INSTAGRAM)
    foot = footer(client.get("/about/").content.decode())
    assert (
        f'href="{INSTAGRAM}"' in foot
        and 'aria-label="Atglace Event Rental LLC on Instagram"' in foot
    )


def test_whatsapp_floating_button_and_footer_contact_stay(client):
    set_instagram(INSTAGRAM)
    html = client.get("/").content.decode()
    assert 'id="fab-wa"' in html
    assert "WhatsApp us</a>" in footer(html)


def founder_photo():
    buffer = io.BytesIO()
    Image.new("RGB", (832, 1168), (230, 180, 200)).save(buffer, "JPEG")
    image = SiteImage.objects.create(
        settings=site_settings.get(),
        slot=SiteImage.Slot.FOUNDER,
        image=SimpleUploadedFile("founder.jpg", buffer.getvalue(), content_type="image/jpeg"),
    )
    tasks.process_image(image._meta.label_lower, image.pk)
    image.refresh_from_db()
    return image


def test_about_founder_block_names_joy_iyore_founder(client):
    row = site_settings.get()
    row.founder_name = "Joy Iyore"
    row.save()
    founder_photo()

    html = client.get(reverse("core:about")).content.decode()
    figure = html[html.index("<figure") : html.index("</figure>")]
    caption = re.sub(r"<[^>]+>", "", figure[figure.index("<figcaption") :]).strip()
    assert caption == "Joy Iyore, Founder"
    assert 'alt="Joy Iyore"' in figure


def test_founder_photo_is_a_responsive_4_by_5_portrait(client):
    founder_photo()
    html = client.get(reverse("core:about")).content.decode()
    figure = html[html.index("<figure") : html.index("</figure>")]

    assert "aspect-ratio:4/5" in figure and "founder-frame" in figure and "object-cover" in figure
    assert "max-w-[420px]" in figure and "md:max-w-[480px]" in figure
    sizes = 'sizes="(min-width: 768px) min(40vw, 480px), min(100vw - 32px, 420px)"'
    assert sizes in figure
    for kind in ("image/avif", "image/webp"):
        assert f'type="{kind}"' in figure
    widths = set(re.findall(r" (\d+)w", figure))
    assert {"400", "600", "800", "832"} <= widths
    assert 'loading="lazy"' in figure and 'width="800"' in figure


def test_privacy_page_says_delivery_address_and_names_the_census_service(client):
    html = client.get(reverse("core:privacy")).content.decode()
    assert "ZIP" not in html and "zip code" not in html.lower()
    assert "event date and delivery address while you browse" in html
    assert "US Census Bureau" in html and "free address service" in html
    assert "delivery zone" in html and "nothing else" in html


def test_no_page_or_email_says_all_in_one_place():
    from django.conf import settings

    root = settings.BASE_DIR
    offenders = [
        str(path.relative_to(root))
        for folder in (root / "templates", *(root / "apps").glob("*/templates"))
        for path in folder.rglob("*")
        if path.suffix in (".html", ".txt") and "in one place" in path.read_text().lower()
    ]
    assert offenders == []


def test_about_page_closes_with_the_new_line(client):
    html = client.get(reverse("core:about")).content.decode()
    assert "One call, and your party is sorted." in html
    assert "in one place" not in html.lower()
