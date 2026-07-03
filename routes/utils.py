import math
from decimal import ROUND_HALF_UP, Decimal

EARTH_RADIUS_MILES = 3958.8
CENTS = Decimal("0.01")


def _to_cost(gallons, price):
    return (Decimal(str(round(gallons, 2))) * price).quantize(CENTS, rounding=ROUND_HALF_UP)


def haversine_miles(lat1, lng1, lat2, lng2):
    lat1, lng1, lat2, lng2 = map(math.radians, (lat1, lng1, lat2, lng2))
    dlat = lat2 - lat1
    dlng = lng2 - lng1
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlng / 2) ** 2
    return 2 * EARTH_RADIUS_MILES * math.asin(math.sqrt(a))


def build_cumulative_route(coordinates):
    route = []
    cumulative = 0.0
    prev_lat, prev_lng = None, None
    for lng, lat in coordinates:
        if prev_lat is not None:
            cumulative += haversine_miles(prev_lat, prev_lng, lat, lng)
        route.append({"lat": lat, "lng": lng, "mile": cumulative})
        prev_lat, prev_lng = lat, lng
    return route


def find_stations_near_route(route_points, stations, max_offset_miles=8, sample_every=5):
    sample_points = route_points[::sample_every]
    if sample_points[-1] is not route_points[-1]:
        sample_points.append(route_points[-1])

    found = []
    for station in stations:
        best_offset = None
        best_mile = None
        for point in sample_points:
            offset = haversine_miles(station.lat, station.lng, point["lat"], point["lng"])
            if best_offset is None or offset < best_offset:
                best_offset = offset
                best_mile = point["mile"]
        if best_offset is not None and best_offset <= max_offset_miles:
            found.append({"station": station, "mile": best_mile, "offset_miles": round(best_offset, 2)})

    found.sort(key=lambda entry: entry["mile"])
    return found


def select_fuel_stops(candidates, total_distance, max_range=500, mpg=10):
    total_gallons = round(total_distance / mpg, 2)

    if total_distance <= max_range:
        return [], total_gallons, Decimal("0.00")

    stops = []
    current_mile = 0.0
    total_cost = Decimal("0.00")

    while total_distance - current_mile > max_range:
        window_start = current_mile
        window_end = current_mile + max_range
        reachable = [c for c in candidates if window_start < c["mile"] <= window_end]
        if not reachable:
            raise ValueError(
                f"No fuel station reachable between mile {window_start:.0f} and mile {window_end:.0f}"
            )
        best = min(reachable, key=lambda c: c["station"].price)
        station, mile = best["station"], best["mile"]

        remaining_after_stop = total_distance - mile
        if remaining_after_stop > max_range:
            gallons = (mile - current_mile) / mpg
        else:
            gallons = (total_distance - current_mile - max_range) / mpg
        cost = _to_cost(gallons, station.price)
        total_cost += cost

        stops.append({
            "name": station.name,
            "city": station.city,
            "state": station.state,
            "price": station.price,
            "lat": station.lat,
            "lng": station.lng,
            "mile": round(mile, 1),
            "gallons": round(gallons, 2),
            "cost": cost,
        })
        current_mile = mile

    return stops, total_gallons, total_cost
