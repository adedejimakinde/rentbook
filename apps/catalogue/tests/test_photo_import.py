"""import_photos: matching by file name, the image pipeline, hashes, styles and the report."""

import io
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.template import Context, Template
from PIL import Image

from apps.bookings.tests.factories import ItemFactory, ItemVariantFactory
from apps.catalogue.models import Item, ItemImage
from apps.catalogue.services import images, photo_import

pytestmark = pytest.mark.django_db

WHITE = (255, 255, 255)
GREEN = (60, 140, 40)


def studio_jpeg(size=(900, 1200), exif_gps=False):
    """A product on a white background: white corners, a dark block in the middle."""
    image = Image.new("RGB", size, WHITE)
    image.paste((30, 30, 30), (200, 300, 700, 900))
    buffer = io.BytesIO()
    exif = Image.Exif()
    if exif_gps:
        exif[0x8825] = {1: "N", 2: (32.0, 47.0, 0.0), 3: "W", 4: (96.0, 48.0, 0.0)}
    image.save(buffer, "JPEG", exif=exif)
    return buffer.getvalue()


def scene_jpeg(size=(1200, 800), colour=GREEN):
    buffer = io.BytesIO()
    Image.new("RGB", size, colour).save(buffer, "JPEG")
    return buffer.getvalue()


@pytest.fixture
def items():
    chair = ItemFactory(name="Chiavari Chair", slug="chiavari-chair")
    for name in ("Gold", "Silver", "Black"):
        ItemVariantFactory(item=chair, name=name)
    kids = ItemFactory(name="Kids Chiavari Chair", slug="kids-chiavari-chair")
    ItemVariantFactory(item=kids)
    slide = ItemFactory(name="Water Slide", slug="titan-splash-water-slide")
    ItemVariantFactory(item=slide)
    return {"chair": chair, "kids": kids, "slide": slide}


@pytest.fixture
def folder(tmp_path):
    path = tmp_path / "photos"
    path.mkdir()

    def write(name, data):
        (path / name).write_bytes(data)

    write("chiavari-chair-silver-1.jpg", studio_jpeg())
    write("chiavari-chair-gold-1.jpg", studio_jpeg(size=(901, 1200)))
    write("chiavari-chair-gold-2.jpg", studio_jpeg(size=(902, 1200), exif_gps=True))
    write("kids-chiavari-chair-1.jpg", scene_jpeg(colour=(200, 80, 80)))
    write("titan-splash-water-slide-1.jpg", scene_jpeg())
    write("chiavari-chair-purple-1.jpg", studio_jpeg(size=(903, 1200)))
    write("mystery-item-1.jpg", scene_jpeg(colour=(1, 2, 3)))
    write("round-table.jpg", scene_jpeg(colour=(4, 5, 6)))
    write("notes.txt", b"not a photo")
    return path


def run(folder, *args):
    out = StringIO()
    call_command("import_photos", str(folder), *args, stdout=out)
    return out.getvalue()


def test_file_names_match_slug_option_and_number(items):
    by_slug = photo_import._items_by_slug()

    def match(name):
        return photo_import.match_file(photo_import.Path(name), by_slug)

    gold = match("chiavari-chair-gold-2.jpg")
    assert (gold.item, gold.option, gold.number) == (items["chair"], "Gold", 2)
    kids = match("kids-chiavari-chair-1.jpg")
    assert (kids.item, kids.option) == (items["kids"], "")  # longest slug wins
    assert match("chiavari-chair-purple-1.jpg") == '"purple" is not an option of Chiavari Chair'
    assert match("mystery-item-1.jpg") == "no item has this slug"
    assert "-<number>" in match("round-table.jpg")


def test_import_attaches_photos_through_the_pipeline_and_reports(items, folder):
    output = run(folder)

    assert "5 matched, 0 skipped, 4 unmatched." in output
    assert "matched   chiavari-chair-gold-1.jpg -> Chiavari Chair (Gold)" in output
    assert "unmatched mystery-item-1.jpg: no item has this slug" in output
    assert "unmatched notes.txt: not a JPEG, PNG or WebP photo" in output

    chair_photos = list(items["chair"].images.order_by("sort_order"))
    assert [p.alt_text for p in chair_photos] == [
        "Chiavari Chair, Gold",
        "Chiavari Chair, Gold",
        "Chiavari Chair, Silver",
    ]
    assert [p.is_primary for p in chair_photos] == [True, False, False]
    assert all(p.renditions_ready and p.renditions and p.source_hash for p in chair_photos)
    formats = {r["format"] for r in chair_photos[0].renditions}
    assert formats == {"avif", "webp", "jpeg"}


