"""
Management command to import fuel station data from CSV and geocode locations.
"""
import csv
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.conf import settings

from api.models import FuelStation
from api.geocoder import batch_geocode, _load_cache, _save_cache, STATE_CENTERS
import api.geocoder as geocoder_module


class Command(BaseCommand):
    help = 'Load fuel prices from CSV and geocode station locations'

    def add_arguments(self, parser):
        parser.add_argument(
            '--skip-geocode', action='store_true',
            help='Skip Nominatim geocoding, use state-center fallback only (fast)'
        )

    def handle(self, *args, **options):
        csv_path = settings.FUEL_CSV_PATH
        skip_geocode = options['skip_geocode']

        self.stdout.write(f"Reading CSV from {csv_path}...")

        rows = []
        with open(csv_path, 'r', encoding='utf-8-sig') as f:
            reader = csv.DictReader(f)
            for row in reader:
                rows.append(row)

        self.stdout.write(f"Found {len(rows)} rows in CSV")

        # Deduplicate: keep lowest price per OPIS ID
        best = {}
        for row in rows:
            opis_id = int(row['OPIS Truckstop ID'])
            price = Decimal(row['Retail Price'])
            if opis_id not in best or price < best[opis_id]['price']:
                best[opis_id] = {
                    'opis_id': opis_id,
                    'name': row['Truckstop Name'].strip(),
                    'address': row['Address'].strip(),
                    'city': row['City'].strip(),
                    'state': row['State'].strip(),
                    'rack_id': int(row['Rack ID']),
                    'price': Decimal(row['Retail Price']),
                }

        stations = list(best.values())
        self.stdout.write(f"Deduplicated to {len(stations)} unique stations")

        # Collect unique city+state pairs for geocoding
        city_state_pairs = list(set((s['city'], s['state']) for s in stations))
        self.stdout.write(f"Need to geocode {len(city_state_pairs)} unique city+state combos")

        if skip_geocode:
            self.stdout.write("Using state-center fallback only (--skip-geocode)...")
            _load_cache()
            coords_map = {}
            for city, state in city_state_pairs:
                key = f"{city.strip().lower()}|{state.strip().upper()}"
                if key in geocoder_module._geocode_cache:
                    coords_map[(city, state)] = tuple(geocoder_module._geocode_cache[key])
                else:
                    coords_map[(city, state)] = STATE_CENTERS.get(state.upper(), (39.8, -98.6))
        else:
            def progress(i, total):
                if i % 50 == 0 or i == total:
                    self.stdout.write(f"  Geocoded {i}/{total}...")

            coords_map = batch_geocode(city_state_pairs, progress_callback=progress)

        # Clear existing data and bulk create
        FuelStation.objects.all().delete()
        objs = []
        for s in stations:
            lat, lon = coords_map.get((s['city'], s['state']), (None, None))
            objs.append(FuelStation(
                opis_id=s['opis_id'],
                name=s['name'],
                address=s['address'],
                city=s['city'],
                state=s['state'],
                rack_id=s['rack_id'],
                retail_price=s['price'],
                latitude=lat,
                longitude=lon,
            ))

        FuelStation.objects.bulk_create(objs, batch_size=500)
        geocoded = sum(1 for o in objs if o.latitude is not None)
        self.stdout.write(self.style.SUCCESS(
            f"Loaded {len(objs)} stations ({geocoded} with coordinates)"
        ))
