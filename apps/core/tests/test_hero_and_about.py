"""Owner photos on the home hero and category tiles, the photo note, and the About page."""

import io
import re

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from PIL import Image

from apps.bookings.tests.factories import CategoryFactory, ItemFactory, ItemVariantFactory
from apps.catalogue import tasks
from apps.catalogue.models import ItemImage
from apps.core import site_settings
from apps.core.models import SiteImage, TeamMember

pytestmark = pytest.mark.django_db
LONG_DASHES = ("—", "–")


@pytest.fixture(autouse=True)
def media_root(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"


def jpeg(colour=(200, 60, 120), size=(1400, 900)):
    buffer = io.BytesIO()
    Image.new("RGB", size, colour).save(buffer, "JPEG")
    return SimpleUploadedFile("photo.jpg", buffer.getvalue(), content_type="image/jpeg")


def processed(instance):
    tasks.process_image(instance._meta.label_lower, instance.pk)
    instance.refresh_from_db()
    return instance


def site_photo(slot, alt="Pink soft play"):
    return processed(
        SiteImage.objects.create(
            settings=site_settings.get(), slot=slot, image=jpeg(), alt_text=alt
        )
    )


def hero_panels(html):
    start = html.index('class="hero-media')
    return html[start : html.index('id="check"', start)]


def test_hero_tabs_read_birthdays_weddings_church_school_celebrations(client):
    html = client.get("/").content.decode()
    tabs = re.findall(r'role="tab"[^>]*>([^<]+)</button>', html)
    assert tabs == ["Birthdays", "Weddings", "Church &amp; school", "Celebrations"]
    assert ">Concessions</button>" not in html


def test_the_concessions_category_keeps_its_name(client):
    concessions = CategoryFactory(name="Concessions", slug="concessions")
    ItemVariantFactory(item=ItemFactory(category=concessions))
    html = client.get("/").content.decode()
    assert "Concessions" in html  # the category tile


def test_without_photos_every_tab_shows_the_purple_placeholder_and_nothing_is_preloaded(client):
    html = client.get("/").content.decode()
    panels = hero_panels(html)
    assert "<picture>" not in panels
    assert panels.count('class="blob') == 4 * 4
    assert 'rel="preload" as="image"' not in html


def test_a_tab_photo_replaces_its_placeholder_and_only_the_first_is_preloaded(client):
    site_photo(SiteImage.Slot.HERO_BIRTHDAYS)
    site_photo(SiteImage.Slot.HERO_CELEBRATIONS, alt="360 photo booth")

    html = client.get("/").content.decode()
    panels = hero_panels(html)

    assert panels.count("<picture>") == 2
    assert 'alt="Pink soft play"' in panels and 'loading="eager"' in panels
    assert 'alt="360 photo booth"' in panels
    assert panels.count('loading="eager"') == 1
    assert html.count('rel="preload" as="image"') == 1
    preload = re.search(r'<link rel="preload" as="image"[^>]*>', html).group(0)
    assert 'type="image/avif"' in preload and "hero_birthdays" not in preload
    assert "photo" in preload and ".avif" in preload


def test_a_photo_on_a_later_tab_is_never_preloaded(client):
    site_photo(SiteImage.Slot.HERO_WEDDINGS)
    html = client.get("/").content.decode()
    assert 'rel="preload" as="image"' not in html
    assert 'loading="lazy"' in hero_panels(html)


def test_the_hero_stays_within_40_percent_of_the_visible_screen_on_phones():
    """Small viewport units (svh), so the hero never hides behind Safari's toolbars."""
    from pathlib import Path

    from django.conf import settings

    css = (Path(settings.BASE_DIR) / "assets/css/source.css").read_text()
    block = css[css.index(".hero-media {") : css.index("}", css.index(".hero-media {"))]
    assert "height: min(40svh, 280px);" in block


def test_category_tiles_use_the_category_image(client):
    seating = CategoryFactory(name="Seating", slug="seating", image=jpeg())
    processed(seating)
    ItemVariantFactory(item=ItemFactory(category=seating))
    plain = CategoryFactory(name="Tents", slug="tents")
    ItemVariantFactory(item=ItemFactory(category=plain))

    html = client.get("/").content.decode()
    shelf = html[html.index('id="categories-heading"') :]
    seating_tile = shelf[: shelf.index("Seating</span></a>")]
    assert "<picture>" in seating_tile[seating_tile.rindex('class="lift') :]
    tents_tile = shelf[shelf.index("Seating</span></a>") : shelf.index("Tents</span></a>")]
    assert "<picture>" not in tents_tile


def test_site_photos_are_uploaded_in_site_settings(admin_client):
    url = reverse("admin:core_sitesettings_change", args=[site_settings.get().pk])
    html = admin_client.get(url).content.decode()
    assert "Home hero and About photos" in html
    for label in ("Home hero: Birthdays", "Home hero: Celebrations", "About page: founder photo"):
        assert label in html
    assert 'name="show_photo_note"' in html and 'name="founder_name"' in html


def item_with_photo():
    item = ItemFactory(name="Chiavari Chair", slug="chiavari-chair")
    ItemVariantFactory(item=item)
    photo = ItemImage.objects.create(item=item, image=jpeg(), alt_text="Chair", is_primary=True)
    processed(photo)
    return item


def test_item_galleries_show_the_photo_note_by_default(client):
    item = item_with_photo()
    html = client.get(item.get_absolute_url()).content.decode()
    assert html.count("Actual item may vary slightly in colour or design.") == 1


def test_the_photo_note_can_be_switched_off(client):
    item = item_with_photo()
    row = site_settings.get()
    row.show_photo_note = False
    row.save()
    html = client.get(item.get_absolute_url()).content.decode()
    assert "may vary" not in html


def test_no_other_page_carries_photo_labels(client):
    item = item_with_photo()
    for url in ("/", "/rentals/", "/gallery/", "/about/", reverse("bookings:cart")):
        html = client.get(url).content.decode()
        assert "may vary" not in html, url
        assert "Stock photo" not in html and "Actual photo" not in html, url
    assert "may vary" in client.get(item.get_absolute_url()).content.decode()


# About page


def test_about_page_has_founder_mission_vision_and_offer(client):
    row = site_settings.get()
    row.founder_name = "Adaeze Okafor"
    row.save()
    site_photo(SiteImage.Slot.FOUNDER, alt="")

    html = client.get(reverse("core:about")).content.decode()

    assert "Adaeze Okafor" in html and ">Founder<" in html
    assert 'alt="Adaeze Okafor"' in html
    assert "Our mission" in html and "To bring people together through quality" in html
    assert "Our vision" in html and "Dallas-Fort Worth area and beyond" in html
    assert "What we offer" in html and "something for every occasion" in html
    assert "was born from my passion for bringing people together" in html


def test_about_page_without_a_founder_name_or_photo_still_renders(client):
    html = client.get(reverse("core:about")).content.decode()
    assert ">Founder<" in html and 'data-placeholder="Our founder"' in html


def test_team_section_is_hidden_without_active_members(client):
    TeamMember.objects.create(name="Former Helper", role="Crew", is_active=False)
    html = client.get(reverse("core:about")).content.decode()
    assert "Our team" not in html and "Former Helper" not in html


def test_team_section_lists_active_members_in_order(client):
    TeamMember.objects.create(name="Zoe Second", role="Crew lead", sort_order=2)
    TeamMember.objects.create(name="Ade First", role="Events manager", sort_order=1)
    TeamMember.objects.create(name="Hidden Person", role="Crew", is_active=False)

    html = client.get(reverse("core:about")).content.decode()

    assert "Our team" in html
    assert html.index("Ade First") < html.index("Zoe Second")
    assert "Events manager" in html and "Hidden Person" not in html


def test_the_owner_manages_the_team_from_the_dashboard(client):
    from django.conf import settings

    from apps.dashboard.tests.conftest import staff

    owner = staff("amara", "Owner")
    client.force_login(owner)
    assert owner.has_perm("core.change_siteimage")
    response = client.post(
        f"/{settings.ADMIN_URL}core/teammember/add/",
        {"name": "Kemi", "role": "Planner", "sort_order": 1, "is_active": "on"},
    )
    assert response.status_code == 302
    assert TeamMember.objects.get().name == "Kemi"
    assert "Kemi" in client.get(reverse("dashboard:about_team")).content.decode()


def test_public_copy_has_no_long_dashes(client):
    for url in ("/", "/about/", "/faq/", "/rentals/", "/contact/"):
        html = client.get(url).content.decode()
        assert not any(dash in html for dash in LONG_DASHES), url
