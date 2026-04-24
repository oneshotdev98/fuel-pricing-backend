"""
Core routing and fuel optimization logic.

Strategy:
1. Call OSRM once to get route geometry between start and end.
2. Decode the polyline into a list of coordinates.
3. Sample points along the route at regular intervals.
4. For each potential fuel stop window (every ~400 miles to stay under 500),
   find nearby fuel stations and pick the cheapest.
5. Optionally call OSRM once more with waypoints to get the final route
   through the selected fuel stops.
"""
import hashlib
import logging
import math
import urllib.parse

import requests
from django.conf import settings
from django.core.cache import cache
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from api.models import FuelStation

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# HTTP session with retry/backoff for external API calls
# ---------------------------------------------------------------------------
_http_session = None


def _get_http_session():
    """Return a shared requests Session with retry/backoff configured."""
    global _http_session
    if _http_session is None:
        _http_session = requests.Session()
        retry_strategy = Retry(
            total=3,
            backoff_factor=1,
            status_forcelist=[429, 500, 502, 503, 504],
            allowed_methods=["GET"],
        )
        adapter = HTTPAdapter(max_retries=retry_strategy)
        _http_session.mount("http://", adapter)
        _http_session.mount("https://", adapter)
        _http_session.headers.update({"User-Agent": "FuelRouteApp/1.0"})
    return _http_session


# ---------------------------------------------------------------------------
# Polyline decoding (Google encoded polyline format used by OSRM)
# ---------------------------------------------------------------------------
def decode_polyline(encoded):
    """Decode a Google-encoded polyline string into a list of (lat, lon) tuples."""
    points = []
    idx, lat, lng = 0, 0, 0
    while idx < len(encoded):
        for var in ('lat', 'lng'):
            shift, result = 0, 0
            while True:
                b = ord(encoded[idx]) - 63
                idx += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            dlat_or_dlng = (~(result >> 1)) if (result & 1) else (result >> 1)
            if var == 'lat':
                lat += dlat_or_dlng
            else:
                lng += dlat_or_dlng
        points.append((lat / 1e5, lng / 1e5))
    return points


# ---------------------------------------------------------------------------
# Haversine distance
# ---------------------------------------------------------------------------
def haversine(lat1, lon1, lat2, lon2):
    """Return distance in miles between two geographic points."""
    R = 3958.8  # Earth radius in miles
    rlat1, rlat2 = math.radians(lat1), math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(rlat1) * math.cos(rlat2) * math.sin(dlon / 2) ** 2
    )
    return R * 2 * math.asin(math.sqrt(a))


# ---------------------------------------------------------------------------
# OSRM API calls
# ---------------------------------------------------------------------------
def osrm_route(coords_list, overview='full', steps=False):
    """
    Call OSRM route API.
    coords_list: list of (lon, lat) tuples (OSRM uses lon,lat order!)
    """
    coords_str = ';'.join(f"{lon},{lat}" for lon, lat in coords_list)
    steps_str = 'true' if steps else 'false'
    url = (
        f"{settings.OSRM_BASE_URL}/route/v1/driving/{coords_str}"
        f"?overview={overview}&geometries=polyline&steps={steps_str}"
    )
    session = _get_http_session()
    resp = session.get(url, timeout=30)
    resp.raise_for_status()
    return resp.json()


