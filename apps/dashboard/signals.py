"""Keep staff sign-in in step with the staff groups, wherever a change is made."""

from django.contrib.auth.models import Group, User
from django.db.models.signals import m2m_changed, post_delete, pre_delete, pre_save
from django.dispatch import receiver

from apps.dashboard import roles
from apps.dashboard.services import staff_access

CHANGED = ("post_add", "post_remove", "post_clear")


def _is_staff_group(group):
    return group.name in roles.STAFF_GROUPS


@receiver(m2m_changed, sender=User.groups.through, dispatch_uid="dashboard.sync_staff_flag")
def sync_staff_flag(sender, instance, action, reverse, pk_set, **kwargs):
    """Follow changes to staff groups, from either side (``user.groups``, ``group.user_set``).

    Changes that involve only other groups leave the flag alone. A clear does not say what it
    removed, so that is noted beforehand.
    """
    if action == "pre_clear":
        if reverse:
            instance._cleared_users = (
                list(instance.user_set.values_list("pk", flat=True))
                if _is_staff_group(instance)
                else []
            )
        else:
            instance._left_staff_group = staff_access.in_staff_group(instance)
    elif action not in CHANGED:
        return
    elif reverse:
        if _is_staff_group(instance):
            users = instance.__dict__.pop("_cleared_users", []) if pk_set is None else pk_set
            staff_access.sync_ids(users)
    elif pk_set is None:
        if instance.__dict__.pop("_left_staff_group", False):
            staff_access.sync(instance)
    elif Group.objects.filter(pk__in=pk_set, name__in=roles.STAFF_GROUPS).exists():
        staff_access.sync(instance)


@receiver(pre_delete, sender=Group, dispatch_uid="dashboard.note_group_members")
def note_group_members(sender, instance, **kwargs):
    """Deleting a group sends no membership signal, so remember who was in it."""
    if _is_staff_group(instance):
        instance._deleted_members = list(instance.user_set.values_list("pk", flat=True))


@receiver(post_delete, sender=Group, dispatch_uid="dashboard.sync_group_members")
def sync_group_members(sender, instance, **kwargs):
    staff_access.sync_ids(instance.__dict__.pop("_deleted_members", []))


@receiver(pre_save, sender=User, dispatch_uid="dashboard.lowercase_new_username")
def lowercase_new_username(sender, instance, raw=False, **kwargs):
    """New accounts get a lowercase username, ``createsuperuser`` included."""
    if instance._state.adding and not raw:
        instance.username = staff_access.normalise_username(instance.username)
