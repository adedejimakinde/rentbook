"""The staff navigation: five tabs (a bottom bar on phones, a sidebar from tablets up) and the
grouped pages under More. Every entry is shown only to staff with its permission.
"""

from dataclasses import dataclass, field

from django.urls import reverse

DASHBOARD = "bookings.view_dashboard"
CREW = "bookings.view_crew_schedule"


@dataclass
class NavItem:
    key: str
    label: str
    url: str
    icon: str
    active: bool = False


def today_url(user):
    """Owner and Office land on Today; crew-only staff land on today's crew schedule."""
    if user.has_perm(DASHBOARD) or not user.has_perm(CREW):
        return reverse("admin:index")
    return reverse("dashboard:crew")


def nav_items(user, active):
    """The tabs this user may open, with the one called active marked."""
    entries = [
        ("today", "Today", today_url(user), "sun", (DASHBOARD, CREW)),
        ("bookings", "Bookings", reverse("dashboard:bookings"), "list", ("bookings.view_booking",)),
        ("calendar", "Calendar", reverse("dashboard:calendar"), "calendar", (DASHBOARD,)),
        ("items", "Items", reverse("dashboard:items"), "grid", ("catalogue.view_item",)),
        ("more", "More", reverse("dashboard:more"), "more", ()),
    ]
    return [
        NavItem(key, label, url, icon, active=key == active)
        for key, label, url, icon, permissions in entries
        if not permissions or any(user.has_perm(permission) for permission in permissions)
    ]


@dataclass
class MoreLink:
    label: str
    hint: str
    url: str
    icon: str


@dataclass
class MoreGroup:
    title: str
    links: list = field(default_factory=list)


SETTINGS = "core.view_sitesettings"

# (group, label, hint, url name, icon, any one of these permissions; empty for everyone)
MORE_ENTRIES = [
    (
        "Business",
        "Site settings",
        "Booking, payment methods, crew",
        "dashboard:settings_site",
        "settings",
        (SETTINGS,),
    ),
    (
        "Business",
        "Payment plan",
        "Deposit and when the balance is due",
        "dashboard:settings_payment_plan",
        "credit-card",
        (SETTINGS,),
    ),
    (
        "Business",
        "Delivery areas",
        "ZIP codes and delivery fees",
        "dashboard:delivery_areas",
        "map-pin",
        ("bookings.view_deliveryzone",),
    ),
    (
        "Business",
        "Promo codes",
        "Discount codes for customers",
        "dashboard:promo_codes",
        "tag",
        ("bookings.view_promocode",),
    ),
    (
        "Business",
        "Packages",
        "Bundles of items at one price",
        "dashboard:packages",
        "box",
        ("catalogue.view_package",),
    ),
    (
        "Website",
        "Home page photos",
        "The big photos on the home page",
        "dashboard:home_photos",
        "image",
        (SETTINGS,),
    ),
    (
        "Website",
        "About and team",
        "Founder and team on the About page",
        "dashboard:about_team",
        "users",
        ("core.view_teammember",),
    ),
    (
        "Website",
        "Instagram and contacts",
        "Phone, email and social links",
        "dashboard:contacts",
        "instagram",
        (DASHBOARD,),
    ),
    (
        "Messages",
        "Texts, WhatsApp and reminders",
        "What is sent, and when",
        "dashboard:messages",
        "message",
        (SETTINGS, "notifications.view_notification"),
    ),
    (
        "People",
        "Staff and crew",
        "Who can sign in and what they can do",
        "dashboard:people",
        "users",
        ("auth.view_user",),
    ),
    (
        "Money",
        "Money",
        "Payments, refunds, invoices, reconciliation",
        "dashboard:money",
        "dollar",
        ("payments.view_payment",),
    ),
    ("Help", "How to", "The six most common tasks, step by step", "dashboard:help", "help", ()),
]


def more_groups(user):
    """The More page: groups of links this user may open, empty groups left out."""
    groups = {}
    for group, label, hint, name, icon, permissions in MORE_ENTRIES:
        if permissions and not any(user.has_perm(permission) for permission in permissions):
            continue
        groups.setdefault(group, MoreGroup(group)).links.append(
            MoreLink(label, hint, reverse(name), icon)
        )
    return list(groups.values())
