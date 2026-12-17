"""Sign-in to My bookings by one-time link: expiry, single use, rate limits, no enumeration."""

from datetime import timedelta

import pytest
from django.core import mail
from django.urls import reverse
from django.utils import timezone

from apps.bookings.models import Booking
from apps.bookings.tests.factories import BookingFactory
from apps.customers.models import SignInLink
from apps.customers.services import signin
from apps.customers.tests.conftest import (
    ADA_E164,
    ADA_EMAIL,
    ADA_PHONE,
    emailed_tokens,
    sign_in,
    tokens_in,
)
from apps.notifications.models import SmsOptOut

pytestmark = pytest.mark.django_db
SIGN_IN = "/my-bookings/sign-in/"


def ada(**kwargs):
    return BookingFactory(
        email=kwargs.pop("email", ADA_EMAIL), phone=kwargs.pop("phone", ADA_PHONE), **kwargs
    )


def request_link(client, contact, **headers):
    return client.post(SIGN_IN, {"contact": contact}, **headers)


def link_url(token):
    return reverse("customers:link", args=[token])


# Asking for a link.


def test_a_matching_email_gets_a_link_by_email(client, run_tasks):
    ada()
    response = request_link(client, "  ADA@Example.com ")
    assert response.status_code == 302
    assert response["Location"] == reverse("customers:sent")
    (message,) = mail.outbox
    assert message.to == [ADA_EMAIL]
    assert len(tokens_in(message.body)) == 1
    (link,) = SignInLink.objects.all()
    assert link.channel == "email" and link.identifier == ADA_EMAIL


def test_the_answer_is_the_same_whether_or_not_the_email_has_bookings(client, run_tasks):
    ada()
    known = request_link(client, ADA_EMAIL)
    unknown = request_link(client, "nobody@example.com")
    assert known.status_code == unknown.status_code == 302
    assert known["Location"] == unknown["Location"]
    page = client.get(known["Location"]).content.decode()
    assert "If we found your bookings, we&#x27;ve sent a link" in page
    assert len(mail.outbox) == 1
    assert SignInLink.objects.count() == 1


def test_the_lookup_and_sending_happen_in_the_background(client, queued_tasks):
    ada()
    request_link(client, ADA_EMAIL)
    request_link(client, "nobody@example.com")
    queued = [args for name, args in queued_tasks if name == "customers.send_sign_in_link"]
    assert [args[:2] for args in queued] == [("email", ADA_EMAIL), ("email", "nobody@example.com")]
    assert mail.outbox == [] and not SignInLink.objects.exists()


def test_expired_holds_drafts_and_unknown_numbers_get_no_link(client, run_tasks):
    ada(status=Booking.Status.EXPIRED)
    ada(email="quote@example.com", status=Booking.Status.QUOTED)
    request_link(client, ADA_EMAIL)
    request_link(client, "quote@example.com")
    request_link(client, "214-555-0199")
    assert mail.outbox == []
    assert not SignInLink.objects.exists()


def test_a_phone_number_gets_a_text_when_the_booking_has_sms_consent(client, run_tasks, twilio):
    ada(sms_consent=True, phone="(469) 555-0101")
    request_link(client, "4695550101")
    (text,) = twilio.to(ADA_E164)
    assert tokens_in(text["body"])
    assert "works once" in text["body"]
    (message,) = mail.outbox
    assert message.to == [ADA_EMAIL]
    (link,) = SignInLink.objects.all()
    assert link.channel == "phone" and link.identifier == ADA_E164


def test_no_text_without_sms_consent_or_after_stop(client, run_tasks, twilio):
    ada(sms_consent=False)
    request_link(client, ADA_EMAIL)
    assert twilio.sent == []
    mail.outbox.clear()
    Booking.objects.update(sms_consent=True)
    SmsOptOut.objects.create(phone=ADA_E164, opted_out=True)
    request_link(client, ADA_EMAIL)
    assert twilio.sent == []
    assert len(mail.outbox) == 1


def test_an_email_sign_in_also_texts_the_consenting_phone(client, run_tasks, twilio):
    ada(sms_consent=True)
    request_link(client, ADA_EMAIL)
    assert len(twilio.to(ADA_E164)) == 1
    assert emailed_tokens() == tokens_in(twilio.to(ADA_E164)[0]["body"])


def test_bad_input_is_refused_without_queueing_anything(client, queued_tasks):
    for contact in ("", "not-an-email@", "12345"):
        response = request_link(client, contact)
        assert response.status_code == 422
    assert queued_tasks == []


# Rate limits.


def test_three_requests_per_email_every_15_minutes(client, run_tasks):
    ada()
    for _ in range(5):
        response = request_link(client, ADA_EMAIL, REMOTE_ADDR="10.0.0.1")
        assert response.status_code == 302
    assert len(mail.outbox) == 3


def test_the_email_limit_does_not_say_whether_the_email_exists(client, queued_tasks):
    for _ in range(5):
        response = request_link(client, "nobody@example.com")
        assert response.status_code == 302
        assert response["Location"] == reverse("customers:sent")
    assert len(queued_tasks) == 3


def test_the_phone_limit_counts_every_way_of_writing_the_number(client, run_tasks, twilio):
    ada(sms_consent=True)
    for number in ("469-555-0101", "(469) 555 0101", "+1 469 555 0101", "14695550101"):
        request_link(client, number)
    assert len(twilio.to(ADA_E164)) == 3


