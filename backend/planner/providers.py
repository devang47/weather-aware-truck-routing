"""Clients for the third-party services. All are free and keyless:

* Valhalla (FOSSGIS public server) - truck-costed routing with alternates
* OSRM (public demo server) - long-haul fallback, car profile with truck speed caps
* Open-Meteo - hourly forecast (wind mph, rain/snow in/hr), many points per call
* Photon (komoot) - geocoding / place suggestions
"""

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from django.core.cache import cache

from .geo import Route, haversine_mi

VALHALLA_URL = os.environ.get("VALHALLA_URL", "https://valhalla1.openstreetmap.de/route")
OPEN_METEO_URL = os.environ.get("OPEN_METEO_URL", "https://api.open-meteo.com/v1/forecast")
OPEN_METEO_KEY = os.environ.get("OPEN_METEO_API_KEY", "")  # optional, lifts the free-tier rate limit
OSRM_URL = os.environ.get("OSRM_URL", "https://router.project-osrm.org/route/v1/driving")
PHOTON_URL = os.environ.get("PHOTON_URL", "https://photon.komoot.io/api/")
USER_AGENT = "weather-aware-truck-routing/1.0"

TRUCK_MAX_MPS = 65 * 0.44704  # OSRM's car speeds, capped at a typical 65 mph truck limit
WEATHER_CHUNK = 100  # locations per Open-Meteo request
WEATHER_TTL = 30 * 60


class ProviderError(Exception):
    """An upstream API failed; the message is safe to show to the user."""


def _request(url: str, body: dict | None = None, timeout: int = 45):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"User-Agent": USER_AGENT, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        try:
            detail = json.load(e)
        except ValueError:
            detail = {}
        if e.code == 429:
            raise ProviderError("rate limit reached, please try again in a minute") from e
        reason = next((detail[k] for k in ("reason", "message", "error") if isinstance(detail.get(k), str)), None)
        raise ProviderError(reason or f"HTTP {e.code}") from e
    except (urllib.error.URLError, TimeoutError) as e:
        raise ProviderError(f"could not reach {urllib.parse.urlsplit(url).hostname}") from e


# --- Routing -------------------------------------------------------------------------------------


def decode_polyline6(encoded: str) -> list[tuple[float, float]]:
    """Decode a Google-style encoded polyline with 6-digit precision (Valhalla's shape format)."""
    coords, index, lat, lon = [], 0, 0, 0
    while index < len(encoded):
        for axis in (0, 1):
            shift = result = 0
            while True:
                byte = ord(encoded[index]) - 63
                index += 1
                result |= (byte & 0x1F) << shift
                shift += 5
                if byte < 0x20:
                    break
            delta = ~(result >> 1) if result & 1 else result >> 1
            if axis == 0:
                lat += delta
            else:
                lon += delta
        coords.append((lat / 1e6, lon / 1e6))
    return coords


def _parse_trip(trip: dict) -> Route:
    """Valhalla gives time per maneuver; spread it over the maneuver's shape points by distance."""
    coords: list[tuple[float, float]] = []
    secs: list[float] = []
    names: Counter = Counter()
    for leg in trip["legs"]:
        pts = decode_polyline6(leg["shape"])
        t = [0.0] * len(pts)
        for m in leg["maneuvers"]:
            b, e = m["begin_shape_index"], m["end_shape_index"]
            seg = [haversine_mi(pts[i], pts[i + 1]) for i in range(b, e)]
            total = sum(seg) or 1.0
            for k, d in enumerate(seg):
                t[b + k + 1] = t[b + k] + m["time"] * d / total
            for name in m.get("street_names", [])[:1]:
                names[name] += m.get("length", 0)
        offset = secs[-1] if secs else 0.0
        skip = 1 if coords else 0  # legs share their joining point
        coords += pts[skip:]
        secs += [offset + s for s in t[skip:]]
    top = [n for n, _ in names.most_common(2)]
    return Route(coords, secs, name=" / ".join(top))


def truck_routes(points: list[tuple[float, float]], weight_tonnes: float, alternates: int = 0) -> list[Route]:
    """Route through `points` (lat, lon) with Valhalla's truck costing."""
    body = {
        "locations": [
            {"lat": lat, "lon": lon, **({"type": "through"} if 0 < i < len(points) - 1 else {})}
            for i, (lat, lon) in enumerate(points)
        ],
        "costing": "truck",
        "costing_options": {"truck": {"weight": round(weight_tonnes, 1)}},
        "alternates": alternates,
        "units": "miles",
        "directions_type": "maneuvers",
    }
    try:
        data = _request(VALHALLA_URL, body)
    except ProviderError as e:
        raise ProviderError(f"Routing failed: {e}") from e
    trips = [data["trip"]] + [a["trip"] for a in data.get("alternates", [])]
    return [_parse_trip(t) for t in trips]


