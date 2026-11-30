"""Queue image processing when an upload is added or replaced, and clean up on delete."""

from django.db import transaction
from django.db.models.signals import post_delete, post_save, pre_save
from django.dispatch import receiver

from apps.catalogue.models import Category, ItemImage, Package, PackageItem
from apps.catalogue.services import images
from apps.catalogue.tasks import process_image
from apps.core.models import SiteImage, TeamMember
from apps.core.services import clear_section_flags

# Every model whose ``image`` goes through the rendition pipeline.
IMAGE_MODELS = (ItemImage, Category, SiteImage, TeamMember)


def _for_image_models(signal):
    def register(handler):
        for model in IMAGE_MODELS:
            signal.connect(handler, sender=model, dispatch_uid=f"{handler.__name__}-{model}")
        return handler

    return register


@_for_image_models(pre_save)
def strip_metadata_on_upload(sender, instance, **kwargs):
    """Strip EXIF and GPS from a new upload before the original is written to storage."""
    file_hash = images.strip_upload_metadata(instance)
    if file_hash and hasattr(instance, "source_hash") and not instance.source_hash:
        instance.source_hash = file_hash


@receiver(post_save, sender=Package)
@receiver(post_delete, sender=Package)
@receiver(post_save, sender=PackageItem)
@receiver(post_delete, sender=PackageItem)
@receiver(post_save, sender=ItemImage)
@receiver(post_delete, sender=ItemImage)
def refresh_section_flags(sender, **kwargs):
    """Packages or photos changed, so the nav may need to show or hide a section."""
    transaction.on_commit(clear_section_flags)


@_for_image_models(post_save)
def queue_image_processing(sender, instance, **kwargs):
    """Mark renditions stale and queue the task whenever the uploaded file changes.

    Inside ``images.processing_inline()`` the caller processes the image itself, so
    nothing is queued.
    """
    if instance.image.name == (getattr(instance, "_loaded_image_name", None) or ""):
        return
    instance._loaded_image_name = instance.image.name
    if not instance.image:
        images.delete_renditions(instance)
        sender.objects.filter(pk=instance.pk).update(
            renditions=[], renditions_ready=False, placeholder=""
        )
        return
    sender.objects.filter(pk=instance.pk).update(renditions_ready=False)
    instance.renditions_ready = False
    if images.is_processing_inline():
        return
    label = instance._meta.label_lower
    transaction.on_commit(lambda: process_image.delay(label, instance.pk))


@_for_image_models(post_delete)
def delete_image_files(sender, instance, **kwargs):
    """Remove the original and its renditions from storage with the row."""
    images.delete_renditions(instance)
    if instance.image:
        instance.image.storage.delete(instance.image.name)
