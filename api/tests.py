"""
Comprehensive tests for the Fuel-Optimized Route API.
"""
from decimal import Decimal
from unittest.mock import patch, MagicMock

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from api.models import FuelStation
from api.routing import decode_polyline, haversine, sample_route_points, optimize_fuel_stops
from api.utils import parse_location


# ---------------------------------------------------------------------------
# Unit Tests: Core algorithms
# ---------------------------------------------------------------------------
class HaversineTests(TestCase):
    """Tests for the haversine distance function."""

    def test_same_point_returns_zero(self):
        self.assertAlmostEqual(haversine(40.0, -74.0, 40.0, -74.0), 0.0, places=5)

    def test_known_distance_ny_to_la(self):
        """New York to Los Angeles is approximately 2,451 miles (great-circle)."""
        dist = haversine(40.7128, -74.0060, 34.0522, -118.2437)
        self.assertAlmostEqual(dist, 2451, delta=50)

    def test_short_distance(self):
        """Two nearby points should return a small distance."""
        dist = haversine(40.7128, -74.0060, 40.7228, -74.0160)
        self.assertGreater(dist, 0)
        self.assertLess(dist, 5)


class DecodePolylineTests(TestCase):
    """Tests for Google polyline decoding."""

    def test_simple_polyline(self):
        encoded = "_p~iF~ps|U_ulLnnqC_mqNvxq`@"
        points = decode_polyline(encoded)
        self.assertEqual(len(points), 3)
        self.assertAlmostEqual(points[0][0], 38.5, places=1)
        self.assertAlmostEqual(points[0][1], -120.2, places=1)

    def test_empty_string(self):
        points = decode_polyline("")
        self.assertEqual(points, [])


class SampleRoutePointsTests(TestCase):
    """Tests for route point sampling."""

    def test_empty_input(self):
        samples, dist = sample_route_points([], interval_miles=50)
        self.assertEqual(samples, [])
        self.assertEqual(dist, 0.0)

    def test_single_point(self):
        samples, dist = sample_route_points([(40.0, -74.0)], interval_miles=50)
        self.assertEqual(len(samples), 2)

    def test_samples_include_start_and_end(self):
        points = [(40.0, -74.0), (41.0, -75.0), (42.0, -76.0)]
        samples, dist = sample_route_points(points, interval_miles=10)
        self.assertGreater(len(samples), 2)
        self.assertGreater(dist, 0)
        self.assertEqual(samples[0][2], 0.0)


class OptimizeFuelStopsTests(TestCase):
    """Tests for the fuel stop optimization algorithm."""

    def setUp(self):
        self.station1 = FuelStation.objects.create(
            opis_id=1, name="Cheap Station", address="123 Main",
            city="Test", state="OH", rack_id=1,
            retail_price=Decimal("2.500"),
            latitude=40.0, longitude=-80.0,
        )
        self.station2 = FuelStation.objects.create(
            opis_id=2, name="Expensive Station", address="456 Oak",
            city="Test", state="IN", rack_id=1,
            retail_price=Decimal("3.500"),
            latitude=39.0, longitude=-85.0,
        )

    @override_settings(VEHICLE_MAX_RANGE_MILES=500, VEHICLE_MPG=10)
    def test_short_route_no_stops(self):
        samples = [(40.0, -74.0, 0), (40.5, -74.5, 200)]
        stops, summary = optimize_fuel_stops(samples, 200, [])
        self.assertEqual(stops, [])
        self.assertEqual(summary["fuel_stops"], 0)

    @override_settings(VEHICLE_MAX_RANGE_MILES=500, VEHICLE_MPG=10)
    def test_selects_cheapest_station(self):
        nearby = [
            (self.station1, 5.0, 300.0),
            (self.station2, 5.0, 350.0),
        ]
        samples = [(40.0, -74.0, i * 50) for i in range(20)]
        stops, summary = optimize_fuel_stops(samples, 900, nearby)
        self.assertGreater(len(stops), 0)
        self.assertEqual(stops[0]["station"].name, "Cheap Station")

    @override_settings(VEHICLE_MAX_RANGE_MILES=500, VEHICLE_MPG=10)
    def test_cost_calculation(self):
        nearby = [(self.station1, 5.0, 300.0)]
        samples = [(40.0, -74.0, i * 50) for i in range(14)]
        stops, summary = optimize_fuel_stops(samples, 600, nearby)
        self.assertGreater(summary["total_fuel_cost"], 0)
        self.assertEqual(summary["total_gallons"], 60.0)