def osrm_routes(points: list[tuple[float, float]], alternatives: int = 0) -> list[Route]:
    """Route through `points` (lat, lon) with OSRM; per-segment times are slowed to truck speed."""
    coords = ";".join(f"{lon:.6f},{lat:.6f}" for lat, lon in points)
    params = {
        "alternatives": alternatives or "false",
        "overview": "full",
        "geometries": "polyline6",
        "annotations": "duration,distance",
        "steps": "true",  # needed for the road-name summary
        "continue_straight": "true",
    }
    try:
        data = _request(f"{OSRM_URL}/{coords}?{urllib.parse.urlencode(params)}")
    except ProviderError as e:
        raise ProviderError(f"Routing failed: {e}") from e
    routes = []
    for r in data["routes"]:
        secs = [0.0]
        for leg in r["legs"]:
            a = leg["annotation"]
            for dur, dist in zip(a["duration"], a["distance"]):
                secs.append(secs[-1] + max(dur, dist / TRUCK_MAX_MPS))
        names = [n.strip() for leg in r["legs"] for n in leg["summary"].split(",") if n.strip()]
        routes.append(Route(decode_polyline6(r["geometry"]), secs, name=" / ".join(list(dict.fromkeys(names))[:2])))
    return routes


# --- Weather -------------------------------------------------------------------------------------


def _fetch_weather(points: list[tuple[float, float]], start: datetime, hours: int) -> list[dict]:
    end = start + timedelta(hours=hours - 1)
    params = {
        "latitude": ",".join(f"{la:.3f}" for la, _ in points),
        "longitude": ",".join(f"{lo:.3f}" for _, lo in points),
        "hourly": "wind_speed_10m,wind_gusts_10m,rain,showers,snowfall",
        "wind_speed_unit": "mph",
        "precipitation_unit": "inch",  # rain and snowfall in inches; hourly values are the preceding hour's total
        "timezone": "GMT",
        "start_hour": start.strftime("%Y-%m-%dT%H:%M"),
        "end_hour": end.strftime("%Y-%m-%dT%H:%M"),
    }
    base = OPEN_METEO_URL
    if OPEN_METEO_KEY:
        base = base.replace("://api.", "://customer-api.")
        params["apikey"] = OPEN_METEO_KEY
    try:
        data = _request(f"{base}?{urllib.parse.urlencode(params)}")
    except ProviderError as e:
        raise ProviderError(f"Weather forecast failed: {e}") from e
    data = data if isinstance(data, list) else [data]

    def clean(xs):
        return [x or 0.0 for x in xs]  # null = no data, treat as calm/dry

    out = []
    for loc in data:
        h = loc["hourly"]
        out.append({
            "wind": clean(h["wind_speed_10m"]),
            "gust": clean(h["wind_gusts_10m"]),
            "rain": [a + b for a, b in zip(clean(h["rain"]), clean(h["showers"]))],
            "snow": clean(h["snowfall"]),
        })
    return out


def hourly_weather(points: list[tuple[float, float]], start: datetime, hours: int) -> list[dict]:
    """Hourly series (`hours` long, from `start` UTC) for each point. Cached per location+window,
    deduplicated, and fetched in parallel chunks."""
    keys = [f"wx:{la:.2f},{lo:.2f}:{start:%Y%m%d%H}:{hours}" for la, lo in points]
    found = cache.get_many(set(keys))
    missing = {k: p for k, p in zip(keys, points) if k not in found}
    if missing:
        items = list(missing.items())
        chunks = [items[i : i + WEATHER_CHUNK] for i in range(0, len(items), WEATHER_CHUNK)]
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = pool.map(lambda c: _fetch_weather([p for _, p in c], start, hours), chunks)
            for chunk, series in zip(chunks, results):
                fetched = {k: s for (k, _), s in zip(chunk, series)}
                cache.set_many(fetched, WEATHER_TTL)
                found.update(fetched)
    return [found[k] for k in keys]


# --- Geocoding -----------------------------------------------------------------------------------


def geocode(query: str, limit: int = 5) -> list[dict]:
    key = f"geo:{limit}:{urllib.parse.quote(query.lower())}"
    if (hit := cache.get(key)) is not None:
        return hit
    url = f"{PHOTON_URL}?{urllib.parse.urlencode({'q': query, 'limit': limit, 'lang': 'en'})}"
    try:
        data = _request(url, timeout=10)
    except ProviderError as e:
        raise ProviderError(f"Geocoding failed: {e}") from e
    results = []
    for f in data.get("features", []):
        p = f["properties"]
        lon, lat = f["geometry"]["coordinates"]
        street = " ".join(x for x in (p.get("housenumber"), p.get("street")) if x)
        parts = [p.get("name") or street, p.get("city"), p.get("state"), p.get("countrycode")]
        label = ", ".join(dict.fromkeys(x for x in parts if x))
        results.append({"label": label, "lat": lat, "lon": lon})
    cache.set(key, results, 24 * 3600)
    return results
