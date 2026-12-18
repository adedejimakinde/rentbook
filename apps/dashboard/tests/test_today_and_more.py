"""Today, the tab bar, More and its sub-pages, and the confirm step on risky money forms."""

from datetime import timedelta

import pytest
from django.forms.models import model_to_dict
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.bookings.models import Booking
from apps.core import site_settings
from apps.core.models import SiteSettingsChange
from apps.dashboard import navigation
from apps.dashboard.forms import PaymentPlanForm
from apps.dashboard.services import today as today_service
from apps.dashboard.tests.conftest import make_booking
from apps.notifications.services import dispatch, reminders

pytestmark = pytest.mark.django_db
S = Booking.Status


@pytest.fixture
def office_client(office):
    client = Client()
    client.force_login(office)
    return client


def soon(days=10):
    return timezone.localdate() + timedelta(days=days)


def today_page(client):
    return client.get(reverse("dashboard:home")).content.decode()


# Today


def test_today_greets_by_first_name_with_the_date(owner_client):
    html = today_page(owner_client)
    assert "Amara" in html
    assert timezone.localdate().strftime("%A, %B") in html


def test_a_calm_page_when_nothing_needs_attention(owner_client):
    html = today_page(owner_client)
    assert "You're all caught up" in html
    assert "No deliveries or pickups today" in html


def test_today_has_three_numbers_for_the_week_and_nothing_else(owner_client):
    html = today_page(owner_client)
    for label in ("Bookings", "Money received", "Balance due"):
        assert f'app-stat-label">{label}<' in html
    assert html.count('class="app-stat"') == 3


def test_crew_go_to_their_runs_from_today(crew_client):
    response = crew_client.get(reverse("dashboard:home"))
    assert response.status_code == 302
    assert response["Location"] == reverse("dashboard:crew")


def test_a_flagged_booking_gets_one_card_with_one_action(owner_client):
    booking = make_booking(S.PAID, soon(), needs_attention=True)
    html = today_page(owner_client)
    section = html[html.index('id="needs-attention"') :]
    section = section[: section.index("</section>")]
    assert f"#{booking.pk}" in section
    assert section.count('class="att-card"') == 1
    assert "Mark resolved" in section


def test_an_overdue_balance_card_offers_the_balance_link(owner_client, monkeypatch):
    from apps.bookings.services import payment_terms

    monkeypatch.setattr(payment_terms, "is_overdue", lambda booking: True)
    booking = make_booking(
        S.DEPOSIT_PAID, soon(3), total="300.00", paid="100.00", needs_attention=True
    )
    cards = today_service.attention_cards()
    assert [(card.kind, card.booking.pk) for card in cards] == [("overdue", booking.pk)]
    assert cards[0].title == "Balance unpaid" and cards[0].action == "balance"
    html = today_page(owner_client)
    assert reverse("dashboard:booking_send_balance", args=[booking.pk]) in html


def test_sending_the_balance_link_from_today_updates_the_card(owner_client, monkeypatch):
    from apps.bookings.services import payment_terms

    monkeypatch.setattr(payment_terms, "is_overdue", lambda booking: True)
    monkeypatch.setattr(reminders, "send_balance_link", lambda booking: True)
    booking = make_booking(
        S.DEPOSIT_PAID, soon(3), total="300.00", paid="100.00", needs_attention=True
    )
    response = owner_client.post(
        reverse("dashboard:booking_send_balance", args=[booking.pk]),
        {"back": "today"},
        HTTP_HX_REQUEST="true",
    )
    html = response.content.decode()
    assert response.status_code == 200
    assert html.lstrip().startswith('<section id="needs-attention"')
    assert "Balance link sent." in html
    assert "<html" not in html


def test_a_hold_ending_soon_gets_a_card():
    booking = make_booking(S.HELD, soon(), hold_expires_at=timezone.now() + timedelta(hours=3))
    kinds = [(card.kind, card.booking.pk) for card in today_service.attention_cards()]
    assert ("hold", booking.pk) in kinds


def test_the_balance_link_is_sent_only_when_something_is_owed(monkeypatch):
    queued = []
    monkeypatch.setattr(dispatch, "queue", lambda b, kind, suffix: queued.append((kind, suffix)))
    owing = make_booking(S.DEPOSIT_PAID, soon(), total="300.00", paid="100.00")
    paid = make_booking(S.PAID, soon())
    assert reminders.send_balance_link(owing) is True
    assert reminders.send_balance_link(paid) is False
    assert len(queued) == 1 and queued[0][0] == "balance_due"
    assert queued[0][1].startswith("staff-")


