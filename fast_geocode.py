"""Fast geocoder using US Cities Database CSV."""
import csv
import json

# Load US cities database
city_coords = {}
with open('us_cities_raw.csv', 'r') as f:
    for row in csv.DictReader(f):
        key = f"{row['CITY'].strip().lower()}|{row['STATE_CODE'].strip().upper()}"
        city_coords[key] = [float(row['LATITUDE']), float(row['LONGITUDE'])]

print(f"Loaded {len(city_coords)} US cities with coordinates")

# Load existing cache
cache = {}
try:
    with open('geocode_cache.json', 'r') as f:
        cache = json.load(f)
except:
    pass

# Load fuel station cities
pairs = set()
with open('fuel-prices-for-be-assessment.csv', 'r', encoding='utf-8-sig') as f:
    for row in csv.DictReader(f):
        pairs.add((row['City'].strip(), row['State'].strip()))

matched = 0
unmatched = []
for city, state in pairs:
    key = f"{city.lower()}|{state.upper()}"
    if key in cache:
        continue
    if key in city_coords:
        cache[key] = city_coords[key]
        matched += 1
    else:
        unmatched.append(f"{city}, {state}")

with open('geocode_cache.json', 'w') as f:
    json.dump(cache, f)

print(f"Matched {matched} new cities from US Cities DB")
print(f"Total cached: {len(cache)}")
print(f"Unmatched: {len(unmatched)}")
if unmatched[:15]:
    print("Sample unmatched:", unmatched[:15])
