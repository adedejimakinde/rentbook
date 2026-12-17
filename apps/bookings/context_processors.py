"""Template context for the header cart link and the deposit wording."""

from django.utils.functional import SimpleLazyObject

from apps.bookings.services import cart as cart_service
from apps.bookings.services import payment_terms


def cart(request):
    """Cart line count, from the session, and payment plan wording, read only when shown."""
    count = cart_service.count(request) if hasattr(request, "session") else 0
    return {
        "cart_count": count,
        "deposit_label": SimpleLazyObject(payment_terms.deposit_label),
        "balance_due_text": SimpleLazyObject(payment_terms.balance_due_text),
    }
