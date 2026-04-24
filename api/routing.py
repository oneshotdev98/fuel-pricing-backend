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
import json
import math
import requests
from django.conf import settings
from api.models import FuelStation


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
    """Return distance in miles between two points."""
    R = 3958.8  # Earth radius in miles
    rlat1, rlat2 = math.radians(lat1), math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(rlat1) * math.cos(rlat2) * math.sin(dlon / 2) ** 2
    return R * 2 * math.asin(math.sqrt(a))


# ---------------------------------------------------------------------------
# OSRM API calls
# ---------------------------------------------------------------------------
def osrm_route(coords_list, overview='full', steps=False):
    """
    Call OSRM route API.
    coords_list: list of (lon, lat) tuples (OSRM uses lon,lat order!)
    Returns the parsed JSON response.
    """
    coords_str = ';'.join(f"{lon},{lat}" for lon, lat in coords_list)
    url = (
        f"{settings.OSRM_BASE_URL}/route/v1/driving/{coords_str}"
        f"?overview={overview}&geometries=polyline&steps={'true' if steps else 'false'}"
    )
    resp = requests.get(url, headers={'User-Agent': 'FuelRouteApp/1.0'}, timeout=30)
    return resp.json()


def osrm_geocode_address(address):
    """
    Use Nominatim to geocode a US address into (lat, lon).
    Falls back to subprocess curl if requests fails due to SSL.
    """
    import subprocess, urllib.parse
    url = 'https://nominatim.openstreetmap.org/search?' + urllib.parse.urlencode({
        'q': address, 'format': 'json', 'limit': 1, 'countrycodes': 'us'
    })
    try:
        result = subprocess.run(
            ['curl', '-s', '--max-time', '10', '-H', 'User-Agent: FuelRouteApp/1.0', url],
            capture_output=True, text=True, timeout=15
        )
        data = json.loads(result.stdout)
        if data:
            return float(data[0]['lat']), float(data[0]['lon'])
    except Exception:
        pass
    return None


# ---------------------------------------------------------------------------
# Sample points along polyline at regular mile intervals
# ---------------------------------------------------------------------------
def sample_route_points(polyline_points, interval_miles=50):
    """
    Walk along the polyline and yield (lat, lon, cumulative_miles) at regular intervals.
    """
    if not polyline_points:
        return []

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

    # Always include final point
    last = polyline_points[-1]
    samples.append((last[0], last[1], cum_dist))
    return samples, cum_dist


