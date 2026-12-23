"""Let everyone already in a staff group sign in to the staff area."""

from django.db import migrations

STAFF_GROUPS = ("Owner", "Office", "Crew")


def set_staff_flag(apps, schema_editor):
    user = apps.get_model("auth", "User")
    members = user.objects.filter(groups__name__in=STAFF_GROUPS).values("pk")
    user.objects.filter(pk__in=members, is_staff=False, is_superuser=False).update(is_staff=True)


class Migration(migrations.Migration):
    dependencies = [
        ("auth", "0012_alter_user_first_name_max_length"),
        ("dashboard", "0004_owner_and_office_sourcing"),
    ]

    operations = [migrations.RunPython(set_staff_flag, migrations.RunPython.noop)]
