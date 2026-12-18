"""URLs for the browser audits: the site's own, plus uploaded media served from MEDIA_ROOT.

The live test server runs with DEBUG off, so config/urls.py does not serve media; the
audits need the founder photo to load to measure it.
"""

from django.conf import settings
from django.urls import re_path
from django.views.static import serve

from config.urls import urlpatterns as site_urlpatterns

urlpatterns = [
    re_path(r"^media/(?P<path>.*)$", serve, {"document_root": settings.MEDIA_ROOT}),
    *site_urlpatterns,
]