def test_each_balance_link_is_a_new_message_not_a_duplicate(monkeypatch):
    queued = []
    monkeypatch.setattr(dispatch, "queue", lambda b, kind, suffix: queued.append(suffix))
    owing = make_booking(S.DEPOSIT_PAID, soon(), total="300.00", paid="100.00")
    reminders.send_balance_link(owing)
    reminders.send_balance_link(owing)
    assert len(set(queued)) == 2


# Tabs


def tab_keys(user):
    return [item.key for item in navigation.nav_items(user, "today")]


def test_the_owner_has_five_tabs(owner):
    assert tab_keys(owner) == ["today", "bookings", "calendar", "items", "more"]


def test_office_has_the_same_five_tabs(office):
    assert tab_keys(office) == ["today", "bookings", "calendar", "items", "more"]


def test_crew_have_today_bookings_and_more(crew):
    assert tab_keys(crew) == ["today", "bookings", "more"]
    assert navigation.nav_items(crew, "today")[0].url == reverse("dashboard:crew")


@pytest.mark.parametrize(
    ("url_name", "args", "tab"),
    [
        ("admin:bookings_booking_changelist", [], "bookings"),
        ("admin:catalogue_item_changelist", [], "items"),
        ("admin:catalogue_category_changelist", [], "items"),
        ("admin:core_sitesettings_changelist", [], "more"),
    ],
)
def test_admin_pages_mark_the_right_tab(owner_client, url_name, args, tab):
    response = owner_client.get(reverse(url_name, args=args), follow=True)
    html = response.content.decode()
    label = tab.title()
    active = html[html.index('class="tab" aria-current="page"') :]
    assert active[: active.index("</a>")].endswith(label)


# More


def more_links(client):
    return client.get(reverse("dashboard:more")).content.decode()


def test_the_owner_sees_every_group_on_more(owner_client):
    html = more_links(owner_client)
    for group in ("Business", "Website", "Messages", "People", "Money", "Help"):
        assert f">{group}<" in html
    for entry in navigation.MORE_ENTRIES:
        assert reverse(entry[3]) in html


def test_crew_see_only_help_on_more(crew_client):
    html = more_links(crew_client)
    assert reverse("dashboard:help") in html
    for name in ("settings_site", "money", "people", "delivery_areas"):
        assert reverse(f"dashboard:{name}") not in html


def test_office_sees_money_and_delivery_areas_but_not_settings_or_people(office_client):
    html = more_links(office_client)
    assert reverse("dashboard:money") in html and reverse("dashboard:delivery_areas") in html
    assert reverse("dashboard:settings_site") not in html
    assert reverse("dashboard:people") not in html


MORE_PAGES = [entry[3] for entry in navigation.MORE_ENTRIES]


@pytest.mark.parametrize("name", MORE_PAGES)
def test_every_more_page_opens_for_the_owner_with_a_back_link(owner_client, name):
    response = owner_client.get(reverse(name))
    assert response.status_code == 200
    assert reverse("dashboard:more") in response.content.decode()


@pytest.mark.parametrize("name", [n for n in MORE_PAGES if n != "dashboard:help"])
def test_crew_cannot_open_more_pages(crew_client, name):
    assert crew_client.get(reverse(name)).status_code == 403


def test_office_reads_delivery_areas_but_cannot_add(office_client, owner_client):
    office = office_client.get(reverse("dashboard:delivery_areas")).content.decode()
    owner = owner_client.get(reverse("dashboard:delivery_areas")).content.decode()
    add = reverse("admin:bookings_deliveryzone_add")
    assert add in owner and add not in office


def test_help_has_six_tasks(owner_client):
    html = owner_client.get(reverse("dashboard:help")).content.decode()
    assert html.count('<details class="app-section app-card app-card-pad"') == 6


def plan_data(**changes):
    row = site_settings.get()
    data = {
        key: value
        for key, value in model_to_dict(row, fields=PaymentPlanForm.Meta.fields).items()
        if value is not None
    }
    data["flexible_instalments"] = "on" if data.pop("flexible_instalments", False) else ""
    if not data["flexible_instalments"]:
        data.pop("flexible_instalments")
    data.update(changes)
    return data


