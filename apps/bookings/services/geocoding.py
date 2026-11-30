"""Delivery addresses: look one up with the free US Census Geocoder to get its ZIP and city.

The delivery zone is still chosen by ZIP. When the lookup fails or takes longer than
TIMEOUT_SECONDS, the customer is asked for the ZIP only, so checkout never blocks on it.
Results are cached: a match for 30 days, "no match" for a day and a failed call briefly.
"""

import hashlib
import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from decimal import Decimal

from django.core.cache import cache

from apps.bookings.models import normalise_zip

logger = logging.getLogger(__name__)

ENDPOINT = "https://geocoding.geo.census.gov/geocoder/locations/onelineaddress"
TIMEOUT_SECONDS = 3
MATCH_SECONDS = 30 * 24 * 3600
NO_MATCH_SECONDS = 24 * 3600
FAILED_SECONDS = 60
CACHE_PREFIX = "geocode:v1:"
DEFAULT_STATE = "TX"

FOUND, NOT_FOUND, FAILED = "found", "not_found", "failed"


@dataclass
class Address:
    """A delivery address as the customer typed it, filled in from the lookup when it matched.

    ``matched`` is False when the address came from the ZIP fallback.
    """

    text: str
    street: str
    city: str
    state: str
    zip_code: str
    latitude: str = ""
    longitude: str = ""
    matched: bool = False

    @property
    def one_line(self):
        place = f"{self.city}, {self.state} {self.zip_code}".strip(", ")
        return f"{self.street}, {place}" if self.street else place

    def to_session(self):
        return asdict(self)

    @classmethod
    def from_session(cls, data):
        try:
            return cls(**data)
        except TypeError:
            return None

    def coordinates(self):
        """(latitude, longitude) as Decimals rounded for the booking, or (None, None)."""
        if not (self.latitude and self.longitude):
            return None, None
        return (
            Decimal(self.latitude).quantize(Decimal("0.000001")),
            Decimal(self.longitude).quantize(Decimal("0.000001")),
        )


def clean_text(text):
    """Collapse whitespace; the cache key and the lookup both use this."""
    return re.sub(r"\s+", " ", (text or "").strip())


def _cache_key(text):
    digest = hashlib.sha256(clean_text(text).lower().encode()).hexdigest()
    return CACHE_PREFIX + digest


def _fetch(text):
    """The Census JSON for an address. Raises OSError or ValueError on any failure."""
    query = urllib.parse.urlencode(
        {"address": text, "benchmark": "Public_AR_Current", "format": "json"}
    )
    request = urllib.request.Request(  # noqa: S310 (fixed https URL)
        f"{ENDPOINT}?{query}", headers={"User-Agent": "rentbook-address-check"}
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310
        return json.loads(response.read().decode("utf-8"))


def _from_match(text, match):
    components = match.get("addressComponents", {})
    matched = match.get("matchedAddress", "")
    street = matched.split(",")[0].strip().title() if matched else ""
    coordinates = match.get("coordinates", {})
    return Address(
        text=text,
        street=street or split_text(text)["street"],
        city=(components.get("city") or "").title(),
        state=(components.get("state") or DEFAULT_STATE).upper(),
        zip_code=normalise_zip(components.get("zip", "")) or "",
        latitude=str(coordinates.get("y", "")),
        longitude=str(coordinates.get("x", "")),
        matched=True,
    )


def lookup(text):
    """(status, Address or None) for a one-line US address. Never raises.

    status is FOUND, NOT_FOUND (the Census has no match) or FAILED (timeout, network
    or unexpected reply).
    """
    text = clean_text(text)
    if not text:
        return NOT_FOUND, None
    key = _cache_key(text)
    cached = cache.get(key)
    if cached is not None:
        status, data = cached
        return status, (Address.from_session(data) if data else None)
    try:
        payload = _fetch(text)
        matches = payload["result"]["addressMatches"]
    except (TimeoutError, OSError, ValueError, KeyError, TypeError, urllib.error.URLError) as e:
        logger.warning("Address lookup failed: %s", e)
        cache.set(key, (FAILED, None), FAILED_SECONDS)
        return FAILED, None
    address = _from_match(text, matches[0]) if matches else None
    if address is None or not address.zip_code:
        cache.set(key, (NOT_FOUND, None), NO_MATCH_SECONDS)
        return NOT_FOUND, None
    cache.set(key, (FOUND, address.to_session()), MATCH_SECONDS)
    return FOUND, address


def split_text(text):
    """Best-effort street, city, state and ZIP from "street, city, ST 75204" as typed."""
    parts = [part.strip() for part in clean_text(text).split(",") if part.strip()]
    found_zip = re.search(r"\b(\d{5})(?:-\d{4})?\b\s*$", clean_text(text))
    state = DEFAULT_STATE
    city = ""
    if len(parts) >= 2:
        city = parts[1]
        tail = " ".join(parts[2:]) if len(parts) > 2 else ""
        state_match = re.search(r"\b([A-Za-z]{2})\b", re.sub(r"\d", "", tail))
        if state_match:
            state = state_match.group(1).upper()
        city = re.sub(r"\s*\b\d{5}(?:-\d{4})?\b", "", city).strip()
        city = re.sub(rf"\s+{state}$", "", city, flags=re.IGNORECASE).strip()
    return {
        "street": parts[0] if parts else "",
        "city": city.title() if city.islower() else city,
        "state": state,
        "zip_code": found_zip.group(1) if found_zip else "",
    }


def from_fallback(text, zip_code):
    """The address built from the text as typed plus the ZIP the customer entered."""
    parts = split_text(text)
    return Address(
        text=clean_text(text),
        street=parts["street"],
        city=parts["city"],
        state=parts["state"],
        zip_code=zip_code,
    )


@dataclass
class Resolution:
    """The outcome of checking a delivery address, for a form or a quote step.

    ``needs_zip`` means the lookup failed and the page should show the ZIP field.
    ``zip_hint`` is a ZIP spotted in the typed address, to prefill that field.
    """

    address: Address = None
    needs_zip: bool = False
    error: str = ""
    zip_hint: str = ""


NEED_ZIP_FAILED = "We could not check that address right now. Enter its ZIP code to continue."
NEED_ZIP_NOT_FOUND = "We could not find that address. Check it, or enter its ZIP code to continue."


def resolve(text, zip_text=""):
    """Check a typed address; fall back to the ZIP when the lookup cannot place it.

    With ``zip_text`` (the fallback field), no lookup is made: the address is taken as
    typed with that ZIP.
    """
    text = clean_text(text)
    if not text:
        return Resolution(error="Enter the delivery address: street, city and ZIP.")
    if (zip_text or "").strip():
        zip_code = normalise_zip(zip_text)
        if not zip_code:
            return Resolution(needs_zip=True, error="Enter a 5-digit ZIP code.")
        return Resolution(address=from_fallback(text, zip_code))
    status, address = lookup(text)
    if status == FOUND:
        return Resolution(address=address)
    return Resolution(
        needs_zip=True,
        error=NEED_ZIP_FAILED if status == FAILED else NEED_ZIP_NOT_FOUND,
        zip_hint=split_text(text)["zip_code"],
    )