# ---------------------------------------------------------------------------
# Find fuel stations near the route corridor
# ---------------------------------------------------------------------------
def find_stations_near_route(route_samples, corridor_miles=25):
    """
    Find fuel stations near sampled route points.
    Uses segmented bounding-box queries for efficiency.
    route_samples: list of (lat, lon, cumulative_miles)
    """
    deg_per_mile_lat = 1.0 / 69.0
    deg_per_mile_lon = 1.0 / 54.6
    lat_buf = corridor_miles * deg_per_mile_lat
    lon_buf = corridor_miles * deg_per_mile_lon

    # Query stations in segments along the route (every ~100 miles)
    seen_ids = set()
    nearby = []

    # Sample every 2nd point for DB queries
    query_points = route_samples[::2]

    for lat, lon, mile in query_points:
        stations = FuelStation.objects.filter(
            latitude__isnull=False,
            latitude__gte=lat - lat_buf,
            latitude__lte=lat + lat_buf,
            longitude__gte=lon - lon_buf,
            longitude__lte=lon + lon_buf,
        ).order_by('retail_price')[:20]  # Limit per segment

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
    """
    Given sampled route points with cumulative distances and nearby stations,
    select optimal (cheapest) fuel stops such that the vehicle never runs
    out of fuel (max_range between stops).

    nearby_stations: list of (station, dist_from_route, approx_mile_marker)
    Returns list of selected stations with mile markers and a cost summary.
    """
    if max_range is None:
        max_range = settings.VEHICLE_MAX_RANGE_MILES
    if mpg is None:
        mpg = settings.VEHICLE_MPG

    if total_distance <= max_range:
        gallons = total_distance / mpg
        return [], {
            'total_distance_miles': round(total_distance, 1),
            'total_gallons': round(gallons, 2),
            'total_fuel_cost': 0,
            'fuel_stops': 0,
        }

    # Build station list with mile markers (already provided from find_stations_near_route)
    station_mile_markers = [
        (station, mile, dist)
        for station, dist, mile in nearby_stations
    ]
    station_mile_markers.sort(key=lambda x: x[1])

    # Greedy algorithm: at each refueling window, pick the cheapest station
    selected_stops = []
    current_mile = 0  # start position
    fuel_remaining_miles = max_range  # start with full tank

    while current_mile + fuel_remaining_miles < total_distance:
        # We need to stop before running out of fuel
        # Look for stations between current_mile and current_mile + fuel_remaining_miles
        # But leave some buffer - stop in the window [current_mile + max_range*0.4, current_mile + fuel_remaining_miles]
        window_start = current_mile + max_range * 0.3
        window_end = current_mile + fuel_remaining_miles

        candidates = [
            (s, mile, dist) for s, mile, dist in station_mile_markers
            if window_start <= mile <= window_end
        ]

        if not candidates:
            # Widen window - take anything we can reach
            candidates = [
                (s, mile, dist) for s, mile, dist in station_mile_markers
                if current_mile < mile <= window_end
            ]

        if not candidates:
            # No stations reachable - this shouldn't happen on major US routes
            # but handle gracefully
            break

        # Pick the cheapest station in the window
        best = min(candidates, key=lambda x: x[0].retail_price)
        station, stop_mile, dist_from_route = best

        selected_stops.append({
            'station': station,
            'mile_marker': round(stop_mile, 1),
            'distance_from_route_miles': round(dist_from_route, 1),
        })

        # Update position and fuel
        fuel_remaining_miles = max_range  # full tank after refueling
        current_mile = stop_mile

    # Calculate total cost
    total_gallons = total_distance / mpg
    # Approximate: split gallons evenly across stops, price at each stop
    if selected_stops:
        gallons_per_stop = total_gallons / len(selected_stops)
        total_cost = sum(
            gallons_per_stop * s['station'].retail_price
            for s in selected_stops
        )
        # More accurate: gallons based on distance to next stop
        # Recalculate with actual segments
        total_cost = 0
        stops_with_start = [0] + [s['mile_marker'] for s in selected_stops] + [total_distance]
        for i in range(len(stops_with_start) - 1):
            seg_dist = stops_with_start[i + 1] - stops_with_start[i]
            seg_gallons = seg_dist / mpg
            # Cost charged at the station where you fill up (the start of segment, except first)
            if i > 0:
                price = selected_stops[i - 1]['station'].retail_price
            else:
                # First segment: assume you start with just enough fuel or price at first stop
                price = selected_stops[0]['station'].retail_price if selected_stops else 0
            total_cost += seg_gallons * price
    else:
        total_cost = 0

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
    Makes 1-2 OSRM API calls total.
    """
    # 1. Get initial route from OSRM (call #1)
    osrm_data = osrm_route([(start_lon, start_lat), (end_lon, end_lat)])

    if osrm_data.get('code') != 'Ok':
        raise ValueError(f"OSRM routing failed: {osrm_data.get('message', 'Unknown error')}")

    route = osrm_data['routes'][0]
    geometry = route['geometry']
    total_distance_meters = route['distance']
    total_duration_seconds = route['duration']
    total_distance_miles = total_distance_meters * 0.000621371

    # 2. Decode polyline and sample points
    polyline_points = decode_polyline(geometry)
    route_samples, computed_distance = sample_route_points(polyline_points, interval_miles=30)

    # Use OSRM's distance (more accurate than polyline sampling)
    total_distance = total_distance_miles

    # 3. Find nearby fuel stations
    nearby_stations = find_stations_near_route(route_samples, corridor_miles=25)

    # 4. Optimize fuel stops
    selected_stops, cost_summary = optimize_fuel_stops(
        route_samples, total_distance, nearby_stations
    )

    # 5. If we have fuel stops, get a refined route through them (call #2)
    waypoints_coords = [(start_lon, start_lat)]
    for stop in selected_stops:
        s = stop['station']
        waypoints_coords.append((s.longitude, s.latitude))
    waypoints_coords.append((end_lon, end_lat))

    final_route_data = None
    if len(selected_stops) > 0:
        final_osrm = osrm_route(waypoints_coords)
        if final_osrm.get('code') == 'Ok':
            final_route_data = final_osrm['routes'][0]

    # Build response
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
            'retail_price_per_gallon': round(s.retail_price, 3),
            'mile_marker': stop['mile_marker'],
            'distance_from_route_miles': stop['distance_from_route_miles'],
        })

    # Use final route geometry if available, otherwise initial
    if final_route_data:
        route_geometry = decode_polyline(final_route_data['geometry'])
        route_distance = final_route_data['distance'] * 0.000621371
        route_duration = final_route_data['duration']
    else:
        route_geometry = polyline_points
        route_distance = total_distance
        route_duration = total_duration_seconds

    return {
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
