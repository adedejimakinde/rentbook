"""Template helpers for the staff screens."""

from django import template
from django.utils import timezone
from django.utils.html import format_html_join

from apps.dashboard.services.format import dollars as format_dollars

register = template.Library()


@register.filter
def dollars(value):
    """$8,450 for a whole amount, $8,450.50 when there are cents."""
    return format_dollars(value)


@register.filter
def tel(phone):
    """A phone number reduced to what a tel: link needs."""
    return "".join(char for char in str(phone) if char.isdigit() or char == "+")


STATUS_TONES = {
    "needed": "warning",
    "arranged": "brand",
    "received": "success",
    "returned": "muted",
    "cancelled": "muted",
}


@register.simple_tag
def sourcing_badges(need, awaiting=False):
    """The badges on a sourcing need: its status, then Urgent, Awaiting payment and any flag."""
    from apps.bookings.services.sourcing import URGENT_DAYS

    badges = [(STATUS_TONES[need.status], need.get_status_display())]
    days_left = (need.event_date - timezone.localdate()).days
    if need.status == "needed" and 0 <= days_left <= URGENT_DAYS:
        badges.append(("danger", "Urgent"))
    if awaiting:
        badges.append(("muted", "Awaiting payment"))
    if need.no_longer_needed:
        badges.append(("danger", "No longer needed"))
    elif need.quantity_changed:
        badges.append(("warning", "Quantity changed"))
    return format_html_join(
        "", '<span class="badge badge-{}">{}</span>', ((tone, label) for tone, label in badges)
    )
