"""Shared helpers for the staff views: the permission decorator and the page context."""

from functools import wraps

from django.conf import settings
from django.contrib import admin
from django.core.exceptions import PermissionDenied

from apps.dashboard import navigation


def staff_view(*permissions):
    """Staff only (the admin login), and only with any one of the given permissions."""

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if permissions and not any(request.user.has_perm(p) for p in permissions):
                raise PermissionDenied
            return view(request, *args, **kwargs)

        return admin.site.admin_view(wrapper)

    return decorator


def is_htmx(request):
    return request.headers.get("HX-Request") == "true"


def first_name(user):
    return user.first_name or user.get_username()


def page_context(request, active, **extra):
    """The navigation and brand every staff page needs, plus the page's own values."""
    return {
        "nav": navigation.nav_items(request.user, active),
        "home_url": navigation.today_url(request.user),
        "active": active,
        "brand_short": settings.BUSINESS_NAME.split()[0],
        **extra,
    }
