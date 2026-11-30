"""A stand-in for the US Census Geocoder, so no test ever calls the real service.

It answers like the real API: the ZIP and city come from the typed address
("1 Main St, Dallas, TX 75001"). An address containing "nowhere" has no match, and
``fail = True`` makes every call time out.
"""

import pytest

from apps.bookings.services import geocoding


class FakeCensus:
    def __init__(self):
        self.calls = []
        self.fail = False

    def __call__(self, text):
        self.calls.append(text)
        if self.fail:
            raise TimeoutError("timed out")
        if "nowhere" in text.lower():
            return {"result": {"input": {}, "addressMatches": []}}
        parts = geocoding.split_text(text)
        city = parts["city"] or "Dallas"
        zip_code = parts["zip_code"] or "75201"
        return {
            "result": {
                "input": {"address": {"address": text}},
                "addressMatches": [
                    {
                        "matchedAddress": (
                            f"{parts['street'].upper()}, {city.upper()}, {parts['state']}, "
                            f"{zip_code}"
                        ),
                        "coordinates": {"x": -96.797, "y": 32.7767},
                        "addressComponents": {
                            "city": city.upper(),
                            "state": parts["state"],
                            "zip": zip_code,
                        },
                    }
                ],
            }
        }


@pytest.fixture(autouse=True)
def census(monkeypatch):
    """Replace the Census lookup for every test; set ``census.fail = True`` to time out."""
    fake = FakeCensus()
    monkeypatch.setattr(geocoding, "_fetch", fake)
    return fake
