import json, sys

try:
    d = json.load(open('/tmp/api_result.json'))
except:
    print("No result file yet")
    sys.exit(1)

if 'error' in d:
    print('ERROR:', d['error'])
else:
    r = d['route']
    print(f"Distance: {r['distance_miles']} mi, Duration: {r['duration_hours']} hrs")
    print(f"Fuel stops: {len(d['fuel_stops'])}")
    for s in d['fuel_stops']:
        print(f"  {s['name']} ({s['city']}, {s['state']}) @ mile {s['mile_marker']} - ${s['retail_price_per_gallon']}/gal")
    cs = d['cost_summary']
    print(f"Total: {cs['total_gallons']} gallons, ${cs['total_fuel_cost']}")
    print(f"Vehicle: {d['vehicle_assumptions']}")
