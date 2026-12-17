"""Sign-in to My bookings by one-time link: no accounts, no passwords.

A customer types an email address or mobile number. The request is
rate-limited per identifier and per IP address, and the same answer is shown
whatever happens next, so the form cannot be used to find out whether
someone has booked. The lookup and the sending run in a background job,
which also keeps the response time the same either way.

When the identifier matches a booking, a link is made that works once and
for LINK_MINUTES. Opening it (GET) only shows a "Continue" button; the link
is used up by the POST that button sends, so mail scanners and link previews
that open links on their own never spend it. Signing in keeps the verified
email or phone in the session for SESSION_DAYS on that device.
"""

import hashlib
import logging
import secrets
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail import EmailMultiAlternatives
from django.core.validators import validate_email
from django.db import transaction
from django.template.loader import render_to_string
from django.templatetags.static import static
from django.urls import reverse
from django.utils import timezone

from apps.core import queue as jobs
from apps.core import site_settings
from apps.customers.models import SignInLink
from apps.customers.services import my_bookings
from apps.notifications.services import sms

logger = logging.getLogger(__name__)

LINK_MINUTES = 30
SESSION_DAYS = 7
SESSION_KEY = "my_bookings"
# (requests allowed, window in seconds)
IDENTIFIER_LIMIT = (3, 15 * 60)
IP_LIMIT = (10, 60 * 60)
# A phone number can be on bookings made with different emails; the link goes to a few.
MAX_EMAILS_PER_PHONE = 3

EMAIL = SignInLink.Channel.EMAIL
PHONE = SignInLink.Channel.PHONE


class InvalidIdentifier(ValueError):
    """Not an email address or a US mobile number."""


class RateLimited(Exception):
    """Too many sign-in requests from this IP address."""


class BadLink(Exception):
    """The link is not one we sent."""


class ExpiredLink(BadLink):
    """The link was ours but its 30 minutes are up."""


class UsedLink(BadLink):
    """The link was ours but has already been used to sign in."""


def parse_identifier(raw):
    """(channel, normalised value) for what the customer typed, or raise InvalidIdentifier."""
    text = str(raw or "").strip()
    if "@" in text:
        try:
            validate_email(text)
        except ValidationError:
            raise InvalidIdentifier("Enter a valid email address.") from None
        return EMAIL, text.lower()
    phone = sms.normalise_phone(text)
    if not phone:
        raise InvalidIdentifier("Enter your email address or a 10-digit mobile number.")
    return PHONE, phone


def _digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _within(key, limit, window):
    """Count one more hit on key in the cache; True while the count is within limit."""
    from django.core.cache import cache

    cache.add(key, 0, window)
    try:
        count = cache.incr(key)
    except ValueError:
        cache.set(key, 1, window)
        count = 1
    return count <= limit


def allow_request(identifier, ip):
    """Count a sign-in request. Raise RateLimited for a busy IP address.

    Returns False when this email or phone has asked too often: the caller
    shows the usual answer and sends nothing, so the limit tells nobody
    whether the identifier has bookings.
    """
    ip_limit, ip_window = IP_LIMIT
    if ip and not _within(f"signin:ip:{_digest(ip)}", ip_limit, ip_window):
        raise RateLimited("Too many sign-in requests. Please try again in an hour.")
    id_limit, id_window = IDENTIFIER_LIMIT
    return _within(f"signin:id:{_digest(identifier)}", id_limit, id_window)


def request_link(raw, ip):
    """Handle one sign-in request: limit it, and queue the lookup and sending.

    Raises InvalidIdentifier or RateLimited. Returns nothing either way, so
    callers cannot tell whether a link will be sent.
    """
    from apps.customers.tasks import send_sign_in_link

    channel, identifier = parse_identifier(raw)
    if allow_request(identifier, ip):
        jobs.enqueue_on_commit(send_sign_in_link, channel, identifier, ip or "")


def _absolute(path):
    return f"{settings.SITE_URL}{path}"


def _recipients(channel, identifier, bookings):
    """(emails, phones) the link goes to, for the bookings that matched."""
    if channel == EMAIL:
        emails = [identifier]
    else:
        emails = []
        for booking in bookings:
            address = booking.email.strip().lower()
            if address and address not in emails:
                emails.append(address)
        emails = emails[:MAX_EMAILS_PER_PHONE]
    phones = []
    if site_settings.sms().active:
        for booking in bookings:
            phone = sms.normalise_phone(booking.phone)
            if channel == PHONE and phone != identifier:
                continue
            if booking.sms_consent and phone and phone not in phones:
                phones.append(phone)
        phones = [phone for phone in phones if not sms.is_opted_out(phone)]
    return emails, phones


