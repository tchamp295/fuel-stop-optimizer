import requests
from django.conf import settings

ORS_DIRECTIONS_URL = "https://api.openrouteservice.org/v2/directions/driving-car/geojson"
METERS_PER_MILE = 1609.344


class ORSError(Exception):
    pass


def get_route(start, finish):
    if not settings.ORS_API_KEY:
        raise ORSError("ORS_API_KEY is not configured")

    headers = {
        "Authorization": settings.ORS_API_KEY,
        "Content-Type": "application/json",
    }
    body = {
        "coordinates": [
            [start[1], start[0]],
            [finish[1], finish[0]],
        ]
    }

    try:
        resp = requests.post(ORS_DIRECTIONS_URL, json=body, headers=headers, timeout=20)
    except requests.RequestException as exc:
        raise ORSError(f"Could not reach routing service: {exc}") from exc

    if resp.status_code != 200:
        try:
            message = resp.json()["error"]["message"]
        except (ValueError, KeyError):
            message = resp.text[:300]
        raise ORSError(f"Could not find a driving route: {message}")

    data = resp.json()
    try:
        feature = data["features"][0]
        coordinates = feature["geometry"]["coordinates"]
        distance_meters = feature["properties"]["summary"]["distance"]
    except (KeyError, IndexError) as exc:
        raise ORSError("Unexpected response from routing service") from exc

    distance_miles = distance_meters / METERS_PER_MILE
    return coordinates, distance_miles
