"""What each kind of staff member may see on the crew schedule and run sheet.

Owner and Office always see phone numbers and money. Crew see them only while
the owner's switches allow it. What vendors charge for sourced items is the
owner's alone (its own permission), and crew see it only while they may see money.
"""

from dataclasses import dataclass

from apps.core import site_settings

SEES_PHONE_PERMISSION = "bookings.change_booking"
SEES_MONEY_PERMISSION = "payments.view_payment"
SEES_SOURCING_COST_PERMISSION = "bookings.view_sourcing_cost"


@dataclass(frozen=True)
class Visibility:
    show_phone: bool
    show_money: bool
    show_sourcing_cost: bool = False


def visibility_for(user):
    """Phone and money visibility for user, from their permissions and the owner's switches."""
    row = site_settings.get()
    return Visibility(
        show_phone=user.has_perm(SEES_PHONE_PERMISSION) or row.crew_sees_customer_phone,
        show_money=user.has_perm(SEES_MONEY_PERMISSION) or row.crew_sees_money,
        show_sourcing_cost=user.has_perm(SEES_SOURCING_COST_PERMISSION) or row.crew_sees_money,
    )
