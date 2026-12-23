"""Shared helpers for the staff views: the permission decorator and the page context."""

from functools import wraps

from django.conf import settings
from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.defaults import permission_denied

from apps.dashboard import navigation, roles
from apps.dashboard.services import staff_access

NO_ACCESS = "You don't have access to this page"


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


def no_access(request, exception=None):
    """The 403 page. Staff screens, the admin's own included, explain it and offer a way back."""
    user = getattr(request, "user", None)
    in_staff_area = request.path.startswith(f"/{settings.ADMIN_URL}")
    if not (in_staff_area and user and user.is_active and user.is_staff):
        return permission_denied(request, exception)
    if is_htmx(request):
        return HttpResponse(f"{NO_ACCESS}.", status=403, content_type="text/plain")
    can_open_today = user.has_perm(navigation.DASHBOARD) or user.has_perm(navigation.CREW)
    context = page_context(
        request,
        "",
        title=NO_ACCESS,
        no_role=not user.is_superuser and not staff_access.in_staff_group(user),
        group_names=roles.STAFF_GROUP_NAMES,
        back_url=navigation.today_url(user) if can_open_today else reverse("dashboard:more"),
        back_text="Go to Today" if can_open_today else "Open More",
    )
    return render(request, "dashboard/no_access.html", context, status=403)
