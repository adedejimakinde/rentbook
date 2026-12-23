"""Adding and changing people: the staff flag, usernames and sign-in."""

import importlib

import pytest
from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.messages import get_messages
from django.test import Client
from django.urls import reverse

from apps.dashboard import roles

from .conftest import staff

pytestmark = pytest.mark.django_db
User = get_user_model()
PASSWORD = "sunny-tent-4821"  # noqa: S105


def group(name):
    return Group.objects.get_or_create(name=name)[0]


def change_url(user):
    return reverse("admin:auth_user_change", args=[user.pk])


def add_person(client, username):
    response = client.post(
        reverse("admin:auth_user_add"),
        {
            "username": username,
            "usable_password": "true",
            "password1": PASSWORD,
            "password2": PASSWORD,
        },
    )
    assert response.status_code == 302, response.context["adminform"].form.errors
    return response


def save_person(client, user, groups=(), **changes):
    """Post the person form as the browser would, with the current values plus ``changes``."""
    user.refresh_from_db()
    data = {
        "username": user.username,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "email": user.email,
        "date_joined_0": user.date_joined.strftime("%Y-%m-%d"),
        "date_joined_1": user.date_joined.strftime("%H:%M:%S"),
        "groups": [group(name).pk for name in groups],
        **{name: "on" for name in ("is_active", "is_staff", "is_superuser") if getattr(user, name)},
        **changes,
    }
    data = {name: value for name, value in data.items() if value is not None}
    response = client.post(change_url(user), data)
    user.refresh_from_db()
    return response


def sign_in(username, password=PASSWORD):
    """Use the real staff sign-in page. Returns whether it let the person in."""
    client = Client()
    response = client.post(
        reverse("admin:login"),
        {"username": username, "password": password, "next": reverse("dashboard:more")},
    )
    if response.status_code == 302:
        assert client.get(reverse("dashboard:more")).status_code == 200
        return True
    assert "Please enter the correct username and password" in response.content.decode()
    return False


def message_texts(response):
    return [str(message) for message in get_messages(response.wsgi_request)]


@pytest.mark.parametrize("role", roles.STAFF_GROUPS)
def test_a_person_added_to_a_staff_group_can_sign_in_until_removed(owner_client, role):
    add_person(owner_client, "joy")
    joy = User.objects.get(username="joy")
    assert not joy.is_staff
    assert not sign_in("joy")

    assert save_person(owner_client, joy, [role]).status_code == 302
    assert joy.is_staff
    assert sign_in("joy")

    # The form still posts the staff box ticked, as a browser would.
    assert save_person(owner_client, joy, []).status_code == 302
    assert not joy.is_staff
    assert not sign_in("joy")


def test_moving_between_staff_groups_keeps_access(owner_client, crew):
    save_person(owner_client, crew, ["Office"])
    assert crew.is_staff


def test_unticking_the_staff_box_does_not_lock_out_a_group_member(owner_client, crew):
    save_person(owner_client, crew, ["Crew"], is_staff=None)
    assert crew.is_staff


def test_leaving_one_of_two_staff_groups_keeps_access(crew):
    crew.groups.add(group("Office"))
    crew.groups.remove(group("Crew"))
    crew.refresh_from_db()
    assert crew.is_staff


@pytest.mark.parametrize(
    "remove",
    [
        lambda user, crew: user.groups.remove(crew),
        lambda user, crew: user.groups.clear(),
        lambda user, crew: user.groups.set([]),
        lambda user, crew: crew.user_set.remove(user),
        lambda user, crew: crew.user_set.clear(),
        lambda user, crew: crew.delete(),
    ],
    ids=["remove", "clear", "set", "reverse-remove", "reverse-clear", "delete-group"],
)
def test_every_way_out_of_the_last_staff_group_removes_access(crew, remove):
    remove(crew, group("Crew"))
    crew.refresh_from_db()
    assert not crew.is_staff


def test_adding_from_the_group_side_gives_access():
    joy = User.objects.create_user("joy")
    group("Crew").user_set.add(joy)
    joy.refresh_from_db()
    assert joy.is_staff


