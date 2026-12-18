"""Items: the list, the active switch, photos (upload, main, delete), prices and stock."""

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
    return reverse("dashboard:item", args=[item.pk])


def action_url(photo, action):
    return reverse("dashboard:item_photo_action", args=[photo.item_id, photo.pk, action])


def test_the_owner_reaches_an_item_from_the_items_tab(owner_client, item):
    home = owner_client.get(reverse("admin:index")).content.decode()
    assert f'href="{reverse("dashboard:items")}"' in home
    listing = owner_client.get(reverse("dashboard:items")).content.decode()
    assert "Round Banquet Table" in listing and photos_url(item) in listing


def test_the_old_photo_links_lead_to_items(owner_client, item):
    assert owner_client.get(reverse("dashboard:photo_items"))["Location"] == reverse(
        "dashboard:items"
    )
    assert owner_client.get(reverse("dashboard:item_photos", args=[item.pk]))["Location"] == (
        photos_url(item)
    )


def test_upload_several_photos_and_the_first_becomes_main(owner_client, item, queued_tasks):
    response = owner_client.post(
        photos_url(item), {"form": "photos", "photos": [jpeg("a.jpg"), jpeg("b.jpg", (10, 10, 10))]}
    )

    assert response.status_code == 302
    added = list(item.images.order_by("sort_order"))
    assert [p.is_primary for p in added] == [True, False]
    assert all(p.source_hash and p.alt_text == item.name for p in added)
    page = owner_client.get(photos_url(item)).content.decode()
    assert "Added 2 photos" in page and "Processing" in page and "Main photo" in page


def test_new_uploads_go_after_the_current_photos_and_keep_the_main_one(owner_client, item):
    owner_client.post(photos_url(item), {"form": "photos", "photos": [jpeg("a.jpg")]})
    owner_client.post(photos_url(item), {"form": "photos", "photos": [jpeg("b.jpg", (1, 2, 3))]})
    first, second = item.images.order_by("sort_order")
    assert first.is_primary and not second.is_primary
    assert second.sort_order == first.sort_order + 1


def test_set_a_different_main_photo(owner_client, item):
    owner_client.post(
        photos_url(item), {"form": "photos", "photos": [jpeg("a.jpg"), jpeg("b.jpg", (1, 2, 3))]}
    )
    first, second = item.images.order_by("sort_order")

    owner_client.post(action_url(second, "primary"))

    first.refresh_from_db()
    second.refresh_from_db()
    assert second.is_primary and not first.is_primary
    assert item.cover_image() == second


def test_deleting_the_main_photo_promotes_the_next(owner_client, item, settings):
    owner_client.post(
        photos_url(item), {"form": "photos", "photos": [jpeg("a.jpg"), jpeg("b.jpg", (1, 2, 3))]}
    )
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
    html = owner_client.post(
        photos_url(item), {"form": "photos", "photos": [fake]}
    ).content.decode()
    assert "Upload a valid image" in html
    assert not item.images.exists()


def test_actions_need_post_and_a_known_action(owner_client, item):
    owner_client.post(photos_url(item), {"form": "photos", "photos": [jpeg()]})
    photo = item.images.get()
    assert owner_client.get(action_url(photo, "delete")).status_code == 405
    assert owner_client.post(action_url(photo, "rotate")).status_code == 404


def test_crew_cannot_manage_photos(crew_client, item):
    assert crew_client.get(photos_url(item)).status_code == 403
    assert crew_client.get(reverse("dashboard:items")).status_code == 403


# The list, the active switch, prices and options ----------------------------------------


def test_the_items_list_shows_price_category_and_a_switch(owner_client, item):
    html = owner_client.get(reverse("dashboard:items")).content.decode()
    assert "Round Banquet Table" in html
    assert item.category.name in html
    assert f'id="active-{item.pk}"' in html and 'role="switch"' in html


