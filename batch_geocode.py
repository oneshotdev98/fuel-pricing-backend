"""
Batch geocoder that uses Nominatim to geocode all unique city+state pairs
from the fuel stations CSV. Saves results to geocode_cache.json.
Run this once: python3 batch_geocode.py
Takes ~65 min for ~3900 cities at 1 req/sec.
You can interrupt and restart — it uses the cache file.
"""
import csv
import json
import os
import sys
import time
import urllib.request
import urllib.parse

CACHE_FILE = 'geocode_cache.json'
CSV_FILE = 'fuel-prices-for-be-assessment.csv'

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
    "BC": (49.246, -123.116), "ON": (43.651, -79.347), "AB": (51.045, -114.057),
    "QC": (46.814, -71.208), "MB": (49.895, -97.138), "SK": (50.445, -104.619),
}


def nominatim_geocode(city, state):
    query = f"{city}, {state}, USA"
    url = "https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode({
        'q': query, 'format': 'json', 'limit': 1, 'countrycodes': 'us'
    })
    req = urllib.request.Request(url, headers={'User-Agent': 'FuelRouteApp/1.0'})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read())
            if data:
                return [float(data[0]['lat']), float(data[0]['lon'])]
    except Exception as e:
        print(f"  Error geocoding {city}, {state}: {e}")
    return None


def main():
    # Load cache
    cache = {}
    if os.path.exists(CACHE_FILE):
        with open(CACHE_FILE, 'r') as f:
            cache = json.load(f)

    # Get unique city+state pairs
    pairs = set()
    with open(CSV_FILE, 'r', encoding='utf-8-sig') as f:
        for row in csv.DictReader(f):
            pairs.add((row['City'].strip(), row['State'].strip()))

    # Filter out already cached
    to_fetch = []
    for city, state in sorted(pairs):
        key = f"{city.lower()}|{state.upper()}"
        if key not in cache:
            to_fetch.append((city, state))

    print(f"Total unique city+state: {len(pairs)}")
    print(f"Already cached: {len(pairs) - len(to_fetch)}")
    print(f"Need to geocode: {len(to_fetch)}")
    print(f"Estimated time: {len(to_fetch)} seconds ({len(to_fetch)//60} min)")
    print()

    for i, (city, state) in enumerate(to_fetch):
        key = f"{city.lower()}|{state.upper()}"
        coords = nominatim_geocode(city, state)
        if coords:
            cache[key] = coords
        else:
            fallback = STATE_CENTERS.get(state.upper(), [39.8, -98.6])
            cache[key] = list(fallback)
            print(f"  FALLBACK for {city}, {state}")

        if (i + 1) % 25 == 0:
            # Save periodically
            with open(CACHE_FILE, 'w') as f:
                json.dump(cache, f)
            print(f"  Progress: {i+1}/{len(to_fetch)} ({100*(i+1)//len(to_fetch)}%)")

        time.sleep(1.05)

    # Final save
    with open(CACHE_FILE, 'w') as f:
        json.dump(cache, f)
    print(f"\nDone! Cached {len(cache)} city+state pairs.")


if __name__ == '__main__':
    main()