def _send_email(to, url):
    context = {
        "url": url,
        "minutes": LINK_MINUTES,
        "business_name": settings.BUSINESS_NAME,
        "business_phone": settings.BUSINESS_PHONE,
        "site_url": settings.SITE_URL,
        "logo_url": _absolute(static("brand/atglace-logo-header.png")),
    }
    message = EmailMultiAlternatives(
        subject=f"Your sign-in link for {settings.BUSINESS_NAME}",
        body=render_to_string("customers/email/sign_in.txt", context),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[to],
        reply_to=[settings.BUSINESS_EMAIL],
    )
    html = render_to_string("customers/email/sign_in.html", context)
    message.attach_alternative(html, "text/html")
    message.send()


def sms_text(url):
    return (
        f"Atglace Events: your My bookings sign-in link (works once, for {LINK_MINUTES} "
        f"minutes): {url} Did not ask for it? Ignore this text."
    )


def send_link(channel, identifier, ip="", now=None):
    """Make and send a sign-in link if the identifier matches any booking.

    Runs in the background job. Returns True when a link was sent. Neither the
    link nor its token is logged anywhere: only its hash is stored.
    """
    bookings = list(my_bookings.bookings_for([(channel, identifier)]))
    if not bookings:
        return False
    now = now or timezone.now()
    token = secrets.token_urlsafe(32)
    SignInLink.objects.create(
        token_hash=_digest(token),
        channel=channel,
        identifier=identifier,
        expires_at=now + timedelta(minutes=LINK_MINUTES),
        requested_ip=ip or None,
    )
    url = _absolute(reverse("customers:link", args=[token]))
    emails, phones = _recipients(channel, identifier, bookings)
    sent = False
    for address in emails:
        try:
            _send_email(address, url)
            sent = True
        except Exception:
            logger.exception("Could not email a sign-in link.")
    for phone in phones:
        try:
            sms.send_sms(phone, sms_text(url))
            sent = True
        except sms.SendError:
            logger.exception("Could not text a sign-in link.")
    return sent


def _find(token):
    if not token or len(token) > 100:
        return None
    return SignInLink.objects.filter(token_hash=_digest(token)).first()


def _check(link, now):
    if link is None:
        raise BadLink("This sign-in link is not valid.")
    if link.used_at is not None:
        raise UsedLink("This sign-in link has already been used.")
    if link.expires_at <= now:
        raise ExpiredLink("This sign-in link has expired.")


def check_link(token, now=None):
    """Raise BadLink, UsedLink or ExpiredLink unless the token can sign in. Uses nothing up."""
    _check(_find(token), now or timezone.now())


def redeem(token, now=None):
    """Use up a sign-in link and return it. Raise BadLink, UsedLink or ExpiredLink.

    The link row is locked, so two requests with the same link at once sign
    in only one of them.
    """
    now = now or timezone.now()
    with transaction.atomic():
        link = _find(token)
        if link is not None:
            link = SignInLink.objects.select_for_update().get(pk=link.pk)
        _check(link, now)
        link.used_at = now
        link.save(update_fields=["used_at", "updated_at"])
    return link


def identities(request, now=None):
    """The verified (channel, identifier) pairs in this session that are under 7 days old."""
    now = now or timezone.now()
    cutoff = (now - timedelta(days=SESSION_DAYS)).timestamp()
    entries = request.session.get(SESSION_KEY) or []
    return [
        (entry["channel"], entry["value"])
        for entry in entries
        if isinstance(entry, dict) and entry.get("at", 0) > cutoff
    ]


def sign_in(request, link, now=None):
    """Remember the link's verified email or phone in this session, for 7 days."""
    now = now or timezone.now()
    cutoff = (now - timedelta(days=SESSION_DAYS)).timestamp()
    kept = [
        entry
        for entry in request.session.get(SESSION_KEY) or []
        if isinstance(entry, dict)
        and entry.get("at", 0) > cutoff
        and (entry.get("channel"), entry.get("value")) != (link.channel, link.identifier)
    ]
    request.session.cycle_key()
    kept.append({"channel": link.channel, "value": link.identifier, "at": now.timestamp()})
    request.session[SESSION_KEY] = kept
    request.session.set_expiry(SESSION_DAYS * 24 * 60 * 60)


def sign_out(request):
    request.session.pop(SESSION_KEY, None)
    request.session.cycle_key()
