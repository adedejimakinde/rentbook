"""My bookings pages: a customer only ever sees and acts on their own bookings."""

from datetime import date, datetime, time, timedelta
from decimal import Decimal

import pytest
from django.core import mail
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.bookings.models import Booking, BookingRequest
from apps.bookings.services import cart as cart_service
from apps.bookings.tests.factories import BookingPackageFactory, PackageFactory
from apps.bookings.tests.helpers import add_payment, booking_worth
from apps.core import site_settings
from apps.customers.tests.conftest import ADA_EMAIL, ADA_PHONE
from apps.invoices.services import issuing
from apps.payments.models import Payment

pytestmark = pytest.mark.django_db
S = Booking.Status
D = Decimal
TODAY = timezone.localdate()


def booking(status=S.DEPOSIT_PAID, *, total="400.00", paid="200.00", **kwargs):
    kwargs.setdefault("email", ADA_EMAIL)
    kwargs.setdefault("phone", ADA_PHONE)
    kwargs.setdefault("event_date", TODAY + timedelta(days=30))
    made = booking_worth(total, status, **kwargs)
    if D(paid):
        add_payment(made, paid, received_at=timezone.now(), reference="ZEL-1")
    return made


def others_booking(**kwargs):
    return booking(email="grace@example.com", phone="214-555-0199", **kwargs)


def detail_url(made):
    return reverse("customers:detail", args=[made.pk])


def html(response):
    return response.content.decode()


# Only their own bookings.


def test_the_list_shows_only_bookings_made_with_the_verified_email(signed_in):
    mine = booking()
    other = others_booking()
    client = signed_in()
    page = html(client.get(reverse("customers:home")))
    assert f"Booking #{mine.pk}" in page
    assert f"Booking #{other.pk}" not in page


def test_another_customers_booking_is_not_found_on_every_page(signed_in):
    booking()
    other = others_booking()
    issuing.issue_booking_invoice(other.pk)
    invoice = other.invoices.get()
    client = signed_in()
    for response in (
        client.get(detail_url(other)),
        client.get(reverse("customers:document", args=[other.pk, invoice.number])),
        client.post(reverse("customers:book_again", args=[other.pk])),
        client.post(
            reverse("customers:request", args=[other.pk, "change"]), {"change-message": "x"}
        ),
        client.post(
            reverse("customers:request", args=[other.pk, "cancel"]), {"cancel-message": "x"}
        ),
    ):
        assert response.status_code == 404
    assert not BookingRequest.objects.exists()
    assert cart_service.get_lines(client) == []


def test_a_document_of_another_booking_cannot_be_fetched_through_my_own(signed_in):
    mine = booking()
    other = others_booking()
    issuing.issue_booking_invoice(other.pk)
    number = other.invoices.get().number
    client = signed_in()
    url = reverse("customers:document", args=[mine.pk, number])
    assert client.get(url).status_code == 404


def test_email_matches_ignore_case_but_not_lookalikes(signed_in):
    upper = booking(email="ADA@EXAMPLE.COM")
    lookalike = booking(email="ada@example.com.evil.test")
    client = signed_in()
    page = html(client.get(reverse("customers:home")))
    assert f"Booking #{upper.pk}" in page
    assert f"Booking #{lookalike.pk}" not in page


def test_signed_in_by_phone_shows_bookings_with_that_phone_only(signed_in, twilio):
    by_phone = booking(email="work@example.com", phone="(469) 555-0101", sms_consent=True)
    same_email_other_phone = booking(phone="214-555-0177")
    client = signed_in("469 555 0101")
    page = html(client.get(reverse("customers:home")))
    assert f"Booking #{by_phone.pk}" in page
    assert f"Booking #{same_email_other_phone.pk}" not in page
    assert client.get(detail_url(same_email_other_phone)).status_code == 404


def test_signing_in_with_both_shows_both(signed_in, twilio):
    by_email = booking(phone="214-555-0177")
    by_phone = booking(email="work@example.com", sms_consent=True)
    client = signed_in()
    client = signed_in(ADA_PHONE)
    page = html(client.get(reverse("customers:home")))
    assert f"Booking #{by_email.pk}" in page and f"Booking #{by_phone.pk}" in page


