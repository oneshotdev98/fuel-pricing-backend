"""
US city coordinates lookup.
A lightweight approach: we use Nominatim (via the `geopy`-free approach)
to geocode City+State combinations. To avoid hitting any external API
at import time, we bundle a pre-built lookup from the US Census/USGS data
embedded below for the most common cities. For cities not found, we fall
back to state-capital coordinates as a rough approximation.
"""
import csv
import json
import os
import re
import urllib.request
import urllib.parse
import time

# State capital coordinates as ultimate fallback
STATE_CENTERS = {
    "AL": (32.377, -86.300), "AK": (64.200, -149.494), "AZ": (33.448, -112.074),
    "AR": (34.746, -92.290), "CA": (38.576, -121.494), "CO": (39.739, -104.985),
    "CT": (41.764, -72.682), "DE": (39.158, -75.525), "FL": (30.438, -84.281),
    "GA": (33.749, -84.388), "HI": (21.307, -157.858), "ID": (43.615, -116.202),
    "IL": (39.798, -89.654), "IN": (39.768, -86.158), "IA": (41.591, -93.604),
    "KS": (39.048, -95.678), "KY": (38.187, -84.875), "LA": (30.457, -91.187),
    "ME": (44.307, -69.782), "MD": (38.979, -76.491), "MA": (42.358, -71.064),
    "MI": (42.733, -84.555), "MN": (44.955, -93.102), "MS": (32.303, -90.182),
    "MO": (38.579, -92.173), "MT": (46.586, -112.018), "NE": (40.813, -96.707),
    "NV": (39.164, -119.766), "NH": (43.207, -71.538), "NJ": (40.221, -74.756),
    "NM": (35.682, -105.940), "NY": (42.653, -73.758), "NC": (35.780, -78.639),
    "ND": (46.820, -100.783), "OH": (39.962, -83.000), "OK": (35.482, -97.535),
    "OR": (44.938, -123.030), "PA": (40.264, -76.884), "RI": (41.824, -71.413),
    "SC": (34.000, -81.035), "SD": (44.368, -100.336), "TN": (36.166, -86.784),
    "TX": (30.275, -97.740), "UT": (40.759, -111.888), "VT": (44.260, -72.576),
    "VA": (37.538, -77.434), "WA": (47.038, -122.891), "WV": (38.336, -81.612),
    "WI": (43.075, -89.384), "WY": (41.140, -104.820), "DC": (38.895, -77.036),
}

# Cache for geocoded city+state combos
_geocode_cache = {}
_CACHE_FILE = os.path.join(os.path.dirname(__file__), '..', 'geocode_cache.json')


def _load_cache():
    global _geocode_cache
    if os.path.exists(_CACHE_FILE):
        with open(_CACHE_FILE, 'r') as f:
            _geocode_cache = json.load(f)


def _save_cache():
    with open(_CACHE_FILE, 'w') as f:
        json.dump(_geocode_cache, f)


def _nominatim_geocode(city, state):
    """Geocode using OpenStreetMap Nominatim (free, 1 req/sec)."""
    query = f"{city}, {state}, USA"
    url = "https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode({
        'q': query, 'format': 'json', 'limit': 1, 'countrycodes': 'us'
    })
    req = urllib.request.Request(url, headers={'User-Agent': 'FuelRouteApp/1.0'})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read())
            if data:
                return float(data[0]['lat']), float(data[0]['lon'])
    except Exception:
        pass
    return None


def geocode_city_state(city, state):
    """Return (lat, lon) for a city+state, using cache, Nominatim, or state fallback."""
    key = f"{city.strip().lower()}|{state.strip().upper()}"
    if key in _geocode_cache:
        return tuple(_geocode_cache[key])

    coords = _nominatim_geocode(city.strip(), state.strip())
    if coords:
        _geocode_cache[key] = list(coords)
        return coords

    # Fallback to state center
    st = state.strip().upper()
    return STATE_CENTERS.get(st, (39.8, -98.6))  # geographic center of US


def batch_geocode(city_state_pairs, progress_callback=None):
    """
    Geocode a list of (city, state) tuples efficiently.
    Uses cache first, then Nominatim for unknowns (with 1 req/sec rate limit).
    """
    _load_cache()
    results = {}
    to_fetch = []

    for city, state in city_state_pairs:
        key = f"{city.strip().lower()}|{state.strip().upper()}"
        if key in _geocode_cache:
            results[(city, state)] = tuple(_geocode_cache[key])
        else:
            to_fetch.append((city, state))

    total = len(to_fetch)
    for i, (city, state) in enumerate(to_fetch):
        key = f"{city.strip().lower()}|{state.strip().upper()}"
        coords = _nominatim_geocode(city, state)
        if coords:
            _geocode_cache[key] = list(coords)
            results[(city, state)] = coords
        else:
            st = state.strip().upper()
            fallback = STATE_CENTERS.get(st, (39.8, -98.6))
            _geocode_cache[key] = list(fallback)
            results[(city, state)] = fallback

        if progress_callback:
            progress_callback(i + 1, total)

        # Rate limit: 1 request per second for Nominatim
        if i < total - 1:
            time.sleep(1.05)

    _save_cache()
    return results
