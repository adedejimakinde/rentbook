"""Let Owner and Office see and update the items sourced from other vendors."""

from django.contrib.auth.management import create_permissions
from django.db import migrations

from apps.dashboard import roles


def grant(apps, schema_editor):
    for app_config in apps.get_app_configs():
        app_config.models_module = True
        create_permissions(app_config, apps=apps, verbosity=0)
        app_config.models_module = None
    group = apps.get_model("auth", "Group")
    permission = apps.get_model("auth", "Permission")
    found = [
        permission.objects.get(content_type__app_label=app_label, codename=codename)
        for app_label, codename in roles.SOURCING_PERMISSIONS
    ]
    for name in (roles.OWNER, roles.OFFICE):
        staff_group = group.objects.filter(name=name).first()
        if staff_group is not None:
            staff_group.permissions.add(*found)
    owner = group.objects.filter(name=roles.OWNER).first()
    if owner is not None:
        owner.permissions.add(
            *permission.objects.filter(
                content_type__app_label="bookings", content_type__model="sourcingneed"
            )
        )


class Migration(migrations.Migration):
    dependencies = [
        ("bookings", "0019_sourcing_need"),
        ("dashboard", "0003_owner_site_photos_and_team"),
    ]

    operations = [migrations.RunPython(grant, migrations.RunPython.noop)]