def test_staff_drafts_and_lapsed_holds_are_hidden(signed_in):
    booking()
    quote = booking(S.QUOTED, paid="0.00")
    expired = booking(S.EXPIRED, paid="0.00")
    client = signed_in()
    page = html(client.get(reverse("customers:home")))
    assert f"Booking #{quote.pk}" not in page and f"Booking #{expired.pk}" not in page
    assert client.get(detail_url(quote)).status_code == 404


def test_crew_and_owner_permissions_are_unchanged(signed_in, admin_client):
    made = booking()
    assert (
        admin_client.get(reverse("admin:bookings_booking_change", args=[made.pk])).status_code
        == 200
    )
    client = signed_in()
    assert client.get(reverse("admin:bookings_booking_change", args=[made.pk])).status_code == 302


# The list.


def test_upcoming_and_past_cards(signed_in):
    soon = booking(
        event_date=TODAY + timedelta(days=5),
        delivery_time=time(9, 30),
        pickup_time=time(18, 0),
        delivery_address="12 Elm St\nDallas, TX 75201",
    )
    done = booking(S.RETURNED, event_date=TODAY - timedelta(days=20), total="100.00", paid="100.00")
    cancelled = booking(S.CANCELLED, event_date=TODAY + timedelta(days=40), paid="0.00")
    client = signed_in()
    page = html(client.get(reverse("customers:home")))
    upcoming = page[page.index("upcoming-heading") : page.index("past-heading")]
    past = page[page.index("past-heading") :]
    assert f"Booking #{soon.pk}" in upcoming
    assert "Delivery 9:30 AM" in upcoming and "Pickup 6:00 PM" in upcoming
    assert "12 Elm St" in upcoming and "Deposit paid" in upcoming
    assert f"Booking #{done.pk}" in past and "Completed" in past
    assert f"Booking #{cancelled.pk}" in past and "Cancelled" in past


def test_the_list_uses_few_queries(signed_in):
    for _ in range(8):
        booking()
    client = signed_in()
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse("customers:home"))
    assert response.status_code == 200
    assert len(queries) <= 6, [q["sql"][:120] for q in queries.captured_queries]


def test_header_and_footer_link_to_my_bookings(client):
    page = html(client.get("/"))
    header = page[page.index("<header") : page.index("</header>")]
    footer = page[page.index("<footer") : page.index("</footer>")]
    assert reverse("customers:home") in header and reverse("customers:home") in footer


# The detail page.


def test_detail_shows_paid_left_due_and_pay_balance(signed_in):
    made = booking(balance_due_date=TODAY + timedelta(days=23))
    client = signed_in()
    page = html(client.get(detail_url(made)))
    assert "$400.00" in page and "$200.00" in page
    assert (TODAY + timedelta(days=23)).strftime("%b") in page
    assert "/payments/balance/" in page
    assert "Pay balance $200.00" in page


def test_the_pay_balance_button_opens_the_existing_balance_page(signed_in):
    made = booking()
    client = signed_in()
    page = html(client.get(detail_url(made)))
    start = page.index('href="/payments/balance/') + len('href="')
    url = page[start : page.index('"', start)]
    response = client.get(url)
    assert response.status_code == 200
    assert "Pay your balance" in html(response)


def test_no_pay_button_when_paid_held_or_clearing(signed_in):
    paid = booking(S.PAID, total="300.00", paid="300.00")
    held = booking(S.HELD, paid="0.00", hold_expires_at=timezone.now() + timedelta(hours=2))
    clearing = booking()
    add_payment(
        clearing,
        "200.00",
        status=Payment.Status.PENDING,
        method=Payment.Method.ACH,
        kind=Payment.Kind.BALANCE,
    )
    client = signed_in()
    for made in (paid, held, clearing):
        assert "/payments/balance/" not in html(client.get(detail_url(made)))
    assert "A bank payment is clearing" in html(client.get(detail_url(clearing)))


def test_overdue_balance_is_marked(signed_in):
    made = booking(balance_due_date=TODAY - timedelta(days=1))
    client = signed_in()
    assert "(overdue)" in html(client.get(detail_url(made)))


