"""Fixtures for the cross-app tests."""

from apps.bookings.tests.census import census  # noqa: F401 (autouse fixture)
from tests.browser_data import site, staff_pages  # noqa: F401 (browser audit data)
