"""Give the Owner group the permissions of the new site photo and team models."""

from django.contrib.auth.management import create_permissions
from django.db import migrations

from apps.dashboard import roles

MODELS = ("siteimage", "teammember")


def grant(apps, schema_editor):
    for app_config in apps.get_app_configs():
        app_config.models_module = True
        create_permissions(app_config, apps=apps, verbosity=0)
        app_config.models_module = None
    group = apps.get_model("auth", "Group")
    permission = apps.get_model("auth", "Permission")
    owner = group.objects.filter(name=roles.OWNER).first()
    if owner is not None:
        owner.permissions.add(
            *permission.objects.filter(content_type__app_label="core", content_type__model__in=MODELS)
        )


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0004_site_photos_team_and_photo_note"),
        ("dashboard", "0002_office_resolve_attention"),
    ]

    operations = [migrations.RunPython(grant, migrations.RunPython.noop)]
