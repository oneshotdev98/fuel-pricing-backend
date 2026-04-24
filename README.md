# Fuel-Optimized Route API

A Django REST API that computes driving routes between US locations and finds the most cost-effective fuel stops along the way.

## Features

- **Route computation** via OSRM (Open Source Routing Machine) — free, no API key needed
- **Optimal fuel stop selection** using a greedy algorithm that picks the cheapest stations within each refueling window
- **6,700+ fuel stations** loaded from the provided CSV with geocoded coordinates
- **Fast response** (~2-3 seconds) with only 1-2 external API calls per request
- Supports both **GET** and **POST** requests
- Accepts city names or lat/lon coordinates as input

## Setup

```bash
# Install dependencies
pip install -r requirements.txt

# Run migrations
python manage.py migrate

# Load fuel station data (uses pre-built geocode cache)
python manage.py load_fuel_data --skip-geocode

# Start server
python manage.py runserver 8000
```

### Optional: Full geocoding

To geocode all station locations precisely (takes ~1 hour via Nominatim):
```bash
python manage.py load_fuel_data
```

## API Usage

### GET Request
```
GET /api/route/?start=40.7128,-74.0060&end=34.0522,-118.2437
GET /api/route/?start=New+York,+NY&end=Los+Angeles,+CA
```

### POST Request
```json
POST /api/route/
Content-Type: application/json

{
    "start": "40.7128,-74.0060",
    "end": "34.0522,-118.2437"
}
```

### Response
```json
{
    "route": {
        "start": {"latitude": 40.7128, "longitude": -74.006},
        "end": {"latitude": 34.0522, "longitude": -118.2437},
        "distance_miles": 2837.7,
        "duration_hours": 51.24,
        "geometry": [[lat, lon], ...],
        "polyline": "encoded_polyline_string"
    },
    "fuel_stops": [
        {
            "name": "SHEETZ #639",
            "address": "I-76, EXIT 228",
            "city": "Youngstown",
            "state": "OH",
            "latitude": 41.0998,
            "longitude": -80.6495,
            "retail_price_per_gallon": 3.059,
            "mile_marker": 420,
            "distance_from_route_miles": 5.2
        }
    ],
    "cost_summary": {
        "total_distance_miles": 2837.7,
        "total_gallons": 279.84,
        "total_fuel_cost": 860.19,
        "fuel_stops": 7
    },
    "vehicle_assumptions": {
        "max_range_miles": 500,
        "miles_per_gallon": 10
    }
}
```

## Architecture

### External API Calls (1-2 per request)
1. **OSRM Route API** — gets driving route geometry between start/end
2. **OSRM Route API** (optional) — refines route through selected fuel stop waypoints

### Fuel Stop Optimization Algorithm
1. Decode the route polyline and sample points every 50 miles
2. Query the database for fuel stations within 25-mile corridor of each sample point
3. Greedy selection: for each refueling window (every 300-500 miles), pick the cheapest station
4. Calculate total fuel cost based on 10 MPG and segment distances

### Tech Stack
- **Django 5.x** + Django REST Framework
- **SQLite** (default, no extra setup)
- **OSRM** (free public demo server, no API key)
- **Nominatim** (free geocoding for address inputs)

## Vehicle Assumptions
- Maximum range: **500 miles** per tank
- Fuel efficiency: **10 miles per gallon**
- Fuel prices from the provided CSV (lowest price per station)
