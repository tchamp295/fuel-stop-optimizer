from decimal import Decimal
from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from rest_framework import status
from rest_framework.test import APIClient

from routes.geocoding import GeocodingError
from routes.models import FuelStation
from routes.ors_client import ORSError
from routes.utils import build_cumulative_route, find_stations_near_route, select_fuel_stops


class FakeStation:
    def __init__(self, name, city, state, price, lat=0.0, lng=0.0):
        self.name = name
        self.city = city
        self.state = state
        self.price = Decimal(str(price))
        self.lat = lat
        self.lng = lng


def candidate(name, price, mile):
    return {"station": FakeStation(name, "City", "ST", price), "mile": mile, "offset_miles": 0.0}


class SelectFuelStopsTests(SimpleTestCase):
    def test_short_route_needs_no_stops(self):
        stops, total_gallons, total_cost = select_fuel_stops([], total_distance=300, max_range=500, mpg=10)

        self.assertEqual(stops, [])
        self.assertEqual(total_gallons, 30.0)
        self.assertEqual(total_cost, Decimal("0.00"))

    def test_long_route_selects_cheapest_reachable_stop_per_window(self):
        candidates = [
            candidate("Pricey", 4.0, 100),
            candidate("Mid", 3.0, 450),
            candidate("Cheap", 2.5, 480),
            candidate("Cheapest", 2.0, 900),
        ]

        stops, total_gallons, total_cost = select_fuel_stops(
            candidates, total_distance=1200, max_range=500, mpg=10
        )

        self.assertEqual([s["name"] for s in stops], ["Cheap", "Cheapest"])
        self.assertEqual(stops[0]["mile"], 480.0)
        self.assertEqual(stops[0]["gallons"], 48.0)
        self.assertEqual(stops[0]["cost"], Decimal("120.00"))
        self.assertEqual(stops[1]["mile"], 900.0)
        self.assertEqual(stops[1]["gallons"], 22.0)
        self.assertEqual(stops[1]["cost"], Decimal("44.00"))
        self.assertEqual(total_gallons, 120.0)
        self.assertEqual(total_cost, Decimal("164.00"))

    def test_final_stop_only_buys_shortfall_not_full_remaining_distance(self):
        candidates = [candidate("Early", 3.0, 50), candidate("Late", 2.0, 450)]

        stops, total_gallons, total_cost = select_fuel_stops(
            candidates, total_distance=600, max_range=500, mpg=10
        )

        self.assertEqual(len(stops), 1)
        self.assertEqual(stops[0]["name"], "Late")
        self.assertEqual(stops[0]["gallons"], 10.0)
        self.assertEqual(stops[0]["cost"], Decimal("20.00"))
        self.assertEqual(total_cost, Decimal("20.00"))

    def test_no_reachable_station_raises_value_error(self):
        candidates = [candidate("TooFar", 3.0, 550)]

        with self.assertRaises(ValueError):
            select_fuel_stops(candidates, total_distance=1200, max_range=500, mpg=10)


class BuildCumulativeRouteTests(SimpleTestCase):
    def test_first_point_is_mile_zero(self):
        route_points = build_cumulative_route([[-95.0, 39.0], [-95.0, 39.5], [-95.0, 40.0]])

        self.assertEqual(route_points[0]["mile"], 0.0)
        self.assertEqual(route_points[0]["lat"], 39.0)
        self.assertEqual(route_points[0]["lng"], -95.0)

    def test_mileage_accumulates_and_increases_monotonically(self):
        route_points = build_cumulative_route([[-95.0, 39.0], [-95.0, 39.5], [-95.0, 40.0]])

        miles = [p["mile"] for p in route_points]
        self.assertEqual(miles, sorted(miles))
        self.assertGreater(miles[-1], 0)
        self.assertAlmostEqual(miles[1] * 2, miles[2], delta=0.5)


class FindStationsNearRouteTests(SimpleTestCase):
    def test_keeps_stations_within_offset_and_drops_far_ones(self):
        route_points = build_cumulative_route([[-95.0, 39.0], [-95.0, 39.5], [-95.0, 40.0]])
        near = FakeStation("Near", "City", "ST", 3.0, lat=39.5, lng=-95.0)
        far = FakeStation("Far", "City", "ST", 3.0, lat=39.5, lng=-90.0)

        found = find_stations_near_route(route_points, [near, far], max_offset_miles=8, sample_every=1)

        self.assertEqual([entry["station"].name for entry in found], ["Near"])

    def test_results_sorted_by_mile(self):
        route_points = build_cumulative_route([[-95.0, 39.0], [-95.0, 39.5], [-95.0, 40.0]])
        late = FakeStation("Late", "City", "ST", 3.0, lat=40.0, lng=-95.0)
        early = FakeStation("Early", "City", "ST", 3.0, lat=39.0, lng=-95.0)

        found = find_stations_near_route(route_points, [late, early], max_offset_miles=8, sample_every=1)

        self.assertEqual([entry["station"].name for entry in found], ["Early", "Late"])


class RouteViewTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.url = "/api/route/"
        self.coordinates = [[-95.0, 39.0 + i * 0.6] for i in range(16)]
        self.route_points = build_cumulative_route(self.coordinates)
        self.distance_miles = self.route_points[-1]["mile"]

    def _mock_geocode(self, *_args, **_kwargs):
        return (39.0, -95.0)

    def test_short_route_returns_no_stops(self):
        short_coordinates = self.coordinates[:5]
        short_route_points = build_cumulative_route(short_coordinates)
        short_distance = short_route_points[-1]["mile"]
        self.assertLess(short_distance, 500)

        with patch("routes.views.geocode_location", side_effect=self._mock_geocode), \
             patch("routes.views.get_route", return_value=(short_coordinates, short_distance)):
            response = self.client.post(self.url, {"start": "A, ST", "finish": "B, ST"}, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["fuel_stops"], [])
        self.assertEqual(response.data["total_cost"], 0.0)

    def test_repeated_request_is_served_from_cache(self):
        short_coordinates = self.coordinates[:5]
        short_route_points = build_cumulative_route(short_coordinates)
        short_distance = short_route_points[-1]["mile"]

        with patch("routes.views.geocode_location", side_effect=self._mock_geocode) as mock_geocode, \
             patch("routes.views.get_route", return_value=(short_coordinates, short_distance)) as mock_get_route:
            first = self.client.post(self.url, {"start": "A, ST", "finish": "B, ST"}, format="json")
            second = self.client.post(self.url, {"start": "A, ST", "finish": "B, ST"}, format="json")

        self.assertEqual(first.data, second.data)
        self.assertEqual(mock_geocode.call_count, 2)
        self.assertEqual(mock_get_route.call_count, 1)

    def test_long_route_returns_cheapest_reachable_stop(self):
        FuelStation.objects.create(
            opis_id=1, name="Cheap Stop", address="addr", city="City", state="ST",
            price=Decimal("2.50"), lat=self.route_points[5]["lat"], lng=self.route_points[5]["lng"],
        )
        FuelStation.objects.create(
            opis_id=2, name="Pricey Stop", address="addr", city="City", state="ST",
            price=Decimal("4.00"), lat=self.route_points[6]["lat"], lng=self.route_points[6]["lng"],
        )

        with patch("routes.views.geocode_location", side_effect=self._mock_geocode), \
             patch("routes.views.get_route", return_value=(self.coordinates, self.distance_miles)):
            response = self.client.post(self.url, {"start": "A, ST", "finish": "B, ST"}, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data["fuel_stops"]), 1)
        self.assertEqual(response.data["fuel_stops"][0]["name"], "Cheap Stop")

    def test_no_reachable_station_returns_422(self):
        with patch("routes.views.geocode_location", side_effect=self._mock_geocode), \
             patch("routes.views.get_route", return_value=(self.coordinates, self.distance_miles)):
            response = self.client.post(self.url, {"start": "A, ST", "finish": "B, ST"}, format="json")

        self.assertEqual(response.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY)
        self.assertIn("error", response.data)

    def test_unresolvable_start_location_returns_400(self):
        with patch("routes.views.geocode_location", return_value=None):
            response = self.client.post(self.url, {"start": "Nowhere", "finish": "B, ST"}, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    def test_missing_field_returns_400(self):
        response = self.client.post(self.url, {"start": "A, ST"}, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_geocoding_service_failure_returns_502(self):
        with patch("routes.views.geocode_location", side_effect=GeocodingError("timed out")):
            response = self.client.post(self.url, {"start": "A, ST", "finish": "B, ST"}, format="json")

        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)

    def test_routing_service_failure_returns_502(self):
        with patch("routes.views.geocode_location", side_effect=self._mock_geocode), \
             patch("routes.views.get_route", side_effect=ORSError("no route")):
            response = self.client.post(self.url, {"start": "A, ST", "finish": "B, ST"}, format="json")

        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)