def osrm_geocode_address(address):
    """Use Nominatim to geocode a US address into (lat, lon)."""
    cache_key = f"geocode:{hashlib.md5(address.lower().encode()).hexdigest()}"
    cached = cache.get(cache_key)
    if cached is not None:
        return tuple(cached)

    url = 'https://nominatim.openstreetmap.org/search?' + urllib.parse.urlencode({
        'q': address, 'format': 'json', 'limit': 1, 'countrycodes': 'us',
    })
    session = _get_http_session()
    try:
        resp = session.get(url, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        if data:
            result = (float(data[0]['lat']), float(data[0]['lon']))
            cache.set(cache_key, list(result), timeout=86400 * 7)
            return result
    except requests.RequestException:
        logger.warning("Nominatim geocoding failed for: %s", address)
    return None


# ---------------------------------------------------------------------------
# Sample points along polyline at regular mile intervals
# ---------------------------------------------------------------------------
def sample_route_points(polyline_points, interval_miles=50):
    """Walk along the polyline and return (samples, total_distance)."""
    if not polyline_points:
        return [], 0.0

    samples = [(polyline_points[0][0], polyline_points[0][1], 0.0)]
    cum_dist = 0.0
    next_sample = interval_miles

    for i in range(1, len(polyline_points)):
        lat1, lon1 = polyline_points[i - 1]
        lat2, lon2 = polyline_points[i]
        seg_dist = haversine(lat1, lon1, lat2, lon2)
        cum_dist += seg_dist

        while cum_dist >= next_sample:
            samples.append((lat2, lon2, next_sample))
            next_sample += interval_miles

    last = polyline_points[-1]
    samples.append((last[0], last[1], cum_dist))
    return samples, cum_dist


# ---------------------------------------------------------------------------
# Find fuel stations near the route corridor
# ---------------------------------------------------------------------------
def find_stations_near_route(route_samples, corridor_miles=25):
    """Find fuel stations near sampled route points using bounding-box queries."""
    deg_per_mile_lat = 1.0 / 69.0
    deg_per_mile_lon = 1.0 / 54.6
    lat_buf = corridor_miles * deg_per_mile_lat
    lon_buf = corridor_miles * deg_per_mile_lon

    seen_ids = set()
    nearby = []
    query_points = route_samples[::2]

    for lat, lon, mile in query_points:
        stations = FuelStation.objects.filter(
            latitude__isnull=False,
            latitude__gte=lat - lat_buf,
            latitude__lte=lat + lat_buf,
            longitude__gte=lon - lon_buf,
            longitude__lte=lon + lon_buf,
        ).order_by('retail_price')[:20]

        for station in stations:
            if station.id in seen_ids:
                continue
            seen_ids.add(station.id)
            dist = haversine(station.latitude, station.longitude, lat, lon)
            if dist <= corridor_miles:
                nearby.append((station, dist, mile))

    return nearby


# ---------------------------------------------------------------------------
# Fuel stop optimization: greedy cheapest-within-range
# ---------------------------------------------------------------------------
def optimize_fuel_stops(route_samples, total_distance, nearby_stations,
                        max_range=None, mpg=None):
    """Select optimal (cheapest) fuel stops so the vehicle never runs out of fuel."""
    if max_range is None:
        max_range = settings.VEHICLE_MAX_RANGE_MILES
    if mpg is None:
        mpg = settings.VEHICLE_MPG

    total_gallons = total_distance / mpg

    if total_distance <= max_range:
        return [], {
            'total_distance_miles': round(total_distance, 1),
            'total_gallons': round(total_gallons, 2),
            'total_fuel_cost': 0,
            'fuel_stops': 0,
        }

    station_mile_markers = [
        (station, mile, dist)
        for station, dist, mile in nearby_stations
    ]
    station_mile_markers.sort(key=lambda x: x[1])

    selected_stops = []
    current_mile = 0.0
    fuel_remaining_miles = float(max_range)

    while current_mile + fuel_remaining_miles < total_distance:
        window_start = current_mile + max_range * 0.3
        window_end = current_mile + fuel_remaining_miles

        candidates = [
            (s, mile, dist) for s, mile, dist in station_mile_markers
            if window_start <= mile <= window_end
        ]

        if not candidates:
            candidates = [
                (s, mile, dist) for s, mile, dist in station_mile_markers
                if current_mile < mile <= window_end
            ]

        if not candidates:
            logger.warning(
                "No fuel stations reachable at mile %.1f (range %.1f).",
                current_mile, fuel_remaining_miles,
            )
            break

        best = min(candidates, key=lambda x: float(x[0].retail_price))
        station, stop_mile, dist_from_route = best

        selected_stops.append({
            'station': station,
            'mile_marker': round(stop_mile, 1),
            'distance_from_route_miles': round(dist_from_route, 1),
        })

        fuel_remaining_miles = float(max_range)
        current_mile = stop_mile

    # Calculate segment-based fuel cost
    total_cost = 0.0
    if selected_stops:
        milestones = (
            [0.0]
            + [s['mile_marker'] for s in selected_stops]
            + [total_distance]
        )
        for i in range(len(milestones) - 1):
            seg_dist = milestones[i + 1] - milestones[i]
            seg_gallons = seg_dist / mpg
            if i > 0:
                price = float(selected_stops[i - 1]['station'].retail_price)
            else:
                price = float(selected_stops[0]['station'].retail_price)
            total_cost += seg_gallons * price

    summary = {
        'total_distance_miles': round(total_distance, 1),
        'total_gallons': round(total_gallons, 2),
        'total_fuel_cost': round(total_cost, 2),
        'fuel_stops': len(selected_stops),
    }

    return selected_stops, summary


# ---------------------------------------------------------------------------
# Main route computation
# ---------------------------------------------------------------------------
def compute_route(start_lat, start_lon, end_lat, end_lon):
    """
    Main entry point: compute route with optimal fuel stops.
    Makes 1-2 OSRM API calls total. Results cached for 1 hour.
    """
    cache_key = (
        f"route:{start_lat:.5f},{start_lon:.5f}"
        f":{end_lat:.5f},{end_lon:.5f}"
    )
    cached_result = cache.get(cache_key)
    if cached_result is not None:
        logger.info("Returning cached route for %s", cache_key)
        return cached_result

    logger.info(
        "Computing route: (%.4f, %.4f) -> (%.4f, %.4f)",
        start_lat, start_lon, end_lat, end_lon,
    )
    osrm_data = osrm_route([(start_lon, start_lat), (end_lon, end_lat)])

    if osrm_data.get('code') != 'Ok':
        msg = osrm_data.get('message', 'Unknown error')
        raise ValueError(f"OSRM routing failed: {msg}")

    route = osrm_data['routes'][0]
    geometry = route['geometry']
    total_distance_miles = route['distance'] * 0.000621371
    total_duration_seconds = route['duration']

    polyline_points = decode_polyline(geometry)
    route_samples, _computed_distance = sample_route_points(
        polyline_points, interval_miles=30,
    )

    total_distance = total_distance_miles
    nearby_stations = find_stations_near_route(route_samples, corridor_miles=25)
    logger.info("Found %d candidate fuel stations along route", len(nearby_stations))

    selected_stops, cost_summary = optimize_fuel_stops(
        route_samples, total_distance, nearby_stations,
    )

    waypoints_coords = [(start_lon, start_lat)]
    for stop in selected_stops:
        s = stop['station']
        waypoints_coords.append((s.longitude, s.latitude))
    waypoints_coords.append((end_lon, end_lat))

    final_route_data = None
    if selected_stops:
        try:
            final_osrm = osrm_route(waypoints_coords)
            if final_osrm.get('code') == 'Ok':
                final_route_data = final_osrm['routes'][0]
        except requests.RequestException:
            logger.warning("Failed to get refined route through fuel stops")

    fuel_stops_data = []
    for stop in selected_stops:
        s = stop['station']
        fuel_stops_data.append({
            'name': s.name,
            'address': s.address,
            'city': s.city,
            'state': s.state,
            'latitude': s.latitude,
            'longitude': s.longitude,
            'retail_price_per_gallon': round(float(s.retail_price), 3),
            'mile_marker': stop['mile_marker'],
            'distance_from_route_miles': stop['distance_from_route_miles'],
        })

    if final_route_data:
        route_geometry = decode_polyline(final_route_data['geometry'])
        route_distance = final_route_data['distance'] * 0.000621371
        route_duration = final_route_data['duration']
    else:
        route_geometry = polyline_points
        route_distance = total_distance
        route_duration = total_duration_seconds

    result = {
        'route': {
            'start': {'latitude': start_lat, 'longitude': start_lon},
            'end': {'latitude': end_lat, 'longitude': end_lon},
            'distance_miles': round(route_distance, 1),
            'duration_hours': round(route_duration / 3600, 2),
            'geometry': [[round(p[0], 5), round(p[1], 5)] for p in route_geometry],
            'polyline': final_route_data['geometry'] if final_route_data else geometry,
        },
        'fuel_stops': fuel_stops_data,
        'cost_summary': cost_summary,
        'vehicle_assumptions': {
            'max_range_miles': settings.VEHICLE_MAX_RANGE_MILES,
            'miles_per_gallon': settings.VEHICLE_MPG,
        },
    }

    cache.set(cache_key, result, timeout=3600)
    return result
