"""Replacing an item's photos from the phone dashboard: upload, set the main photo, delete."""

import io

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from PIL import Image

from apps.bookings.tests.factories import ItemFactory, ItemVariantFactory
from apps.catalogue.models import ItemImage

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def media_root(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"


def jpeg(name="photo.jpg", colour=(120, 40, 160)):
    buffer = io.BytesIO()
    Image.new("RGB", (600, 600), colour).save(buffer, "JPEG")
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/jpeg")


@pytest.fixture
def item():
    item = ItemFactory(name="Round Banquet Table", slug="round-table")
    ItemVariantFactory(item=item)
    return item


def photos_url(item):
    return reverse("dashboard:item_photos", args=[item.pk])


def action_url(photo, action):
    return reverse("dashboard:item_photo_action", args=[photo.item_id, photo.pk, action])


def test_the_owner_can_reach_photos_from_the_phone_dashboard(owner_client, item):
    home = owner_client.get(reverse("admin:index")).content.decode()
    assert reverse("dashboard:photo_items") in home
    listing = owner_client.get(reverse("dashboard:photo_items")).content.decode()
    assert "Round Banquet Table" in listing and photos_url(item) in listing


def test_upload_several_photos_and_the_first_becomes_main(owner_client, item, queued_tasks):
    response = owner_client.post(
        photos_url(item), {"photos": [jpeg("a.jpg"), jpeg("b.jpg", (10, 10, 10))]}
    )

    assert response.status_code == 302
    added = list(item.images.order_by("sort_order"))
    assert [p.is_primary for p in added] == [True, False]
    assert all(p.source_hash and p.alt_text == item.name for p in added)
    page = owner_client.get(photos_url(item)).content.decode()
    assert "Added 2 photos" in page and "Processing" in page and "Main photo" in page


def test_new_uploads_go_after_the_current_photos_and_keep_the_main_one(owner_client, item):
    owner_client.post(photos_url(item), {"photos": [jpeg("a.jpg")]})
    owner_client.post(photos_url(item), {"photos": [jpeg("b.jpg", (1, 2, 3))]})
    first, second = item.images.order_by("sort_order")
    assert first.is_primary and not second.is_primary
    assert second.sort_order == first.sort_order + 1


def test_set_a_different_main_photo(owner_client, item):
    owner_client.post(photos_url(item), {"photos": [jpeg("a.jpg"), jpeg("b.jpg", (1, 2, 3))]})
    first, second = item.images.order_by("sort_order")

    owner_client.post(action_url(second, "primary"))

    first.refresh_from_db()
    second.refresh_from_db()
    assert second.is_primary and not first.is_primary
    assert item.cover_image() == second


def test_deleting_the_main_photo_promotes_the_next(owner_client, item, settings):
    owner_client.post(photos_url(item), {"photos": [jpeg("a.jpg"), jpeg("b.jpg", (1, 2, 3))]})
    first, second = item.images.order_by("sort_order")
    stored = settings.MEDIA_ROOT / first.image.name
    assert stored.exists()

    response = owner_client.post(action_url(first, "delete"))

    assert response.status_code == 302
    assert not ItemImage.objects.filter(pk=first.pk).exists()
    assert not stored.exists()
    second.refresh_from_db()
    assert second.is_primary


def test_bad_uploads_are_refused_with_a_message(owner_client, item):
    fake = SimpleUploadedFile("x.jpg", b"not an image", content_type="image/jpeg")
    html = owner_client.post(photos_url(item), {"photos": [fake]}).content.decode()
    assert "Upload a valid image" in html
    assert not item.images.exists()


def test_actions_need_post_and_a_known_action(owner_client, item):
    owner_client.post(photos_url(item), {"photos": [jpeg()]})
    photo = item.images.get()
    assert owner_client.get(action_url(photo, "delete")).status_code == 405
    assert owner_client.post(action_url(photo, "rotate")).status_code == 404


def test_crew_cannot_manage_photos(crew_client, item):
    assert crew_client.get(photos_url(item)).status_code == 403
    assert crew_client.get(reverse("dashboard:photo_items")).status_code == 403
