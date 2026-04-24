import re
import json
from urllib.parse import urlencode
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from django.http import HttpResponse
from drf_spectacular.utils import extend_schema, OpenApiParameter, OpenApiExample
from api.routing import compute_route, osrm_geocode_address


# --- Shared response schema for OpenAPI docs ---
_ROUTE_RESPONSE = {
    'type': 'object',
    'properties': {
        'route': {
            'type': 'object',
            'properties': {
                'start': {'type': 'object'},
                'end': {'type': 'object'},
                'distance_miles': {'type': 'number', 'example': 2837.7},
                'duration_hours': {'type': 'number', 'example': 51.24},
                'polyline': {'type': 'string', 'description': 'Google-encoded polyline (only with detail=full)'},
            },
        },
        'fuel_stops': {
            'type': 'array',
            'items': {
                'type': 'object',
                'properties': {
                    'name': {'type': 'string', 'example': 'SHEETZ #639'},
                    'address': {'type': 'string'},
                    'city': {'type': 'string'},
                    'state': {'type': 'string'},
                    'latitude': {'type': 'number'},
                    'longitude': {'type': 'number'},
                    'retail_price_per_gallon': {'type': 'number', 'example': 3.059},
                    'mile_marker': {'type': 'number', 'example': 420},
                    'distance_from_route_miles': {'type': 'number', 'example': 5.2},
                },
            },
        },
        'cost_summary': {
            'type': 'object',
            'properties': {
                'total_distance_miles': {'type': 'number', 'example': 2837.7},
                'total_gallons': {'type': 'number', 'example': 279.84},
                'total_fuel_cost': {'type': 'number', 'example': 860.19},
                'fuel_stops': {'type': 'integer', 'example': 7},
            },
        },
        'map_url': {'type': 'string', 'description': 'URL to interactive route map'},
        'vehicle_assumptions': {
            'type': 'object',
            'properties': {
                'max_range_miles': {'type': 'integer', 'example': 500},
                'miles_per_gallon': {'type': 'integer', 'example': 10},
            },
        },
    },
}

_DETAIL_PARAM = OpenApiParameter(
    name='detail', type=str, location=OpenApiParameter.QUERY, required=False,
    description='Set to "full" to include route geometry array and polyline (large payload). Default omits them.',
    examples=[OpenApiExample('Summary (default)', value='summary'), OpenApiExample('Full geometry', value='full')],
)


def parse_location(loc_str):
    """
    Parse a location string. Accepts:
    - "lat,lon" (e.g. "33.749,-84.388")
    - Address/city string (geocoded via Nominatim)
    Returns (lat, lon) tuple.
    """
    loc_str = loc_str.strip()
    match = re.match(r'^(-?\d+\.?\d*)\s*,\s*(-?\d+\.?\d*)$', loc_str)
    if match:
        return float(match.group(1)), float(match.group(2))

    result = osrm_geocode_address(loc_str)
    if result is None:
        raise ValueError(f"Could not geocode location: '{loc_str}'")
    return result