# ---------------------------------------------------------------------------
# Unit Tests: Location parsing
# ---------------------------------------------------------------------------
class ParseLocationTests(TestCase):
    """Tests for location string parsing."""

    def test_parse_coordinates(self):
        lat, lon = parse_location("40.7128,-74.0060")
        self.assertAlmostEqual(lat, 40.7128)
        self.assertAlmostEqual(lon, -74.006)

    def test_parse_coordinates_with_spaces(self):
        lat, lon = parse_location(" 40.7128 , -74.0060 ")
        self.assertAlmostEqual(lat, 40.7128)

    def test_empty_string_raises(self):
        with self.assertRaises(ValueError):
            parse_location("")

    def test_invalid_latitude_raises(self):
        with self.assertRaises(ValueError):
            parse_location("95.0,-74.0")

    def test_invalid_longitude_raises(self):
        with self.assertRaises(ValueError):
            parse_location("40.0,-200.0")

    @patch("api.utils.osrm_geocode_address", return_value=(40.7128, -74.006))
    def test_geocode_city_name(self, mock_geocode):
        lat, lon = parse_location("New York, NY")
        mock_geocode.assert_called_once_with("New York, NY")
        self.assertAlmostEqual(lat, 40.7128)

    @patch("api.utils.osrm_geocode_address", return_value=None)
    def test_geocode_failure_raises(self, mock_geocode):
        with self.assertRaises(ValueError):
            parse_location("Nonexistent Place XYZ")


# ---------------------------------------------------------------------------
# Model Tests
# ---------------------------------------------------------------------------
class FuelStationModelTests(TestCase):
    """Tests for the FuelStation model."""

    def test_str_representation(self):
        station = FuelStation(
            opis_id=1, name="Test Station", city="Columbus", state="OH",
            retail_price=Decimal("3.199"), rack_id=1, address="123 Main St",
        )
        self.assertIn("Test Station", str(station))
        self.assertIn("$3.199", str(station))

    def test_has_coordinates_true(self):
        station = FuelStation(
            opis_id=1, name="S", city="C", state="OH",
            retail_price=Decimal("3.0"), rack_id=1, address="A",
            latitude=40.0, longitude=-80.0,
        )
        self.assertTrue(station.has_coordinates)

    def test_has_coordinates_false(self):
        station = FuelStation(
            opis_id=2, name="S", city="C", state="OH",
            retail_price=Decimal("3.0"), rack_id=1, address="A",
        )
        self.assertFalse(station.has_coordinates)

    def test_unique_opis_id(self):
        FuelStation.objects.create(
            opis_id=999, name="S1", city="C", state="OH",
            retail_price=Decimal("3.0"), rack_id=1, address="A",
        )
        with self.assertRaises(Exception):
            FuelStation.objects.create(
                opis_id=999, name="S2", city="C", state="OH",
                retail_price=Decimal("3.0"), rack_id=1, address="A",
            )


# ---------------------------------------------------------------------------
# API Integration Tests
# ---------------------------------------------------------------------------
class RouteAPITests(TestCase):
    """Integration tests for the /api/route/ endpoint."""

    def setUp(self):
        self.client = APIClient()

    def test_get_missing_params_returns_400(self):
        resp = self.client.get("/api/route/")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("error", resp.json())

    def test_get_missing_end_returns_400(self):
        resp = self.client.get("/api/route/?start=40.7,-74.0")
        self.assertEqual(resp.status_code, 400)

    def test_invalid_coordinates_returns_400(self):
        resp = self.client.get("/api/route/?start=999,999&end=34.0,-118.2")
        self.assertEqual(resp.status_code, 400)

    @patch("api.views.compute_route")
    def test_successful_get_request(self, mock_compute):
        mock_compute.return_value = {
            "route": {
                "start": {"latitude": 40.7, "longitude": -74.0},
                "end": {"latitude": 34.0, "longitude": -118.2},
                "distance_miles": 2800.0,
                "duration_hours": 40.0,
                "geometry": [[40.7, -74.0]],
                "polyline": "encoded",
            },
            "fuel_stops": [],
            "cost_summary": {
                "total_distance_miles": 2800.0,
                "total_gallons": 280.0,
                "total_fuel_cost": 840.0,
                "fuel_stops": 0,
            },
            "vehicle_assumptions": {
                "max_range_miles": 500,
                "miles_per_gallon": 10,
            },
        }
        resp = self.client.get("/api/route/?start=40.7,-74.0&end=34.0,-118.2")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn("route", data)
        self.assertIn("fuel_stops", data)
        self.assertIn("cost_summary", data)
        self.assertIn("map_url", data)
        self.assertNotIn("geometry", data["route"])

    @patch("api.views.compute_route", side_effect=Exception("OSRM down"))
    def test_compute_failure_returns_500(self, mock_compute):
        resp = self.client.get("/api/route/?start=40.7,-74.0&end=34.0,-118.2")
        self.assertEqual(resp.status_code, 500)
        self.assertIn("error", resp.json())
