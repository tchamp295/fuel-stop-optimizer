# Fuel Router

Django REST API for the "cheapest fuel stops on a route" assessment. Give
it a start and finish location in the US, it plans a driving route and
returns where to stop for gas and how much to buy, assuming a 500-mile
range and 10 mpg.

## Setup

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

Add a free [OpenRouteService](https://openrouteservice.org/) key to a
`.env` file:

```
ORS_API_KEY=your-key-here
```

`db.sqlite3` already has the fuel price CSV loaded (6,219 of 6,738
stations geocoded — see limitations below). To reload from scratch:

```bash
python manage.py migrate
python manage.py load_stations
```

Run it:

```bash
python manage.py runserver
```

`http://127.0.0.1:8000/` has a Leaflet map demo, or call the API directly:

```bash
curl -X POST http://127.0.0.1:8000/api/route/ \
  -H "Content-Type: application/json" \
  -d '{"start": "New York, NY", "finish": "Los Angeles, CA"}'
```

Tests: `python manage.py test`

## API

`POST /api/route/`

```json
{"start": "New York, NY", "finish": "Los Angeles, CA"}
```

Response:

```json
{
  "distance_miles": 2793.8,
  "total_gallons": 279.38,
  "total_cost": 696.02,
  "route": [[lat, lng], ...],
  "fuel_stops": [
    {"name": "...", "city": "...", "state": "...", "price": 3.06,
     "lat": 0.0, "lng": 0.0, "mile": 394.3, "gallons": 39.43, "cost": 120.62}
  ]
}
```

Errors: `{"error": "..."}` with `400` (bad location / bad request), `422`
(a 500+ mile leg with no station reachable), or `502` (ORS/Nominatim
failed).

## How it works

Geocode `start`/`finish` via Nominatim (US only), then **one** call to
OpenRouteService for the route polyline + distance. Everything after that
is local:

- Walk the polyline with haversine distance to give every point a
  cumulative mile marker.
- Filter stations to a bounding box around the route, then check the
  survivors against a thinned sample of route points (~every 10 miles) to
  find ones within 8 miles of the path. Sampling every raw ORS point
  instead (routes can have 20k+ points) was taking 12+ seconds; this is
  under one.
- Pick stops greedily: cheapest station reachable in the next 500 miles,
  refuel, repeat. Every stop but the last tops off exactly what was used
  since the previous stop (not a flat 50 gal — an earlier version of this
  had that bug). The last stop only buys enough to finish.

Greedy, not a proven global optimum (only looks one 500-mile window
ahead), but always maxes out purchases at the cheapest price in reach.

Repeat requests for the same start/finish are cached for an hour.

## Assumptions / limitations

- Full tank at the start — first ~500 miles are free, `total_cost` only
  counts fuel bought at stops.
- 10 mpg flat.
- Prices are `Decimal`, not float, to avoid rounding drift over stops.
- Stations are geocoded at city level, not street address (source
  addresses are highway exits Nominatim can't resolve), so distance-to-route
  is only accurate to city scale.
- 519 of 6,738 stations failed geocoding (small towns / Canadian cities)
  and are excluded.
- Geocoding is free-text; a vague input (bare state name) can resolve
  somewhere unexpected — no extra validation on top of Nominatim.
