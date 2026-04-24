"""
Views for the Fuel-Optimized Route API.
"""
import json
import logging
from urllib.parse import urlencode

from django.http import HttpResponse
from django.template.loader import render_to_string
from drf_spectacular.utils import (
    OpenApiExample,
    OpenApiParameter,
    extend_schema,
)
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from api.routing import compute_route
from api.utils import parse_location

logger = logging.getLogger(__name__)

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
                'polyline': {
                    'type': 'string',
                    'description': 'Google-encoded polyline (only with detail=full)',
                },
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
    name='detail',
    type=str,
    location=OpenApiParameter.QUERY,
    required=False,
    description=(
        'Set to "full" to include route geometry array and polyline '
        '(large payload). Default omits them.'
    ),
    examples=[
        OpenApiExample('Summary (default)', value='summary'),
        OpenApiExample('Full geometry', value='full'),
    ],
)


class RouteView(APIView):
    """
    Compute an optimal fuel-stop route between two US locations.

    Accepts both GET and POST requests with ``start`` and ``end`` parameters.
    Returns route summary, cost-effective fuel stops, total fuel cost, and a ``map_url``.
    """

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name='start',
                type=str,
                location=OpenApiParameter.QUERY,
                required=True,
                description='Start location — coordinates ("lat,lon") or city name',
                examples=[
                    OpenApiExample('Coordinates', value='40.7128,-74.0060'),
                    OpenApiExample('City name', value='New York, NY'),
                ],
            ),
            OpenApiParameter(
                name='end',
                type=str,
                location=OpenApiParameter.QUERY,
                required=True,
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
                {
                    'error': 'Both "start" and "end" query parameters are required.',
                    'usage': 'GET /api/route/?start=New+York,+NY&end=Los+Angeles,+CA',
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            start_lat, start_lon = parse_location(start)
            end_lat, end_lon = parse_location(end)
        except ValueError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        try:
            result = compute_route(start_lat, start_lon, end_lat, end_lon)
        except Exception:
            logger.exception("Route computation failed for %s -> %s", start, end)
            return Response(
                {'error': 'Route computation failed. Please try again later.'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        detail = request.query_params.get('detail', '')
        result = _prepare_response(result, detail, request, start, end)
        return Response(result)


def _prepare_response(
    result: dict, detail: str, request, start_str: str, end_str: str,
) -> dict:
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

    @extend_schema(exclude=True)
    def get(self, request):
        start = request.query_params.get('start')
        end = request.query_params.get('end')

        if not start or not end:
            return HttpResponse('<h3>Missing start and end parameters</h3>', status=400)

        try:
            start_lat, start_lon = parse_location(start)
            end_lat, end_lon = parse_location(end)
        except ValueError as exc:
            return HttpResponse(f'<h3>Could not geocode: {exc}</h3>', status=400)

        try:
            result = compute_route(start_lat, start_lon, end_lat, end_lon)
        except Exception:
            logger.exception("Map route computation failed for %s -> %s", start, end)
            return HttpResponse('<h3>Route computation error</h3>', status=500)

        context = {
            'start': start,
            'end': end,
            'route_coords_js': json.dumps(result['route']['geometry']),
            'fuel_stops_js': json.dumps(result['fuel_stops']),
            'cost': result['cost_summary'],
            'duration_hours': result['route']['duration_hours'],
            'start_lat': result['route']['start']['latitude'],
            'start_lon': result['route']['start']['longitude'],
            'end_lat': result['route']['end']['latitude'],
            'end_lon': result['route']['end']['longitude'],
        }
        html = render_to_string('api/route_map.html', context)
        return HttpResponse(html, content_type='text/html')
