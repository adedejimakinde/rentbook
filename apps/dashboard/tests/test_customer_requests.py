"""Customer change and cancellation requests on the dashboard, oldest first, with a reply."""

from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.core import mail
from django.urls import reverse
from django.utils import timezone

from apps.bookings.models import Booking, BookingLogEntry, BookingRequest
from apps.bookings.services import requests as request_service
from apps.dashboard.tests.conftest import make_booking

pytestmark = pytest.mark.django_db
S = Booking.Status


@pytest.fixture(autouse=True)
def jobs_run_at_commit(monkeypatch, run_tasks, settings):
    from apps.core import queue

    settings.SITE_URL = "https://rentals.example"
    monkeypatch.setattr(
        queue, "transaction", SimpleNamespace(on_commit=lambda job, robust=False: job())
    )


def customer_booking(**kwargs):
    return make_booking(S.DEPOSIT_PAID, timezone.localdate() + timedelta(days=20), **kwargs)


def ask(booking, kind="change", message="Can we start at 3 pm instead?", minutes_ago=0):
    request = request_service.create_request(booking, kind, message)
    if minutes_ago:
        BookingRequest.objects.filter(pk=request.pk).update(
            created_at=timezone.now() - timedelta(minutes=minutes_ago)
        )
    return request


def answer_url(request):
    return reverse("dashboard:answer_request", args=[request.pk])


def attention_card(client):
    page = client.get(reverse("admin:index")).content.decode()
    start = page.index('id="needs-attention"')
    return page[start : page.index("</section>", start)]


def test_open_requests_show_in_needs_attention_oldest_first_with_a_preview(owner_client):
    newer = ask(customer_booking(customer_name="Newer Customer"), minutes_ago=5)
    older = ask(
        customer_booking(customer_name="Older Customer"),
        "cancel",
        "Our venue flooded and we have to cancel the whole party, so sorry about this. " * 3,
        minutes_ago=90,
    )
    card = attention_card(owner_client)
    assert card.index("Older Customer") < card.index("Newer Customer")
    assert "Cancellation request" in card and "Change request" in card
    assert "Our venue flooded" in card and "…" in card
    assert answer_url(older) in card and answer_url(newer) in card


def test_the_count_includes_open_requests(owner_client):
    ask(customer_booking())
    make_booking(S.PAID, timezone.localdate() + timedelta(days=9), needs_attention=True)
    card = attention_card(owner_client)
    assert 'class="chip-count">2</span>' in card


def test_answered_requests_leave_the_list(owner_client, owner):
    request = ask(customer_booking(customer_name="Done Customer"))
    request_service.decide(request.pk, approve=False, reply="Sorry, fully booked.", by=owner)
    assert "Done Customer" not in attention_card(owner_client)


def test_approving_sends_the_reply_and_changes_nothing_on_the_booking(owner_client, owner):
    booking = customer_booking()
    request = ask(booking, "cancel", "Please cancel.")
    mail.outbox.clear()
    response = owner_client.post(
        answer_url(request),
        {"decision": "approve", "reply": "Cancelled, your refund is on its way."},
        HTTP_HX_REQUEST="true",
    )
    assert response.status_code == 200
    request.refresh_from_db()
    assert request.status == "approved" and request.decided_by == owner and request.decided_at
    booking.refresh_from_db()
    assert booking.status == S.DEPOSIT_PAID
    (entry,) = BookingLogEntry.objects.filter(action=BookingLogEntry.CUSTOMER_REQUEST)
    assert "approved" in entry.note and entry.by == owner
    (reply,) = mail.outbox
    assert reply.to == [booking.email]
    assert "was approved" in reply.subject
    assert "your refund is on its way" in reply.body
    assert "/my-bookings/" in reply.body


def test_declining_sends_the_reply(owner_client):
    booking = customer_booking()
    request = ask(booking)
    mail.outbox.clear()
    owner_client.post(answer_url(request), {"decision": "decline", "reply": "We are full then."})
    request.refresh_from_db()
    assert request.status == "declined"
    (reply,) = mail.outbox
    assert "was declined" in reply.subject


def test_a_reply_is_required(owner_client):
    request = ask(customer_booking())
    response = owner_client.post(
        answer_url(request), {"decision": "approve", "reply": "  "}, HTTP_HX_REQUEST="true"
    )
    assert "Write a reply to the customer" in response.content.decode()
    request.refresh_from_db()
    assert request.status == "open"


def test_a_request_is_answered_once(owner, office):
    request = ask(customer_booking())
    request_service.decide(request.pk, approve=True, reply="Yes", by=owner)
    with pytest.raises(request_service.RequestError):
        request_service.decide(request.pk, approve=False, reply="No", by=office)
    request.refresh_from_db()
    assert request.status == "approved" and request.reply == "Yes"


def test_crew_cannot_answer_requests(crew_client):
    request = ask(customer_booking())
    response = crew_client.post(answer_url(request), {"decision": "approve", "reply": "ok"})
    assert response.status_code == 403
    request.refresh_from_db()
    assert request.status == "open"


def test_office_can_answer_requests(office):
    from django.test import Client

    client = Client()
    client.force_login(office)
    request = ask(customer_booking())
    client.post(answer_url(request), {"decision": "decline", "reply": "No room"})
    request.refresh_from_db()
    assert request.status == "declined"


def test_answering_an_unknown_request_is_not_found(owner_client):
    response = owner_client.post(
        reverse("dashboard:answer_request", args=[999]), {"decision": "approve", "reply": "x"}
    )
    assert response.status_code == 404


def test_a_reply_reaches_a_customer_even_after_the_booking_was_cancelled(owner):
    booking = customer_booking()
    request = ask(booking, "cancel", "Please cancel")
    Booking.objects.filter(pk=booking.pk).update(status=S.CANCELLED)
    mail.outbox.clear()
    request_service.decide(request.pk, approve=True, reply="Done, refund sent.", by=owner)
    assert len(mail.outbox) == 1


def test_requests_are_listed_read_only_in_the_admin(owner_client):
    request = ask(customer_booking())
    page = owner_client.get(reverse("admin:bookings_bookingrequest_changelist"))
    assert page.status_code == 200
    assert str(request.booking.pk) in page.content.decode()
    assert owner_client.get(reverse("admin:bookings_bookingrequest_add")).status_code == 403
