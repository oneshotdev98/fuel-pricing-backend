import os, django, time
os.environ['DJANGO_SETTINGS_MODULE'] = 'fuelroute.settings'
django.setup()
from api.models import FuelStation
from api.routing import (
    decode_polyline, sample_route_points,
    find_stations_near_route, optimize_fuel_stops, osrm_route, haversine
)

# Check station coordinates
print("=== Station samples ===")
for st in FuelStation.objects.all()[:5]:
    print(f"  {st.city}, {st.state} -> lat={st.latitude}, lon={st.longitude}")

# Get route
print("\n=== OSRM Route ===")
t = time.time()
data = osrm_route([(-74.006, 40.7128), (-118.2437, 34.0522)])
print(f"OSRM took {time.time()-t:.1f}s")

route = data['routes'][0]
pts = decode_polyline(route['geometry'])
samples, dist = sample_route_points(pts, 50)
total_miles = route['distance'] * 0.000621371
print(f"Route: {total_miles:.0f} mi (OSRM), {dist:.0f} mi (polyline), {len(samples)} samples")

# Check sample point
s = samples[10]
print(f"\nSample point 10: lat={s[0]:.4f}, lon={s[1]:.4f}, mile={s[2]:.0f}")

# Check stations near this point
count = FuelStation.objects.filter(
    latitude__isnull=False,
    latitude__gte=s[0]-0.4, latitude__lte=s[0]+0.4,
    longitude__gte=s[1]-0.4, longitude__lte=s[1]+0.4,
).count()
print(f"Stations in +-0.4deg box of sample 10: {count}")

# Find stations near full route
print("\n=== Finding stations ===")
t = time.time()
nearby = find_stations_near_route(samples, corridor_miles=25)
print(f"Found {len(nearby)} nearby stations in {time.time()-t:.1f}s")
for st, dist_r, mile in nearby[:5]:
    print(f"  {st.name} ({st.city}, {st.state}) lat={st.latitude:.4f} lon={st.longitude:.4f} mile={mile:.0f} dist={dist_r:.1f}mi ${st.retail_price:.3f}")

# Optimize
print("\n=== Optimization ===")
stops, summary = optimize_fuel_stops(samples, total_miles, nearby)
print(f"Fuel stops: {len(stops)}")
for s in stops:
    st = s['station']
    print(f"  {st.name} ({st.city}, {st.state}) @ mile {s['mile_marker']} - ${st.retail_price:.3f}/gal")
print(f"Summary: {summary}")
