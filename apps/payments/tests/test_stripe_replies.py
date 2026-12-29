"""Stripe's API replies are not dicts: they become plain dicts as they arrive, whoever asks."""

import json
from datetime import timedelta
from decimal import Decimal
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import pytest
import stripe
from django.urls import reverse
from django.utils import timezone

from apps.bookings.models import Booking
from apps.payments import tasks
from apps.payments.models import Payment
from apps.payments.services import stripe as stripe_service
from apps.payments.tests import helpers
from apps.payments.tests.helpers import held_booking, pay, start_checkout

pytestmark = pytest.mark.django_db

D = Decimal
CAUTION = Payment.Kind.CAUTION_REFUND


@pytest.fixture
def paid(client):
    """A booking paid in full by card: $200 rental and $75 caution."""
    booking = held_booking(total="200.00", caution_fee="75.00")
    return booking, pay(client, booking, Payment.Kind.FULL)


def make_old(payment, **age):
    """Move a payment and its booking back in time, past any 'changed lately' cut-off."""
    then = timezone.now() - timedelta(**age)
    Payment.objects.filter(pk=payment.pk).update(created_at=then, updated_at=then)
    Booking.objects.filter(pk=payment.booking_id).update(updated_at=then)


def test_the_fakes_answer_with_real_stripe_objects(paid, sessions, refunds, intents):
    """If a fake returned a dict, the tests would pass on code that crashes in production."""
    booking, payment = paid
    refunds.add(payment, "10.00", kind=CAUTION)
    page = refunds.list(payment_intent=payment.stripe_payment_intent_id)
    [listed] = page.auto_paging_iter()
    replies = [
        sessions.create(metadata={}),
        sessions.retrieve(payment.stripe_checkout_session_id),
        refunds.create(payment_intent="pi_x", amount=100, metadata={}),
        refunds.retrieve(refunds.refunds[0]["id"]),
        intents.retrieve("pi_x"),
        page,
        listed,
        listed["metadata"],
    ]

    for reply in replies:
        assert isinstance(reply, stripe.StripeObject)
        with pytest.raises(AttributeError):
            reply.get("id")


class CannedStripe(stripe.HTTPClient):
    """Answers the real library's HTTP requests with JSON, by method and path."""

    name = "canned"

    def __init__(self, answers):
        super().__init__()
        self.answers = answers
        self.requests = []

    def request(self, method, url, headers, post_data=None, **kwargs):
        parts = urlsplit(url)
        query = parse_qs(parts.query)
        self.requests.append((method, parts.path, query, headers["Authorization"]))
        answer = self.answers[method, parts.path]
        body = answer(query) if callable(answer) else answer
        return json.dumps(body), 200, {}


def test_every_reply_from_the_library_itself_arrives_as_a_plain_dict(paid):
    """Nothing of the library is faked here but the network, list paging included."""
    _, payment = paid
    metadata = {"kind": CAUTION.value, "entry_id": "7"}
    refund = {"id": "re_1", "object": "refund", "status": "succeeded", "metadata": metadata}
    session = {"id": "cs_1", "object": "checkout.session", "metadata": metadata}
    intent = {"id": "pi_1", "object": "payment_intent", "metadata": metadata}

    def refund_pages(query):
        first = "starting_after" not in query
        return {
            "object": "list",
            "url": "/v1/refunds",
            "has_more": first,
            "data": [refund if first else {**refund, "id": "re_2"}],
        }

    network = CannedStripe(
        {
            ("get", "/v1/checkout/sessions/cs_1"): session,
            ("post", "/v1/checkout/sessions"): session,
            ("get", "/v1/payment_intents/pi_1"): intent,
            ("get", "/v1/refunds/re_1"): refund,
            ("post", "/v1/refunds"): refund,
            ("get", "/v1/refunds"): refund_pages,
        }
    )
    with (
        mock.patch.object(stripe, "default_http_client", network),
        mock.patch.object(stripe.checkout, "Session", helpers._Session),
    ):
        listed = stripe_service._list_refunds(payment)
        replies = [
            stripe_service._retrieve_session("cs_1"),
            stripe_service._create_session(mode="payment"),
            stripe_service._retrieve_intent("pi_1"),
            stripe_service._retrieve_refund("re_1"),
            stripe_service._create_refund(payment_intent="pi_1", amount=100),
            *listed,
        ]

    assert [item["id"] for item in listed] == ["re_1", "re_2"]
    for reply in replies:
        assert type(reply) is dict
        assert type(reply["metadata"]) is dict
        assert reply["metadata"].get("entry_id") == "7"
    first_page, second_page = network.requests[:2]
    assert first_page[2]["payment_intent"] == [payment.stripe_payment_intent_id]
    assert second_page[2]["starting_after"] == ["re_1"]
    assert {authorization for *_, authorization in network.requests} == {"Bearer sk_test_fake"}


