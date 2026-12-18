"""The Bookings tab: filter chips, search and compact cards, a page at a time.

Every card carries its total and balance from the one list query (with_money), so a page
never runs a query per booking.
"""

import re
from dataclasses import dataclass

from django.core.paginator import Paginator
from django.db.models import Exists, OuterRef, Q, Value
from django.db.models.functions import Replace
from django.utils import timezone

from apps.bookings.models import Booking, BookingRequest
from apps.dashboard.services.money import with_money
from apps.dashboard.services.status import status_style

PER_PAGE = 20
S = Booking.Status
LIVE = (S.HELD, S.DEPOSIT_PAID, S.PAID, S.DELIVERED)
OWING = (S.HELD, S.DEPOSIT_PAID, S.PAID, S.DELIVERED, S.RETURNED)

# key -> label, in the order the chips show
FILTERS = {
    "upcoming": "Upcoming",
    "today": "Today",
    "attention": "Needs attention",
    "unpaid": "Unpaid",
    "completed": "Completed",
    "cancelled": "Cancelled",
}
DEFAULT_FILTER = "upcoming"


@dataclass
class Chip:
    key: str
    label: str
    active: bool
    count: int | None = None


@dataclass
class Card:
    booking: Booking
    label: str
    tone: str


@dataclass
class BookingList:
    chips: list
    active: str
    query: str
    page: object
    cards: list
    empty_title: str
    empty_text: str


def _open_request():
    return Exists(
        BookingRequest.objects.filter(booking=OuterRef("pk"), status=BookingRequest.Status.OPEN)
    )


def filtered(key, today, now):
    """Bookings for one chip, in the order that helps: soonest first for what is coming."""
    bookings = with_money(Booking.objects.all())
    if key == "today":
        return (
            bookings.filter(status__in=(*LIVE, S.RETURNED))
            .filter(Q(event_date=today) | Q(pickup_date=today))
            .order_by("event_date", "delivery_time", "pk")
        )
    if key == "attention":
        return (
            bookings.annotate(open_request=_open_request())
            .filter(Q(needs_attention=True) | Q(open_request=True))
            .order_by("event_date", "pk")
        )
    if key == "unpaid":
        return bookings.filter(status__in=OWING, m_balance__gt=0).order_by("event_date", "pk")
    if key == "completed":
        return bookings.filter(status=S.RETURNED).order_by("-event_date", "-pk")
    if key == "cancelled":
        return bookings.filter(status__in=(S.CANCELLED, S.EXPIRED)).order_by("-event_date", "-pk")
    live = Q(status__in=(S.DEPOSIT_PAID, S.PAID, S.DELIVERED)) | Q(
        status=S.HELD, hold_expires_at__gt=now
    )
    return bookings.filter(live, event_date__gte=today).order_by("event_date", "pk")


def search(term):
    """Every booking matching a customer name, email, phone (any format) or booking number."""
    term = term.strip()
    match = Q(customer_name__icontains=term) | Q(email__icontains=term)
    bookings = with_money(Booking.objects.all())
    number = term.lstrip("#")
    if number.isdigit():
        match |= Q(pk=int(number))
    digits = re.sub(r"\D", "", term)
    if len(digits) >= 3 and re.fullmatch(r"[\d\s()+.-]+", term):
        plain = Replace("phone", Value("-"), Value(""))
        for mark in (" ", "(", ")", ".", "+"):
            plain = Replace(plain, Value(mark), Value(""))
        bookings = bookings.annotate(phone_digits=plain)
        match |= Q(phone_digits__contains=digits)
    return bookings.filter(match).order_by("-event_date", "-pk")


def card_style(booking):
    """One badge per card: needs attention wins, otherwise the booking's status."""
    if booking.needs_attention:
        return "Needs attention", "danger"
    return status_style(booking.status)


EMPTY = {
    "upcoming": ("No upcoming bookings", "New bookings show here as soon as they come in."),
    "today": ("Nothing today", "No events, deliveries or pickups today."),
    "attention": ("You're all caught up", "No booking needs your attention."),
    "unpaid": ("Everything is paid", "No booking has a balance left to pay."),
    "completed": ("No completed bookings yet", "Bookings show here once items are returned."),
    "cancelled": ("No cancelled bookings", "Cancelled and lapsed bookings show here."),
}


def build(key="", query="", page_number=1, now=None):
    """The chips, and one page of cards for the chosen chip or the search."""
    now = now or timezone.now()
    today = timezone.localdate(now)
    key = key if key in FILTERS else DEFAULT_FILTER
    query = query.strip()[:100]
    bookings = search(query) if query else filtered(key, today, now)
    page = Paginator(bookings, PER_PAGE).get_page(page_number)
    attention_count = filtered("attention", today, now).count()
    chips = [
        Chip(
            name,
            label,
            active=not query and name == key,
            count=attention_count if name == "attention" and attention_count else None,
        )
        for name, label in FILTERS.items()
    ]
    if query:
        empty_title, empty_text = (
            f"No bookings match \u201c{query}\u201d",
            "Try part of the name, the phone number, the email or the booking number.",
        )
    else:
        empty_title, empty_text = EMPTY[key]
    return BookingList(
        chips=chips,
        active="" if query else key,
        query=query,
        page=page,
        cards=[Card(booking, *card_style(booking)) for booking in page.object_list],
        empty_title=empty_title,
        empty_text=empty_text,
    )