def test_the_payment_plan_saves_and_logs_who_changed_it(owner_client, owner):
    old = site_settings.get().balance_due_days
    response = owner_client.post(
        reverse("dashboard:settings_payment_plan"), plan_data(balance_due_days=old + 3)
    )
    assert response.status_code == 302
    assert site_settings.get().balance_due_days == old + 3
    change = SiteSettingsChange.objects.get()
    assert change.changed_by == owner
    assert change.changes["balance_due_days"] == [str(old), str(old + 3)]


def test_saving_the_payment_plan_unchanged_logs_nothing(owner_client):
    response = owner_client.post(
        reverse("dashboard:settings_payment_plan"), plan_data(), follow=True
    )
    assert "Nothing changed." in response.content.decode()
    assert not SiteSettingsChange.objects.exists()


def test_office_cannot_save_settings(office_client):
    url = reverse("dashboard:settings_payment_plan")
    assert office_client.post(url, plan_data()).status_code == 403


def test_the_owner_edits_the_instagram_link_and_the_site_shows_it(owner_client, client):
    url = "https://www.instagram.com/atglace.events"
    html = owner_client.get(reverse("dashboard:contacts")).content.decode()
    assert 'name="instagram_url"' in html and "Save changes" in html

    response = owner_client.post(reverse("dashboard:contacts"), {"instagram_url": url}, follow=True)
    assert "Contacts saved." in response.content.decode()
    assert site_settings.get().instagram_url == url
    change = SiteSettingsChange.objects.get()
    assert change.changes == {"instagram_url": ["", url]}
    assert f'href="{url}"' in response.content.decode()
    assert f'href="{url}"' in client.get("/").content.decode()


def test_clearing_the_instagram_link_hides_it(owner_client):
    row = site_settings.get()
    row.instagram_url = "https://www.instagram.com/atglace.events"
    row.save()
    owner_client.post(reverse("dashboard:contacts"), {"instagram_url": ""})
    assert site_settings.get().instagram_url == ""
    html = owner_client.get(reverse("dashboard:contacts")).content.decode()
    assert "Not set" in html


def test_a_bad_instagram_link_is_refused(owner_client):
    response = owner_client.post(reverse("dashboard:contacts"), {"instagram_url": "not a link"})
    assert response.status_code == 200
    assert site_settings.get().instagram_url == ""
    assert not SiteSettingsChange.objects.exists()


def test_office_cannot_change_contacts(office_client):
    html = office_client.get(reverse("dashboard:contacts")).content.decode()
    assert 'name="instagram_url"' not in html
    url = reverse("dashboard:contacts")
    assert office_client.post(url, {"instagram_url": "https://x.com"}).status_code == 403


def test_the_switch_view_refuses_names_that_are_not_switches(owner_client):
    response = owner_client.post(
        reverse("dashboard:switch"), {"name": "deposit_percent", "value": "on"}
    )
    assert response.status_code == 404


# Confirm before money leaves


def ledger(client, booking, action):
    url = reverse("admin:bookings_booking_ledger", args=[booking.pk, action])
    return client.get(url).content.decode()


@pytest.mark.parametrize(
    ("action", "question"),
    [
        ("rental-refund", "Send this refund?"),
        ("caution-refund", "Return this caution deposit?"),
        ("cancel", "Cancel this booking?"),
    ],
)
def test_refunds_and_cancelling_ask_first(owner_client, action, question):
    booking = make_booking(S.PAID, soon(), caution_fee="50.00", caution_paid="50.00")
    assert f'data-confirm="{question}"' in ledger(owner_client, booking, action)


def test_recording_a_payment_does_not_ask_first(owner_client):
    booking = make_booking(S.DEPOSIT_PAID, soon(), total="300.00", paid="100.00")
    assert "data-confirm=" not in ledger(owner_client, booking, "record-payment")


def test_the_ledger_form_goes_back_to_the_staff_booking_screen(owner_client):
    booking = make_booking()
    html = ledger(owner_client, booking, "resolve-attention")
    assert reverse("dashboard:booking", args=[booking.pk]) in html


def test_admin_edit_pages_keep_the_tab_bar(owner_client):
    booking = make_booking()
    html = owner_client.get(
        reverse("admin:bookings_booking_change", args=[booking.pk])
    ).content.decode()
    assert '<nav class="tabbar" aria-label="Main">' in html
