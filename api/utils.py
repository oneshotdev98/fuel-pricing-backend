"""
Utility functions for the API.
"""
import logging
import re

from api.routing import osrm_geocode_address

logger = logging.getLogger(__name__)


def parse_location(loc_str: str) -> tuple[float, float]:
    """
    Parse a location string into (lat, lon) coordinates.

    Accepts:
        - "lat,lon" (e.g. "33.749,-84.388")
        - Address/city string (geocoded via Nominatim)

    Returns:
        Tuple of (latitude, longitude).

    Raises:
        ValueError: If the location string cannot be parsed or geocoded.
    """
    loc_str = loc_str.strip()
    if not loc_str:
        raise ValueError("Location string cannot be empty.")

    coord_pattern = re.compile(r'^(-?\d+\.?\d*)\s*,\s*(-?\d+\.?\d*)$')
    match = coord_pattern.match(loc_str)
    if match:
        lat, lon = float(match.group(1)), float(match.group(2))
        if not (-90 <= lat <= 90):
            raise ValueError(f"Latitude must be between -90 and 90, got {lat}")
        if not (-180 <= lon <= 180):
            raise ValueError(f"Longitude must be between -180 and 180, got {lon}")
        return lat, lon

    logger.info("Geocoding address: %s", loc_str)
    result = osrm_geocode_address(loc_str)
    if result is None:
        raise ValueError(f"Could not geocode location: '{loc_str}'")
    return result