def test_a_later_save_of_the_same_object_keeps_access():
    joy = User.objects.create_user("joy")
    joy.groups.add(group("Crew"))
    joy.save()
    joy.refresh_from_db()
    assert joy.is_staff


def test_other_groups_do_not_change_access():
    volunteers = group("Volunteers")
    joy = User.objects.create_user("joy")
    joy.groups.add(volunteers)
    joy.refresh_from_db()
    assert not joy.is_staff

    bookkeeper = staff("bola")
    for change in (
        lambda: bookkeeper.groups.add(volunteers),
        lambda: bookkeeper.groups.clear(),
        lambda: volunteers.user_set.add(bookkeeper),
        lambda: volunteers.user_set.clear(),
    ):
        change()
        bookkeeper.refresh_from_db()
        assert bookkeeper.is_staff


@pytest.mark.parametrize("is_staff", [True, False])
def test_superusers_are_never_changed(is_staff):
    root = staff("root", superuser=True)
    User.objects.filter(pk=root.pk).update(is_staff=is_staff)
    root.refresh_from_db()
    for change in (lambda: root.groups.add(group("Owner")), lambda: root.groups.clear()):
        change()
        root.refresh_from_db()
        assert root.is_staff is is_staff


def test_usernames_are_saved_in_lowercase(owner_client):
    add_person(owner_client, "Joy")
    joy = User.objects.get(username="joy")
    save_person(owner_client, joy, ["Crew"], username="JoyA")
    assert joy.username == "joya"
    assert User.objects.create_superuser("Root").username == "root"


def test_a_username_that_differs_only_by_case_is_refused(owner_client, crew):
    User.objects.filter(pk=crew.pk).update(username="Tunde")
    response = owner_client.post(
        reverse("admin:auth_user_add"),
        {
            "username": "tunde",
            "usable_password": "true",
            "password1": PASSWORD,
            "password2": PASSWORD,
        },
    )
    assert "already exists" in response.content.decode()
    joy = staff("joy", "Crew")
    response = save_person(owner_client, joy, ["Crew"], username="TUNDE")
    assert "already exists" in response.content.decode()
    assert joy.username == "joy"


@pytest.mark.parametrize("stored", ["joy", "Joy"])
@pytest.mark.parametrize("typed", ["joy", "Joy", "JOY"])
def test_sign_in_ignores_capitals_in_the_username(stored, typed):
    joy = staff("joy", "Crew")
    User.objects.filter(pk=joy.pk).update(username=stored)
    assert sign_in(typed, "pw")
    assert not sign_in(typed, "PW")


def test_older_accounts_that_differ_only_by_case_stay_separate():
    lower, upper = staff("joy", "Crew"), staff("other", "Crew")
    upper.set_password(PASSWORD)
    upper.username = "Joy"
    upper.save()
    assert sign_in("joy", "pw") and sign_in("Joy", PASSWORD)
    assert not sign_in("Joy", "pw")
    assert not sign_in("JOY", "pw")
    assert lower.pk != upper.pk


def test_saving_a_person_confirms_the_exact_username(owner_client):
    response = add_person(owner_client, "Joy")
    page = owner_client.get(response.url).content.decode()
    assert "Saved. Username: joy (can&#x27;t sign in until you add them to" in page

    joy = User.objects.get(username="joy")
    response = save_person(owner_client, joy, ["Crew"])
    page = owner_client.get(response.url, follow=True).content.decode()
    assert "Saved. Username: joy (they sign in with this name)." in page

    response = save_person(owner_client, joy, ["Crew"], is_active=None)
    assert "Saved. Username: joy (can't sign in: not active)." in message_texts(response)


def test_migration_turns_on_the_flag_for_existing_group_members():
    members = [staff(name.lower(), name) for name in roles.STAFF_GROUPS]
    outsider = User.objects.create_user("outsider")
    outsider.groups.add(group("Volunteers"))
    root = staff("root", "Owner", superuser=True)
    User.objects.update(is_staff=False)

    migration = importlib.import_module("apps.dashboard.migrations.0005_staff_flag_for_groups")
    migration.set_staff_flag(apps, None)

    for member in members:
        member.refresh_from_db()
        assert member.is_staff
    for unchanged in (outsider, root):
        unchanged.refresh_from_db()
        assert not unchanged.is_staff