def test_ten_requests_per_ip_an_hour(client, queued_tasks):
    for number in range(10):
        response = request_link(client, f"person{number}@example.com", REMOTE_ADDR="10.0.0.9")
        assert response.status_code == 302
    blocked = request_link(client, "another@example.com", REMOTE_ADDR="10.0.0.9")
    assert blocked.status_code == 429
    assert "Too many sign-in requests" in blocked.content.decode()
    other_ip = request_link(client, "another@example.com", REMOTE_ADDR="10.0.0.10")
    assert other_ip.status_code == 302
    assert len(queued_tasks) == 11


def test_the_ip_comes_from_the_trusted_proxy_header_when_configured(client, settings, queued_tasks):
    settings.CLIENT_IP_HEADER = "CF-Connecting-IP"
    for number in range(10):
        request_link(client, f"p{number}@example.com", HTTP_CF_CONNECTING_IP="203.0.113.5")
    blocked = request_link(client, "p11@example.com", HTTP_CF_CONNECTING_IP="203.0.113.5")
    assert blocked.status_code == 429


def test_limits_expire(client, queued_tasks):
    from django.core.cache import cache

    for _ in range(3):
        request_link(client, "nobody@example.com")
    cache.clear()
    request_link(client, "nobody@example.com")
    assert len(queued_tasks) == 4


# Using the link.


def test_opening_the_link_does_not_use_it(client, run_tasks):
    ada()
    request_link(client, ADA_EMAIL)
    (token,) = emailed_tokens()
    for _ in range(3):
        page = client.get(link_url(token))
        assert page.status_code == 200
        assert "Continue to My bookings" in page.content.decode()
        assert page["Referrer-Policy"] == "no-referrer"
    assert SignInLink.objects.get().used_at is None
    assert not signin.identities(client)


def test_a_link_scanner_cannot_spend_the_link(client, run_tasks):
    from django.test import Client

    ada()
    request_link(client, ADA_EMAIL)
    (token,) = emailed_tokens()
    scanner = Client()
    assert scanner.get(link_url(token)).status_code == 200
    assert scanner.head(link_url(token)).status_code in (200, 405)
    assert client.post(link_url(token)).status_code == 302
    assert client.get(reverse("customers:home")).status_code == 200


def test_continue_signs_in_and_the_link_works_once(client, run_tasks):
    from django.test import Client

    ada()
    request_link(client, ADA_EMAIL)
    (token,) = emailed_tokens()
    response = client.post(link_url(token))
    assert response.status_code == 302 and response["Location"] == reverse("customers:home")
    again = Client().post(link_url(token))
    assert again.status_code == 410
    assert "already been used" in again.content.decode()
    assert Client().get(link_url(token)).status_code == 410


def test_a_link_expires_after_30_minutes(client, run_tasks):
    ada()
    request_link(client, ADA_EMAIL)
    (token,) = emailed_tokens()
    link = SignInLink.objects.get()
    assert link.expires_at - link.created_at <= timedelta(minutes=30, seconds=5)
    SignInLink.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
    assert client.get(link_url(token)).status_code == 410
    response = client.post(link_url(token))
    assert response.status_code == 410
    assert "expired" in response.content.decode()
    assert SignInLink.objects.get().used_at is None
    assert client.get(reverse("customers:home")).status_code == 302


def test_a_made_up_or_altered_token_is_refused(client, run_tasks):
    ada()
    request_link(client, ADA_EMAIL)
    (token,) = emailed_tokens()
    for bad in ("nonsense", token[:-1] + ("A" if token[-1] != "A" else "B"), "x" * 300):
        assert client.get(link_url(bad)).status_code == 404
        assert client.post(link_url(bad)).status_code == 404
    assert not signin.identities(client)


def test_only_a_hash_of_the_token_is_stored(client, run_tasks):
    ada()
    request_link(client, ADA_EMAIL)
    (token,) = emailed_tokens()
    link = SignInLink.objects.get()
    assert token not in link.token_hash and len(link.token_hash) == 64


def test_two_tabs_pressing_continue_at_once_sign_in_one(run_tasks, transactional_db):
    from django.test import Client

    from apps.payments.tests.helpers import run_together

    ada()
    Client().post(SIGN_IN, {"contact": ADA_EMAIL})
    (token,) = emailed_tokens()
    results = run_together(*(lambda: Client().post(link_url(token)).status_code,) * 2)
    assert sorted(results) == [302, 410]


# The session.


def test_signing_in_starts_a_new_session_that_lasts_7_days(client, run_tasks):
    ada()
    client.get("/")
    before = client.cookies.get("sessionid")
    before = before.value if before else None
    response = sign_in(client)
    assert response.status_code == 302
    assert client.cookies["sessionid"].value != before
    assert client.session.get_expiry_age() == 7 * 24 * 60 * 60


def test_after_7_days_the_customer_must_sign_in_again(client, run_tasks):
    ada()
    sign_in(client)
    session = client.session
    entries = session[signin.SESSION_KEY]
    entries[0]["at"] = (timezone.now() - timedelta(days=7, seconds=1)).timestamp()
    session[signin.SESSION_KEY] = entries
    session.save()
    response = client.get(reverse("customers:home"))
    assert response.status_code == 302
    assert response["Location"] == reverse("customers:sign_in")


def test_sign_out(client, run_tasks):
    ada()
    sign_in(client)
    client.post(reverse("customers:sign_out"))
    assert client.get(reverse("customers:home")).status_code == 302


def test_my_bookings_redirects_to_sign_in_when_signed_out(client):
    response = client.get(reverse("customers:home"))
    assert response.status_code == 302
    assert response["Location"] == reverse("customers:sign_in")


def test_sign_out_only_accepts_post(client):
    assert client.get(reverse("customers:sign_out")).status_code == 405
