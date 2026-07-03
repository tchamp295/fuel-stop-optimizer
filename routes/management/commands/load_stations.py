import csv
import time
from decimal import Decimal

import requests
from django.core.management.base import BaseCommand
from routes.models import FuelStation


class Command(BaseCommand):
    help = "Load fuel station CSV and geocode by unique city+state (fast, reliable, resumable)"

    def add_arguments(self, parser):
        parser.add_argument(
            "--csv",
            default="routes/data/fuel-prices-for-be-assessment.csv",
            help="Path to the fuel prices CSV",
        )
        parser.add_argument(
            "--skip-geocode",
            action="store_true",
            help="Load rows without geocoding (fast, for testing the pipeline)",
        )

    def handle(self, *args, **options):
        csv_path = options["csv"]
        skip_geocode = options["skip_geocode"]

        # Step 1: read + dedupe on OPIS ID, keeping the lowest price per station
        stations_by_id = {}
        with open(csv_path, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                opis_id = int(row["OPIS Truckstop ID"])
                price = Decimal(row["Retail Price"])
                if opis_id not in stations_by_id or price < stations_by_id[opis_id]["price"]:
                    stations_by_id[opis_id] = {
                        "opis_id": opis_id,
                        "name": row["Truckstop Name"].strip(),
                        "address": row["Address"].strip(),
                        "city": row["City"].strip(),
                        "state": row["State"].strip(),
                        "price": price,
                    }

        self.stdout.write(f"Loaded {len(stations_by_id)} unique stations from CSV")

        # Step 2: build a cache of city+state -> (lat, lng) so we only geocode
        # each unique city once, no matter how many stations share it
        city_state_cache = {}

        if not skip_geocode:
            unique_cities = sorted(set(
                (d["city"], d["state"]) for d in stations_by_id.values()
            ))
            self.stdout.write(f"{len(unique_cities)} unique city/state pairs to geocode")

            for i, (city, state) in enumerate(unique_cities, start=1):
                lat, lng = self.geocode_city(city, state)
                city_state_cache[(city, state)] = (lat, lng)
                if i % 50 == 0:
                    self.stdout.write(f"Geocoded {i}/{len(unique_cities)} cities...")
                time.sleep(1.0)  # Nominatim requires max 1 req/sec

        # Step 3: save every station, using the cached city coordinates
        created, failed = 0, 0
        total = len(stations_by_id)
        for i, data in enumerate(stations_by_id.values(), start=1):
            existing = FuelStation.objects.filter(opis_id=data["opis_id"]).first()
            if existing and existing.lat is not None:
                continue  # already geocoded, resumable

            lat, lng = None, None
            if not skip_geocode:
                lat, lng = city_state_cache.get((data["city"], data["state"]), (None, None))
                if lat is None:
                    failed += 1

            FuelStation.objects.update_or_create(
                opis_id=data["opis_id"],
                defaults={
                    "name": data["name"],
                    "address": data["address"],
                    "city": data["city"],
                    "state": data["state"],
                    "price": data["price"],
                    "lat": lat,
                    "lng": lng,
                },
            )
            created += 1

            if i % 500 == 0:
                self.stdout.write(f"Saved {i}/{total} stations...")

        self.stdout.write(self.style.SUCCESS(
            f"Done. {created} stations saved, {failed} had no matching city coordinates."
        ))

    def geocode_city(self, city, state):
        """Geocode a US city+state using Nominatim (OpenStreetMap), free and no API key."""
        url = "https://nominatim.openstreetmap.org/search"
        params = {
            "city": city,
            "state": state,
            "country": "USA",
            "format": "json",
            "limit": 1,
        }
        headers = {"User-Agent": "fuel-router-assessment/1.0"}
        try:
            resp = requests.get(url, params=params, headers=headers, timeout=10)
            resp.raise_for_status()
            results = resp.json()
            if results:
                return float(results[0]["lat"]), float(results[0]["lon"])
        except (requests.RequestException, KeyError, ValueError, IndexError):
            pass
        return None, None