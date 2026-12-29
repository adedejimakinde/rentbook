"""Every parameter sent to Stripe is one the installed library lists, nested ones included."""

import pytest

from apps.payments.models import Payment
from apps.payments.tests.helpers import held_booking, start_checkout

pytestmark = pytest.mark.django_db


def test_checkout_sends_only_parameters_the_library_lists():
    """The fake refuses any other. The caution fee adds the second line item."""
    booking = held_booking(total="200.00", caution_fee="75.00")

    _, sent = start_checkout(booking, Payment.Kind.FULL)

    assert sent["allowed_payment_method_types"] == ["card", "us_bank_account"]
    amounts = [line["price_data"]["unit_amount"] for line in sent["line_items"]]
    assert amounts == [20000, 7500]
    assert sent["payment_intent_data"] == {"metadata": sent["metadata"]}


def line_item(**price_data):
    return {"line_items": [{"quantity": 1, "price_data": {"currency": "usd", **price_data}}]}


@pytest.mark.parametrize(
    ("params", "refused"),
    [
        ({"payment_method_types": ["card"]}, "payment_method_types"),
        ({"line_items": [{"amount": 100}]}, "line_items[0][amount]"),
        (line_item(amount=100), "line_items[0][price_data][amount]"),
        (
            line_item(product_data={"title": "Tent"}),
            "line_items[0][price_data][product_data][title]",
        ),
        ({"payment_intent_data": {"reference": "7"}}, "payment_intent_data[reference]"),
    ],
)
def test_the_fake_checkout_refuses_an_unlisted_parameter(sessions, params, refused):
    with pytest.raises(AssertionError) as error:
        sessions.create(api_key="sk_test_fake", metadata={}, **params)

    assert str(error.value) == f"SessionCreateParams does not list: {refused}"
    assert sessions.create_calls == []


def test_the_fake_refunds_refuse_an_unlisted_parameter(refunds):
    with pytest.raises(AssertionError, match="RefundCreateParams does not list: note"):
        refunds.create(payment_intent="pi_x", amount=100, metadata={}, note="Rain")
    with pytest.raises(AssertionError, match="RefundListParams does not list: status"):
        refunds.list(payment_intent="pi_x", status="succeeded")

    assert refunds.refunds == []


def test_the_fakes_accept_request_options_and_any_metadata(sessions, refunds):
    options = {"api_key": "sk_test_fake", "idempotency_key": "key-1"}

    sessions.create(metadata={"anything": "1"}, **options)
    refunds.create(payment_intent="pi_x", amount=100, metadata={"anything": "1"}, **options)

    assert len(refunds.list(payment_intent="pi_x", api_key="sk_test_fake")["data"]) == 1
