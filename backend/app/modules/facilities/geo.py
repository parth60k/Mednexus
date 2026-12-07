"""Deterministic Haversine geographic distance utilities.

Computes straight-line great-circle distance in kilometres only.
Never invents road travel times or mixes supply eligibility logic.
"""

from __future__ import annotations

import math

EARTH_RADIUS_KM = 6371.0088


def is_valid_coordinates(latitude: float | None, longitude: float | None) -> bool:
    if latitude is None or longitude is None:
        return False
    if not (math.isfinite(latitude) and math.isfinite(longitude)):
        return False
    return -90.0 <= latitude <= 90.0 and -180.0 <= longitude <= 180.0


def haversine_km(
    lat1: float | None,
    lon1: float | None,
    lat2: float | None,
    lon2: float | None,
) -> float | None:
    """Return straight-line great-circle distance in km, or None if coordinates are invalid."""
    if not (is_valid_coordinates(lat1, lon1) and is_valid_coordinates(lat2, lon2)):
        return None
    assert lat1 is not None and lon1 is not None and lat2 is not None and lon2 is not None

    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)

    a = (
        math.sin(delta_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return round(EARTH_RADIUS_KM * c, 2)
