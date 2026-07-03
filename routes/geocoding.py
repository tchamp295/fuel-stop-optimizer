import requests

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
USER_AGENT = "fuel-router-assessment/1.0"


class GeocodingError(Exception):
    pass


def geocode_location(location):
    params = {
        "q": location,
        "countrycodes": "us",
        "format": "json",
        "limit": 1,
    }
    try:
        resp = requests.get(
            NOMINATIM_URL,
            params=params,
            headers={"User-Agent": USER_AGENT},
            timeout=10,
        )
        resp.raise_for_status()
        results = resp.json()
    except requests.RequestException as exc:
        raise GeocodingError(f"Could not reach geocoding service: {exc}") from exc

    if not results:
        return None
    return float(results[0]["lat"]), float(results[0]["lon"])
