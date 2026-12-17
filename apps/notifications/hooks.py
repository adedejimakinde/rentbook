"""Queue customer and owner emails and their texts, each as a Celery task after commit."""

from apps.core.queue import enqueue_on_commit


def _after_commit(kind, *args):
    from apps.notifications.tasks import send_email

    enqueue_on_commit(send_email, kind, *args)


def _texts_after_commit(kind, object_id):
    from apps.notifications.tasks import queue_event_texts

    enqueue_on_commit(queue_event_texts, kind, object_id)


def booking_received(booking_id):
    _after_commit("booking_received", booking_id)
    _texts_after_commit("booking_received", booking_id)


def booking_confirmed(receipt_id):
    _after_commit("booking_confirmed", receipt_id)
    _texts_after_commit("booking_confirmed", receipt_id)


def payment_receipt(receipt_id):
    _after_commit("payment_receipt", receipt_id)


def refund_receipt(receipt_id):
    _after_commit("refund_receipt", receipt_id)


def refund_reversed(reversal_id):
    _after_commit("refund_reversed", reversal_id)


def send_invoice(invoice, key_suffix):
    """Email an invoice to the customer now, at staff request (each request sends again)."""
    _after_commit("invoice", invoice.pk, key_suffix)


def ach_processing(payment):
    _after_commit("ach_processing", payment.pk)


def owner_new_booking(booking_id):
    _after_commit("owner_new_booking", booking_id)
    _texts_after_commit("owner_new_booking", booking_id)


def owner_payment(receipt_id):
    _after_commit("owner_payment", receipt_id)
    _texts_after_commit("owner_payment", receipt_id)


def owner_customer_request(request_id):
    _after_commit("owner_customer_request", request_id)
    _texts_after_commit("owner_customer_request", request_id)


def customer_request_reply(request_id):
    _after_commit("customer_request_reply", request_id)
    _texts_after_commit("customer_request_reply", request_id)