def test_reusing_an_open_checkout_returns_a_plain_dict(sessions):
    booking = held_booking(total="200.00")
    first = stripe_service.create_checkout_session(booking, Payment.Kind.FULL, **helpers.URLS)

    again = stripe_service.create_checkout_session(booking, Payment.Kind.FULL, **helpers.URLS)

    assert type(first) is dict and type(again) is dict
    assert again == first
    assert len(sessions.create_calls) == 1


def test_the_hourly_sync_records_refunds_made_in_the_stripe_dashboard(paid, refunds):
    """The webhook was missed: rental money and tagged caution are both picked up."""
    booking, payment = paid
    refunds.add(payment, "50.00")
    refunds.add(payment, "75.00", kind=CAUTION)

    assert tasks.sync_recent_paid_bookings() == 1
    assert tasks.sync_recent_paid_bookings() == 1

    payment.refresh_from_db()
    booking.refresh_from_db()
    assert payment.refunded_amount == D("50.00")
    assert booking.amount_paid == D("150.00")
    assert booking.payments.get(kind=CAUTION).amount == D("75.00")
    assert booking.caution_held == D("0.00")
    assert booking.needs_attention


def test_the_15_minute_sync_settles_a_refund_left_pending(paid, refunds):
    booking, payment = paid
    entry = Payment.objects.create(
        booking=booking,
        amount=D("75.00"),
        method=Payment.Method.CARD,
        kind=CAUTION,
        refund_of=payment,
    )
    refunds.add(payment, "75.00", kind=CAUTION)["metadata"]["entry_id"] = str(entry.pk)
    make_old(entry, minutes=stripe_service.SYNC_AFTER_MINUTES + 1)

    assert tasks.sync_stale_payments() == 1

    entry.refresh_from_db()
    assert entry.status == Payment.Status.SUCCEEDED
    assert entry.stripe_refund_id == refunds.refunds[0]["id"]


def test_the_15_minute_sync_leaves_a_clearing_ach_payment_pending_until_it_clears(
    client, sessions, refunds, intents
):
    """Finished at Stripe with its webhook missed, and the bank still working on it."""
    booking = held_booking(total="200.00")
    payment, _ = start_checkout(booking, Payment.Kind.FULL)
    session = sessions.complete(payment.stripe_checkout_session_id, "unpaid")
    make_old(payment, minutes=stripe_service.SYNC_AFTER_MINUTES + 1)

    for _ in range(2):
        assert tasks.sync_stale_payments() == 1
        payment.refresh_from_db()
        booking.refresh_from_db()
        assert payment.status == Payment.Status.PENDING
        assert payment.method == Payment.Method.ACH
        assert booking.amount_paid == D("0.00")

    intents.statuses[session["payment_intent"]] = "succeeded"
    assert tasks.sync_stale_payments() == 1

    payment.refresh_from_db()
    booking.refresh_from_db()
    assert payment.status == Payment.Status.SUCCEEDED
    assert booking.status == Booking.Status.PAID


def test_sync_with_stripe_in_the_staff_area_settles_payments_and_refunds(
    admin_client, paid, refunds
):
    booking, payment = paid
    refunds.add(payment, "50.00")

    response = admin_client.post(reverse("dashboard:booking_sync", args=[booking.pk]), follow=True)

    assert "Payments checked with Stripe." in response.content.decode()
    payment.refresh_from_db()
    assert payment.refunded_amount == D("50.00")
