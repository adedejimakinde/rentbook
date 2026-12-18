"""Fixtures for My bookings: fake Stripe and Twilio, and helpers to sign a customer in."""

import re
from datetime import datetime, time
from decimal import Decimal

import pytest
from django.core import mail
from django.urls import reverse

from apps.notifications.tests.conftest import clock, twilio  # noqa: F401
from apps.payments.tests.conftest import sessions, stripe_settings  # noqa: F401

ADA_EMAIL = "ada@example.com"
ADA_PHONE = "469-555-0101"
ADA_E164 = "+14695550101"
LINK = re.compile(r"https?://[^\s\"<>]+/my-bookings/link/([A-Za-z0-9_\-]+)/")


@pytest.fixture(autouse=True)
def site(settings):
    settings.SITE_URL = "https://rentals.example"
    settings.SALES_TAX_RATE = Decimal("0")
    settings.DEFAULT_FROM_EMAIL = "bookings@rentals.example"
    settings.BUSINESS_EMAIL = "owner@rentals.example"


@pytest.fixture
def daytime(clock):  # noqa: F811 (the imported clock fixture)
    """Noon business time today, outside the 9 pm to 8 am quiet hours for texts."""
    from django.utils import timezone

    clock.set(datetime.combine(timezone.localdate(), time(12, 0)))
    return clock


@pytest.fixture(autouse=True)
def jobs_run_at_commit(monkeypatch):
    """Hand queued jobs over at once, as if each request's transaction had committed.

    Tests wrap each case in a transaction that never commits, so on_commit
    callbacks would otherwise never run.
    """
    from types import SimpleNamespace

    from apps.core import queue

    monkeypatch.setattr(
        queue, "transaction", SimpleNamespace(on_commit=lambda job, robust=False: job())
    )


def tokens_in(text):
    return LINK.findall(text)


def emailed_tokens():
    return [token for message in mail.outbox for token in tokens_in(message.body)]


def sign_in(client, contact=ADA_EMAIL):
    """Ask for a link, open it and press Continue, as a customer would. Returns the response."""
    client.post(reverse("customers:sign_in"), {"contact": contact})
    token = emailed_tokens()[-1]
    url = reverse("customers:link", args=[token])
    client.get(url)
    return client.post(url)


@pytest.fixture
def signed_in(client, run_tasks):
    """A client signed in as Ada by email. Needs at least one of her bookings first."""

    def make(contact=ADA_EMAIL):
        response = sign_in(client, contact)
        assert response.status_code == 302, response.content.decode()[:300]
        return client

    return make
