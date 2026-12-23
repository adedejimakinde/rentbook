"""Who can sign in to the staff area: the staff groups decide it, not a separate tick box.

A person in Owner, Office or Crew has ``is_staff`` on; taking them out of the last of those
groups turns it off. Superusers are never changed. The signals in ``apps/dashboard/signals.py``
call this on every group change, and the People form calls it on save.
"""

from django.contrib.auth import get_user_model

from apps.dashboard import roles


def in_staff_group(user):
    return user.groups.filter(name__in=roles.STAFF_GROUPS).exists()


def sync(user):
    """Match one person's staff flag to their groups, in the database and on ``user``."""
    if not user.is_superuser:
        _set_staff(user, in_staff_group(user))


def sync_ids(user_ids):
    """``sync`` for several people, by id."""
    for user in get_user_model().objects.filter(pk__in=user_ids):
        sync(user)


def grant_if_in_group(user):
    """Undo an unticked staff flag on someone who is in a staff group."""
    if not user.is_superuser and in_staff_group(user):
        _set_staff(user, True)


def _set_staff(user, is_staff):
    if user.is_staff != is_staff:
        user.is_staff = is_staff
        user.save(update_fields=["is_staff"])


def normalise_username(username):
    return username.lower()
