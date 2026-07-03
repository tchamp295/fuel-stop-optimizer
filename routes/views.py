import hashlib

from django.core.cache import cache
from django.views.generic import TemplateView
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from .geocoding import GeocodingError, geocode_location
from .models import FuelStation
from .ors_client import ORSError, get_route
from .serializers import RouteRequestSerializer
from .utils import build_cumulative_route, find_stations_near_route, select_fuel_stops

STATION_SEARCH_MARGIN_DEGREES = 0.2
TARGET_SAMPLE_SPACING_MILES = 10
ROUTE_CACHE_TIMEOUT_SECONDS = 3600


def _route_cache_key(start_input, finish_input):
    normalized = f"{start_input.strip().lower()}|{finish_input.strip().lower()}"
    digest = hashlib.sha256(normalized.encode()).hexdigest()
    return f"route:{digest}"


class MapView(TemplateView):
    template_name = "routes/map.html"


class RouteView(APIView):
    def post(self, request):
        serializer = RouteRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        start_input = serializer.validated_data["start"]
        finish_input = serializer.validated_data["finish"]

        cache_key = _route_cache_key(start_input, finish_input)
        cached_result = cache.get(cache_key)
        if cached_result is not None:
            return Response(cached_result)

        try:
            start_coords = geocode_location(start_input)
            finish_coords = geocode_location(finish_input)
        except GeocodingError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_502_BAD_GATEWAY)

        if start_coords is None:
            return Response(
                {"error": f"Could not find a US location for start: '{start_input}'"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if finish_coords is None:
            return Response(
                {"error": f"Could not find a US location for finish: '{finish_input}'"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            coordinates, distance_miles = get_route(start_coords, finish_coords)
        except ORSError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_502_BAD_GATEWAY)

        route_points = build_cumulative_route(coordinates)

        lats = [point["lat"] for point in route_points]
        lngs = [point["lng"] for point in route_points]
        stations = FuelStation.objects.filter(
            lat__isnull=False,
            lng__isnull=False,
            lat__gte=min(lats) - STATION_SEARCH_MARGIN_DEGREES,
            lat__lte=max(lats) + STATION_SEARCH_MARGIN_DEGREES,
            lng__gte=min(lngs) - STATION_SEARCH_MARGIN_DEGREES,
            lng__lte=max(lngs) + STATION_SEARCH_MARGIN_DEGREES,
        )

        sample_every = max(1, round(len(route_points) / max(1, distance_miles / TARGET_SAMPLE_SPACING_MILES)))
        candidates = find_stations_near_route(route_points, stations, sample_every=sample_every)

        try:
            stops, total_gallons, total_cost = select_fuel_stops(candidates, distance_miles)
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)

        result = {
            "distance_miles": round(distance_miles, 1),
            "total_gallons": total_gallons,
            "total_cost": total_cost,
            "route": [[point["lat"], point["lng"]] for point in route_points],
            "fuel_stops": stops,
        }
        cache.set(cache_key, result, ROUTE_CACHE_TIMEOUT_SECONDS)
        return Response(result)