class RouteView(APIView):
    """
    GET /api/route/?start=...&end=...

    Single API endpoint: computes an optimal fuel-stop route between two US locations.
    Returns route summary, cost-effective fuel stops, total fuel cost, and a map_url.
    """

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name='start', type=str, location=OpenApiParameter.QUERY, required=True,
                description='Start location — coordinates ("lat,lon") or city name',
                examples=[
                    OpenApiExample('Coordinates', value='40.7128,-74.0060'),
                    OpenApiExample('City name', value='New York, NY'),
                ],
            ),
            OpenApiParameter(
                name='end', type=str, location=OpenApiParameter.QUERY, required=True,
                description='End location — coordinates ("lat,lon") or city name',
                examples=[
                    OpenApiExample('Coordinates', value='34.0522,-118.2437'),
                    OpenApiExample('City name', value='Los Angeles, CA'),
                ],
            ),
            _DETAIL_PARAM,
        ],
        responses={200: _ROUTE_RESPONSE},
        summary='Compute fuel-optimized route (GET)',
        description=(
            'Pass start and end as query parameters. '
            'Accepts `lat,lon` strings or city/address names. '
            'Response includes a `map_url` link to an interactive route map.'
        ),
    )
    def get(self, request):
        start = request.query_params.get('start')
        end = request.query_params.get('end')

        if not start or not end:
            return Response(
                {'error': 'Both "start" and "end" query parameters are required.',
                 'usage': 'GET /api/route/?start=New+York,+NY&end=Los+Angeles,+CA'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            start_lat, start_lon = parse_location(start)
            end_lat, end_lon = parse_location(end)
        except ValueError as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)

        try:
            result = compute_route(start_lat, start_lon, end_lat, end_lon)
        except Exception as e:
            return Response(
                {'error': f'Route computation failed: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        detail = request.query_params.get('detail', '')
        result = _prepare_response(result, detail, request, start, end)
        return Response(result)


def _prepare_response(result, detail, request, start_str, end_str):
    """Strip heavy geometry unless detail=full; inject map_url."""
    map_qs = urlencode({'start': start_str, 'end': end_str})
    result['map_url'] = request.build_absolute_uri('/api/route/map/?' + map_qs)

    if detail != 'full':
        result['route'].pop('geometry', None)
        result['route'].pop('polyline', None)

    return result


class RouteMapView(APIView):
    """Render an interactive Leaflet map for the computed route."""
    authentication_classes = []
    permission_classes = []

    @extend_schema(exclude=True)  # not a JSON endpoint
    def get(self, request):
        start = request.query_params.get('start')
        end = request.query_params.get('end')

        if not start or not end:
            return HttpResponse('<h3>Missing start and end parameters</h3>', status=400)

        try:
            start_lat, start_lon = parse_location(start)
            end_lat, end_lon = parse_location(end)
        except ValueError as e:
            return HttpResponse(f'<h3>Could not geocode: {e}</h3>', status=400)

        try:
            result = compute_route(start_lat, start_lon, end_lat, end_lon)
        except Exception as e:
            return HttpResponse(f'<h3>Error: {e}</h3>', status=500)

        route_coords_js = json.dumps(result['route']['geometry'])
        fuel_stops_js = json.dumps(result['fuel_stops'])
        cost = result['cost_summary']
        s = result['route']['start']
        e = result['route']['end']

        html = f"""<!DOCTYPE html>
<html>
<head>
    <title>Fuel Route: {start} to {end}</title>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css" />
    <style>
        * {{ margin:0; padding:0; box-sizing:border-box; }}
        body {{ font-family: 'Segoe UI', Arial, sans-serif; }}
        #map {{ height: 70vh; width: 100%; }}
        .panel {{ padding: 20px; background: #1a1a2e; color: #eee; }}
        .panel h2 {{ color: #00d4ff; margin-bottom: 10px; }}
        .stats {{ display: flex; gap: 16px; flex-wrap: wrap; margin-bottom: 12px; }}
        .stat {{ background: #16213e; padding: 12px 20px; border-radius: 8px; text-align: center; }}
        .stat .val {{ font-size: 1.4em; font-weight: bold; color: #00d4ff; }}
        .stat .lbl {{ font-size: 0.8em; color: #aaa; margin-top: 2px; }}
        .stops {{ display: flex; gap: 10px; flex-wrap: wrap; }}
        .stop {{ background: #16213e; padding: 10px 14px; border-radius: 8px; font-size: 0.9em; }}
        .stop b {{ color: #ffc107; }}
    </style>
</head>
<body>
    <div class="panel">
        <h2>&#128663; {start} &rarr; {end}</h2>
        <div class="stats">
            <div class="stat"><div class="val">{cost['total_distance_miles']} mi</div><div class="lbl">Distance</div></div>
            <div class="stat"><div class="val">{result['route']['duration_hours']} hrs</div><div class="lbl">Duration</div></div>
            <div class="stat"><div class="val">{cost['fuel_stops']}</div><div class="lbl">Fuel Stops</div></div>
            <div class="stat"><div class="val">{cost['total_gallons']} gal</div><div class="lbl">Gallons</div></div>
            <div class="stat"><div class="val" style="color:#4caf50">${cost['total_fuel_cost']}</div><div class="lbl">Total Fuel Cost</div></div>
        </div>
        <div class="stops" id="stops"></div>
    </div>
    <div id="map"></div>
    <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
    <script>
        var map = L.map('map').setView([39.8,-98.6], 5);
        L.tileLayer('https://{{s}}.tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png', {{
            attribution: '&copy; OpenStreetMap contributors'
        }}).addTo(map);

        var coords = {route_coords_js};
        var line = L.polyline(coords, {{color:'#2196F3',weight:4,opacity:0.85}}).addTo(map);
        map.fitBounds(line.getBounds().pad(0.08));

        L.marker([{s['latitude']},{s['longitude']}], {{
            icon: L.divIcon({{html:'<div style="font-size:26px">&#x1F7E2;</div>',className:'',iconSize:[28,28]}})
        }}).addTo(map).bindPopup('<b>Start:</b> {start}');
        L.marker([{e['latitude']},{e['longitude']}], {{
            icon: L.divIcon({{html:'<div style="font-size:26px">&#x1F534;</div>',className:'',iconSize:[28,28]}})
        }}).addTo(map).bindPopup('<b>End:</b> {end}');

        var stops = {fuel_stops_js};
        var html = '';
        stops.forEach(function(st, i) {{
            L.marker([st.latitude, st.longitude], {{
                icon: L.divIcon({{html:'<div style="font-size:22px">&#9981;</div>',className:'',iconSize:[24,24]}})
            }}).addTo(map).bindPopup(
                '<b>Stop '+(i+1)+': '+st.name+'</b><br>'+
                st.address+', '+st.city+', '+st.state+'<br>'+
                '<b>$'+st.retail_price_per_gallon+'/gal</b> &bull; Mile '+st.mile_marker
            );
            html += '<div class="stop">&#9981; <b>#'+(i+1)+'</b> '+st.name+' ('+st.city+', '+st.state+') &mdash; <b>$'+st.retail_price_per_gallon+'/gal</b> mi '+st.mile_marker+'</div>';
        }});
        document.getElementById('stops').innerHTML = html;
    </script>
</body>
</html>"""
        return HttpResponse(html, content_type='text/html')