def test_invoices_and_receipts_download_from_my_bookings(signed_in):
    made = booking()
    issuing.issue_booking_invoice(made.pk)
    payment = made.payments.get()
    issuing.issue_receipt(payment.pk)
    client = signed_in()
    page = html(client.get(detail_url(made)))
    for document in made.invoices.all():
        url = reverse("customers:document", args=[made.pk, document.number])
        assert url in page
        response = client.get(url)
        assert response.status_code == 200
        assert response["Content-Type"] == "application/pdf"
        assert response.content.startswith(b"%PDF")


def test_caution_deposit_status(signed_in):
    due = booking(caution_fee="50.00")
    held = booking(caution_fee="50.00")
    add_payment(held, "0.00", caution="50.00", kind=Payment.Kind.BALANCE)
    none = booking()
    client = signed_in()
    assert "Due with your final payment" in html(client.get(detail_url(due)))
    assert "Held. Refunded after pickup" in html(client.get(detail_url(held)))
    assert "Refundable caution deposit" not in html(client.get(detail_url(none)))


def test_no_rental_agreement_section_until_agreements_exist(signed_in):
    made = booking()
    client = signed_in()
    assert "Rental agreement" not in html(client.get(detail_url(made)))


def test_detail_page_query_count(signed_in):
    made = booking()
    issuing.issue_booking_invoice(made.pk)
    client = signed_in()
    with CaptureQueriesContext(connection) as queries:
        assert client.get(detail_url(made)).status_code == 200
    assert len(queries) <= 18, [q["sql"][:120] for q in queries.captured_queries]


# Book again.


def test_book_again_puts_the_items_options_and_packages_back_in_the_cart(signed_in):
    made = booking()
    item_line = made.items.get()
    item_line.quantity = 3
    item_line.save()
    package = PackageFactory()
    BookingPackageFactory(booking=made, package=package, quantity=2, unit_price=D("100.00"))
    client = signed_in()
    response = client.post(reverse("customers:book_again", args=[made.pk]))
    assert response.status_code == 302 and response["Location"] == reverse("bookings:cart")
    lines = {
        (line["kind"], line["id"]): line["quantity"] for line in cart_service.get_lines(client)
    }
    assert lines == {("variant", item_line.variant_id): 3, ("package", package.pk): 2}


def test_book_again_skips_rentals_no_longer_offered(signed_in):
    made = booking()
    variant = made.items.get().variant
    variant.item.is_active = False
    variant.item.save()
    client = signed_in()
    response = client.post(reverse("customers:book_again", args=[made.pk]), follow=True)
    assert cart_service.get_lines(client) == []
    assert "No longer available" in html(response)


def test_book_again_needs_post(signed_in):
    made = booking()
    client = signed_in()
    assert client.get(reverse("customers:book_again", args=[made.pk])).status_code == 405


# Requests.


def post_request(client, made, kind, message, htmx=True):
    headers = {"HTTP_HX_REQUEST": "true"} if htmx else {}
    return client.post(
        reverse("customers:request", args=[made.pk, kind]), {f"{kind}-message": message}, **headers
    )


@pytest.fixture
def daytime(monkeypatch):
    """Noon business time today, so owner texts are not held for quiet hours (9 pm to 8 am)."""
    noon = timezone.make_aware(datetime.combine(timezone.localdate(), time(12, 0)))
    monkeypatch.setattr(timezone, "now", lambda: noon)


def test_a_change_request_alerts_the_owner_and_changes_nothing(
    signed_in, twilio, settings, daytime
):
    settings.OWNER_PHONE = "+14695550000"
    made = booking()
    before = Booking.objects.values().get(pk=made.pk)
    client = signed_in()
    mail.outbox.clear()
    response = post_request(client, made, "change", "Can we move to 3 pm and add 10 chairs?")
    assert response.status_code == 200
    assert "We have your change request" in html(response)
    request = BookingRequest.objects.get()
    assert request.kind == "change" and request.status == "open"
    after = Booking.objects.values().get(pk=made.pk)
    after.pop("updated_at"), before.pop("updated_at")
    assert after == before
    (owner_mail,) = [m for m in mail.outbox if m.to == [settings.BUSINESS_EMAIL]]
    assert "Change request on booking" in owner_mail.subject
    assert "move to 3 pm" in owner_mail.body
    (alert,) = twilio.to("+14695550000")
    assert "Change request" in alert["body"] and "move to 3 pm" in alert["body"]


