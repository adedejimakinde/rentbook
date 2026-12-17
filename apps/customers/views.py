"""My bookings: sign-in by one-time link, the customer's bookings, and their requests.

Every page past sign-in reads bookings through my_bookings, which only ever
returns bookings made with the email or phone this session verified.
"""

from functools import wraps

from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.bookings.models import BookingRequest
from apps.bookings.services import links
from apps.bookings.services import requests as request_service
from apps.core.services import client_ip
from apps.customers.forms import RequestForm, SignInForm
from apps.customers.services import my_bookings, signin
from apps.invoices.services import pdf

SENT_MESSAGE = (
    "If we found your bookings, we've sent a link. It works once, for 30 minutes. "
    "Check your email and texts."
)
KINDS = tuple(BookingRequest.Kind.values)


def _no_referrer(response):
    """Keep sign-in tokens out of Referer headers and search engines."""
    response["Referrer-Policy"] = "no-referrer"
    response["X-Robots-Tag"] = "noindex"
    return response


def customer_required(view):
    """Signed-in customers only: sends anyone else to the sign-in page."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        identities = signin.identities(request)
        if not identities:
            return redirect("customers:sign_in")
        request.customer_identities = identities
        return _no_referrer(view(request, *args, **kwargs))

    return wrapper


def is_htmx(request):
    return request.headers.get("HX-Request") == "true"


@never_cache
@require_http_methods(["GET", "POST"])
def sign_in(request):
    """Ask for the email or phone a booking was made with, and send a sign-in link."""
    form = SignInForm(request.POST or None)
    status = 200
    if request.method == "POST" and form.is_valid():
        try:
            signin.request_link(form.cleaned_data["contact"], client_ip(request))
        except signin.InvalidIdentifier as problem:
            form.add_error("contact", str(problem))
            status = 422
        except signin.RateLimited as problem:
            form.add_error(None, str(problem))
            status = 429
        else:
            return redirect("customers:sent")
    elif request.method == "POST":
        status = 422
    context = {"form": form, "meta_title": "My bookings: sign in", "signed_in": False}
    return _no_referrer(render(request, "customers/sign_in.html", context, status=status))


@never_cache
@require_GET
def sent(request):
    """The same answer for every request: nobody can tell from it whether an email has booked."""
    context = {"message": SENT_MESSAGE, "meta_title": "Check your messages"}
    return _no_referrer(render(request, "customers/sent.html", context))


@never_cache
@require_http_methods(["GET", "POST"])
def link(request, token):
    """A sign-in link. GET only offers a Continue button; the POST it sends uses the link up.

    Mail scanners and link previews open links by GET, so they never spend one.
    """
    if request.method == "POST":
        try:
            used = signin.redeem(token)
        except signin.BadLink as problem:
            return _link_problem(request, problem)
        signin.sign_in(request, used)
        return _no_referrer(redirect("customers:home"))
    try:
        signin.check_link(token)
    except signin.BadLink as problem:
        return _link_problem(request, problem)
    context = {"token": token, "meta_title": "Continue to My bookings"}
    return _no_referrer(render(request, "customers/link.html", context))


def _link_problem(request, problem):
    expired = isinstance(problem, signin.ExpiredLink | signin.UsedLink)
    context = {"problem": str(problem), "meta_title": "Sign-in link not valid"}
    status = 410 if expired else 404
    return _no_referrer(render(request, "customers/link_problem.html", context, status=status))


@never_cache
@require_POST
def sign_out(request):
    signin.sign_out(request)
    messages.info(request, "You are signed out of My bookings.")
    return redirect("customers:sign_in")


@never_cache
@require_GET
@customer_required
def home(request):
    """The customer's upcoming and past bookings, as compact cards."""
    upcoming, past = my_bookings.list_for(request.customer_identities)
    context = {"upcoming": upcoming, "past": past, "meta_title": "My bookings"}
    return render(request, "customers/home.html", context)


def _detail_context(request, booking, **extra):
    money = my_bookings.money(booking)
    forms = {
        kind: extra.pop(f"{kind}_form", None) or RequestForm(kind=kind, booking_id=booking.pk)
        for kind in KINDS
    }
    status_label, status_tone = my_bookings.status_badge(booking)
    requests = list(booking.requests.order_by("-created_at", "-pk"))
    open_kinds = {made.kind for made in requests if made.status == BookingRequest.Status.OPEN}
    return {
        "booking": booking,
        "status_label": status_label,
        "status_tone": status_tone,
        "lines": my_bookings.lines(booking),
        "money": money,
        "caution_status": my_bookings.caution_status(booking, money),
        "balance_url": (
            reverse("payments:balance", args=[links.make_token(booking, links.BALANCE)])
            if money["can_pay"]
            else ""
        ),
        "documents": list(booking.invoices.order_by("issued_at", "pk")),
        "agreement": None,
        "requests": requests,
        "change_form": forms["change"],
        "cancel_form": forms["cancel"],
        "change_blocked": request_service.can_request(booking, "change", open_kinds=open_kinds),
        "cancel_blocked": request_service.can_request(booking, "cancel", open_kinds=open_kinds),
        "meta_title": f"Booking #{booking.pk}",
        **extra,
    }


@never_cache
@require_GET
@customer_required
def detail(request, booking_id):
    """One booking: money, documents, caution deposit, book again and requests."""
    booking = my_bookings.get_booking(request.customer_identities, booking_id)
    return render(request, "customers/detail.html", _detail_context(request, booking))


@never_cache
@require_GET
@customer_required
def document(request, booking_id, number):
    """One of the customer's own invoices or receipts as a PDF."""
    booking = my_bookings.get_booking(request.customer_identities, booking_id)
    invoice = booking.invoices.filter(number=number).first()
    if invoice is None:
        raise Http404("No such document.")
    response = HttpResponse(pdf.render_pdf(invoice), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{invoice.filename}"'
    return response


@require_POST
@customer_required
def book_again(request, booking_id):
    """Put the booking's rentals back in the cart and go to it."""
    booking = my_bookings.get_booking(request.customer_identities, booking_id)
    added, skipped = my_bookings.book_again(request, booking)
    if added:
        messages.success(request, "We put your rentals back in the cart. Pick a date to check.")
    if skipped:
        messages.warning(request, f"No longer available: {', '.join(skipped)}.")
    return redirect("bookings:cart")


@require_POST
@customer_required
def make_request(request, booking_id, kind):
    """Send the owner a change or cancellation request. Nothing changes until she answers."""
    if kind not in KINDS:
        raise Http404
    booking = my_bookings.get_booking(request.customer_identities, booking_id)
    form = RequestForm(request.POST, kind=kind, booking_id=booking.pk)
    sent_request = None
    status = 200
    if form.is_valid():
        try:
            sent_request = request_service.create_request(
                booking, kind, form.cleaned_data["message"]
            )
        except request_service.RequestError as problem:
            form.add_error("message", str(problem))
    if sent_request is None:
        status = 422
    if is_htmx(request):
        context = {
            "booking": booking,
            "kind": kind,
            "form": RequestForm(kind=kind, booking_id=booking.pk) if sent_request else form,
            "sent": sent_request,
            "blocked": request_service.can_request(booking, kind) if not sent_request else "",
        }
        return render(request, "customers/_request_form.html", context, status=status)
    if sent_request is not None:
        messages.success(request, "Thanks. We have your request and will reply soon.")
        return redirect("customers:detail", booking_id=booking.pk)
    context = _detail_context(request, booking, **{f"{kind}_form": form})
    return render(request, "customers/detail.html", context, status=status)
