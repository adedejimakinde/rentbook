"""Settings switches on the More pages: each saves on tap, logged with who and when, owner only."""

import pytest
from django.urls import reverse

from apps.core import site_settings
from apps.core.models import SiteSettings, SiteSettingsChange

pytestmark = pytest.mark.django_db
URL = "dashboard:switch"


def post(client, name, on, **extra):
    data = {"switch": name}
    if on:
        data["on"] = "1"
    return client.post(reverse(URL), data, **extra)


def test_new_switches_have_the_agreed_defaults():
    row = site_settings.get()
    assert row.crew_sees_customer_phone is True
    assert row.crew_sees_money is False
    assert row.wind_alerts_enabled is True
    assert row.online_booking_enabled is True


def test_site_settings_shows_its_switches_in_order(owner_client):
    html = owner_client.get(reverse("dashboard:settings_site")).content.decode()
    labels = [
        "Online booking",
        "Deposits",
        "Hide stock from customers",
        "Alert me about items to source",
        "Card and bank transfer",
        "Zelle",
        "Promo codes",
        "Crew sees customer phone",
        "Crew sees money",
    ]
    positions = [html.index(f">{label}</span>") for label in labels]
    assert positions == sorted(positions)
    assert html.count('role="switch"') == 12


def test_messages_shows_texts_and_reminders(owner_client):
    html = owner_client.get(reverse("dashboard:messages")).content.decode()
    for label in ("Text messages", "WhatsApp", "Wind alerts", "Balance due", "Thank you"):
        assert f">{label}</span>" in html
    assert html.count('role="switch"') == 10


def test_every_switch_on_the_more_pages_can_be_set_and_none_is_missing():
    from apps.dashboard.services import switches

    assert switches.SWITCH_NAMES == set(site_settings.SWITCHES)
    boolean_fields = {
        field.name
        for field in SiteSettings._meta.fields
        if field.get_internal_type() == "BooleanField" and field.name != "flexible_instalments"
    }
    assert boolean_fields == set(site_settings.SWITCHES)


def test_a_switch_answers_htmx_with_its_own_page_of_switches(owner_client):
    response = post(owner_client, "zelle_enabled", False, HTTP_HX_REQUEST="true")
    html = response.content.decode()
    assert 'id="switches-site"' in html
    assert ">Zelle</span>" in html and ">Text messages</span>" not in html


def test_turning_a_switch_off_saves_logs_and_takes_effect(owner_client, owner):
    response = post(owner_client, "online_booking_enabled", False, HTTP_HX_REQUEST="true")
    assert response.status_code == 200
    assert not site_settings.online_booking_enabled()
    (change,) = SiteSettingsChange.objects.all()
    assert change.changed_by == owner
    assert change.changes == {"online_booking_enabled": [True, False]}
    assert change.created_at


def test_each_switch_can_be_turned_both_ways(owner_client):
    for name in site_settings.SWITCHES:
        current = getattr(SiteSettings.objects.get_or_create(pk=1)[0], name)
        post(owner_client, name, not current)
        assert getattr(SiteSettings.objects.get(pk=1), name) is (not current)


def test_setting_a_switch_to_its_current_value_logs_nothing(owner_client):
    post(owner_client, "crew_sees_customer_phone", True)
    assert not SiteSettingsChange.objects.exists()


def test_only_on_off_settings_can_be_set_this_way(owner_client):
    assert post(owner_client, "founder_name", False).status_code == 404
    assert post(owner_client, "deposit_percent", False).status_code == 404
    assert post(owner_client, "flexible_instalments", True).status_code == 404
    assert site_settings.get().flexible_instalments is False


def test_office_sees_no_switches_and_cannot_set_them(client, office):
    client.force_login(office)
    assert client.get(reverse("dashboard:settings_site")).status_code == 403
    more = client.get(reverse("dashboard:more")).content.decode()
    assert "Site settings" not in more and "Payment plan" not in more
    assert post(client, "crew_sees_money", True).status_code == 403
    assert site_settings.get().crew_sees_money is False


def test_crew_cannot_set_switches(crew_client):
    assert post(crew_client, "crew_sees_money", True).status_code == 403


def test_the_switch_change_shows_in_the_site_settings_history(owner_client):
    post(owner_client, "crew_sees_money", True)
    row = site_settings.get()
    page = owner_client.get(reverse("admin:core_sitesettings_change", args=[row.pk]))
    html = page.content.decode()
    assert "crew_sees_money: on" in html
    assert "Crew sees money" in html


def test_text_reminders_say_when_texting_is_not_set_up(owner_client, settings):
    settings.TWILIO_ACCOUNT_SID = ""
    html = owner_client.get(reverse("dashboard:messages")).content.decode()
    assert "Texting is not set up yet" in html


def test_the_change_shows_in_plain_words_on_site_settings(owner_client):
    post(owner_client, "crew_sees_money", True)
    html = owner_client.get(reverse("dashboard:settings_site")).content.decode()
    assert "Crew sees money on" in html