def test_owner_alert_texts_follow_the_owner_alerts_switch(signed_in, twilio, settings):
    settings.OWNER_PHONE = "+14695550000"
    row = site_settings.get()
    row.owner_alerts_enabled = False
    row.save()
    made = booking()
    client = signed_in()
    post_request(client, made, "cancel", "Our venue cancelled.")
    assert twilio.to("+14695550000") == []
    assert any(m.to == [settings.BUSINESS_EMAIL] for m in mail.outbox)


def test_a_cancellation_request_does_not_cancel(signed_in):
    made = booking()
    client = signed_in()
    post_request(client, made, "cancel", "We need to cancel, sorry.")
    made.refresh_from_db()
    assert made.status == S.DEPOSIT_PAID
    assert BookingRequest.objects.get().kind == "cancel"


def test_one_open_request_of_each_kind(signed_in):
    made = booking()
    client = signed_in()
    post_request(client, made, "change", "First")
    second = post_request(client, made, "change", "Second")
    assert second.status_code == 422
    assert BookingRequest.objects.filter(kind="change").count() == 1
    assert post_request(client, made, "cancel", "Cancel too").status_code == 200
    page = html(client.get(detail_url(made)))
    assert "We already have your change request" in page


def test_an_empty_request_is_refused(signed_in):
    made = booking()
    client = signed_in()
    response = post_request(client, made, "change", "   ")
    assert response.status_code == 422
    assert not BookingRequest.objects.exists()


def test_no_requests_on_closed_or_past_bookings(signed_in):
    past = booking(S.PAID, event_date=TODAY - timedelta(days=3), total="100.00", paid="100.00")
    cancelled = booking(S.CANCELLED, paid="0.00")
    client = signed_in()
    for made in (past, cancelled):
        assert post_request(client, made, "change", "Please").status_code == 422
    assert not BookingRequest.objects.exists()


def test_requests_work_without_htmx(signed_in):
    made = booking()
    client = signed_in()
    response = post_request(client, made, "change", "New address please", htmx=False)
    assert response.status_code == 302 and response["Location"] == detail_url(made)


def test_the_owners_reply_shows_on_the_detail_page(signed_in, admin_user):
    from apps.bookings.services import requests as request_service

    made = booking()
    client = signed_in()
    post_request(client, made, "change", "Earlier delivery?")
    request_service.decide(
        BookingRequest.objects.get().pk, approve=True, reply="Yes, 8 am works.", by=admin_user
    )
    page = html(client.get(detail_url(made)))
    assert "Approved" in page and "Yes, 8 am works." in page


def test_unknown_request_kind_is_not_found(signed_in):
    made = booking()
    client = signed_in()
    assert post_request(client, made, "refund", "x").status_code == 404


def test_signed_out_customers_cannot_act(client):
    made = booking()
    for response in (
        client.get(detail_url(made)),
        client.post(reverse("customers:book_again", args=[made.pk])),
        post_request(client, made, "change", "x"),
    ):
        assert response.status_code == 302
        assert response["Location"] == reverse("customers:sign_in")


def test_every_customer_email_links_to_my_bookings(run_tasks, settings):
    from apps.notifications.services import emails

    made = booking(S.HELD, paid="0.00", hold_expires_at=timezone.now() + timedelta(hours=3))
    made.payment_choice = "zelle"
    made.save()
    email = emails.build_booking_received(made.pk)
    text, page = emails.render(email)
    url = f"{settings.SITE_URL}{reverse('customers:home')}"
    assert url in text and url in page


def test_every_customer_text_links_to_my_bookings(settings):
    from apps.notifications.services import messages

    made = booking(event_date=date(2027, 6, 12))
    url = f"{settings.SITE_URL}{reverse('customers:home')}"
    for kind in ("booking_confirmed", "balance_due", "balance_due_final", "pre_event"):
        body, _ = messages.build(kind, made)
        assert url in body, kind
    owner_body, _ = messages.build("owner_new_booking", made)
    assert url not in owner_body


def test_a_fresh_client_has_no_identity():
    assert Client().get(reverse("customers:home")).status_code == 302