def test_location_data_is_stripped_from_imported_photos(items, folder):
    run(folder)
    photo = ItemImage.objects.get(alt_text="Chiavari Chair, Gold", sort_order=1)
    with photo.image.open("rb") as handle, Image.open(handle) as stored:
        assert not stored.getexif()


def test_import_sets_studio_or_scene_from_the_main_photo_corners(items, folder):
    run(folder)
    assert Item.objects.get(pk=items["chair"].pk).image_style == Item.ImageStyle.STUDIO
    assert Item.objects.get(pk=items["slide"].pk).image_style == Item.ImageStyle.SCENE
    assert Item.objects.get(pk=items["kids"].pk).image_style == Item.ImageStyle.SCENE


def test_a_second_run_skips_every_file_by_hash(items, folder):
    run(folder)
    before = ItemImage.objects.count()

    output = run(folder)

    assert ItemImage.objects.count() == before
    assert "0 matched, 5 skipped, 4 unmatched." in output
    assert "skipped   chiavari-chair-gold-1.jpg: already imported" in output


def test_a_renamed_copy_is_still_skipped(items, folder):
    run(folder)
    data = (folder / "titan-splash-water-slide-1.jpg").read_bytes()
    (folder / "titan-splash-water-slide-7.jpg").write_bytes(data)
    assert "skipped   titan-splash-water-slide-7.jpg" in run(folder)


def test_dry_run_changes_nothing(items, folder):
    output = run(folder, "--dry-run")
    assert "Would import 5 photo(s)" in output and "dry run, nothing changed" in output
    assert not ItemImage.objects.exists()
    assert Item.objects.get(pk=items["chair"].pk).image_style == Item.ImageStyle.SCENE


def test_an_existing_main_photo_is_kept(items, folder, upload):
    existing = ItemImage.objects.create(
        item=items["slide"], image=upload("old.jpg"), alt_text="Old", is_primary=True
    )
    run(folder)
    existing.refresh_from_db()
    assert existing.is_primary
    assert items["slide"].images.filter(is_primary=True).count() == 1
    assert items["slide"].images.get(is_primary=False).sort_order == 1


def test_the_import_does_not_queue_the_background_task(items, folder, monkeypatch):
    queued = []
    monkeypatch.setattr("apps.catalogue.signals.process_image.delay", queued.append)
    run(folder)
    assert queued == []


def test_a_missing_folder_is_an_error(tmp_path):
    with pytest.raises(CommandError, match="not a folder"):
        run(tmp_path / "missing")


def test_corner_check():
    assert images.is_studio_shot(Image.open(io.BytesIO(studio_jpeg())))
    assert not images.is_studio_shot(Image.open(io.BytesIO(scene_jpeg())))
    almost = Image.new("RGB", (400, 400), WHITE)
    almost.paste((220, 210, 215), (0, 380, 20, 400))  # one greyish corner, like a floor
    assert not images.is_studio_shot(almost)


def test_cards_show_studio_shots_whole_on_white_and_scenes_filling_the_frame(items, folder):
    run(folder)
    template = Template(
        '{% load catalogue_media %}{% picture photo ratio="1/1" fit=item.image_fit %}'
    )
    chair = Item.objects.get(pk=items["chair"].pk)
    studio = template.render(Context({"photo": chair.images.first(), "item": chair}))
    assert "bg-white" in studio and "object-contain p-[8%]" in studio and "blur-xl" not in studio
    slide = Item.objects.get(pk=items["slide"].pk)
    scene = template.render(Context({"photo": slide.images.first(), "item": slide}))
    assert "object-cover" in scene and "bg-white" not in scene


def test_product_cards_use_a_square_frame(client, items, folder):
    run(folder)
    items["chair"].variants.update(price_override=5)
    html = client.get("/rentals/").content.decode()
    assert html.count('<div class="product-media">') == 3
    assert 'aspect-ratio:1/1"><picture>' in html  # studio: no blurred backdrop
    assert "object-contain p-[8%]" in html and "object-cover" in html
    assert "aspect-ratio:4/3" not in html


def test_image_style_is_editable_in_the_admin(admin_client, items):
    html = admin_client.get(f"/{_admin_url()}catalogue/item/{items['chair'].pk}/change/").content
    assert b'name="image_style"' in html
    assert b"Manage photos" in html


def _admin_url():
    from django.conf import settings

    return settings.ADMIN_URL