def test_hiding_an_item_logs_who_did_it(owner_client, owner, item):
    from django.contrib.admin.models import LogEntry

    response = owner_client.post(
        reverse("dashboard:item_active", args=[item.pk]), HTTP_HX_REQUEST="true"
    )
    assert response.status_code == 200
    item.refresh_from_db()
    assert item.is_active is False
    entry = LogEntry.objects.get(object_id=str(item.pk))
    assert entry.user == owner and entry.change_message == "Hidden from the website."
    owner_client.post(reverse("dashboard:item_active", args=[item.pk]), {"on": "1"})
    item.refresh_from_db()
    assert item.is_active is True


def test_the_hidden_chip_lists_only_hidden_items(owner_client, item):
    ItemFactory(name="Hidden Arch", slug="hidden-arch", is_active=False)
    html = owner_client.get(reverse("dashboard:items") + "?show=hidden").content.decode()
    assert "Hidden Arch" in html and "Round Banquet Table" not in html


def test_the_items_list_searches_and_pages(owner_client, item):
    for number in range(30):
        ItemFactory(name=f"Chair {number:02}", slug=f"chair-{number}")
    first = owner_client.get(reverse("dashboard:items") + "?q=chair").content.decode()
    assert first.count('role="switch"') == 24 and "Page 1 of 2" in first
    assert "Round Banquet Table" not in first


def prices_post(item, **changes):
    variant = item.variants.get()
    data = {
        "form": "prices",
        "prices-base_price": changes.get("base_price", str(item.base_price)),
        "prices-caution_fee": changes.get("caution_fee", str(item.caution_fee)),
        "options-TOTAL_FORMS": "1",
        "options-INITIAL_FORMS": "1",
        "options-MIN_NUM_FORMS": "0",
        "options-MAX_NUM_FORMS": "1000",
        "options-0-id": str(variant.pk),
        "options-0-item": str(item.pk),
        "options-0-name": variant.name,
        "options-0-price_override": changes.get("price_override", ""),
        "options-0-stock_quantity": changes.get("stock", str(variant.stock_quantity)),
    }
    return data


def test_prices_options_and_units_save_and_are_logged(owner_client, item):
    from django.contrib.admin.models import LogEntry

    response = owner_client.post(
        photos_url(item), prices_post(item, base_price="14.00", price_override="16.50", stock="80")
    )
    assert response.status_code == 302
    item.refresh_from_db()
    variant = item.variants.get()
    assert str(item.base_price) == "14.00"
    assert str(variant.price_override) == "16.50" and variant.stock_quantity == 80
    assert "base_price" in LogEntry.objects.get(object_id=str(item.pk)).change_message


def test_units_cannot_drop_below_damaged_stock(owner_client, item):
    from apps.bookings.tests.factories import StockAdjustmentFactory

    variant = item.variants.get()
    variant.stock_quantity = 10
    variant.save()
    StockAdjustmentFactory(variant=variant, quantity=4)
    response = owner_client.post(photos_url(item), prices_post(item, stock="2"))
    assert response.status_code == 200
    variant.refresh_from_db()
    assert variant.stock_quantity == 10


def test_office_sees_items_but_cannot_change_them(client, office, item):
    client.force_login(office)
    html = client.get(photos_url(item)).content.decode()
    assert "Round Banquet Table" in html and "Upload photos" not in html
    assert "Save prices and options" not in html
    assert client.post(reverse("dashboard:item_active", args=[item.pk])).status_code == 403
    assert client.post(photos_url(item), prices_post(item, stock="1")).status_code == 403


def test_categories_list_counts_items(owner_client, item):
    html = owner_client.get(reverse("dashboard:categories")).content.decode()
    assert item.category.name in html and "1 item" in html


def test_deleting_a_photo_asks_first(owner_client, item):
    owner_client.post(photos_url(item), {"form": "photos", "photos": [jpeg()]})
    html = owner_client.get(photos_url(item)).content.decode()
    assert 'data-confirm="Delete this photo?"' in html
