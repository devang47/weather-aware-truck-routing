"""Trip planning: routes -> checkpoints -> weather at each checkpoint's ETA -> risk -> recommendation,
plus a weather grid over the trip corridor for the 0-48 h heatmap."""

import math
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from . import providers
from .geo import Route, haversine_mi
from .risk import Risk, assess

TARE_LB = 35_000  # tractor + empty trailer; Valhalla wants gross weight for bridge/road limits
LB_TO_TONNES = 0.000453592
FORECAST_DAYS = 16  # Open-Meteo horizon
HEAT_HOURS = 48
MAX_HEAT_POINTS = 160
# Open-Meteo bills every location as one call (free tier: 600/min). Checkpoint weather is looked up on
# a lattice that starts at 0.02 deg (~1.4 mi, finer than the forecast models) and only coarsens when
# a very long trip would need more than this many distinct locations.
MAX_WEATHER_CELLS = 400
MAX_ROUTES = 3
VALHALLA_MAX_MI = 600  # public server rejects > 1,500 km of straight-line legs; leaves room for detours
MAX_DETOUR = 1.5  # synthesized alternatives may take at most 1.5x the fastest drive time
MAX_OVERLAP = 0.8  # ...and must share less than 80% of their miles with any other option

# Simplified FMCSA hours of service.
DRIVE_LIMIT_S = 11 * 3600
BREAK_AFTER_S = 8 * 3600
BREAK_S = 30 * 60
OFF_DUTY_S = 10 * 3600


class PlanError(Exception):
    """Bad input or an impossible trip; the message is safe to show to the user."""


def hos_clock(drive_s: float) -> float:
    """Wall-clock seconds to complete `drive_s` of driving: 30 min break once a shift passes 8 h,
    10 h off duty after every 11 h of driving.
    ponytail: ignores the 14 h on-duty window and the 70 h/8-day cycle; add them if trips span a week."""
    if drive_s <= 0:
        return 0.0
    shifts = int((drive_s - 1e-6) // DRIVE_LIMIT_S)
    rest = drive_s - shifts * DRIVE_LIMIT_S
    return drive_s + shifts * (BREAK_S + OFF_DUTY_S) + (BREAK_S if rest > BREAK_AFTER_S else 0)


# --- Routes --------------------------------------------------------------------------------------


def _via_point(route: Route, origin, destination, frac: float, offset: float) -> tuple[float, float]:
    """A point at `frac` of the way along `route`, pushed sideways (perpendicular to the straight
    origin->destination line) by `offset` x the straight-line distance."""
    lat, lon, _ = route.at(route.length_mi * frac)
    cos = math.cos(math.radians(lat))
    dx, dy = (destination[1] - origin[1]) * cos, destination[0] - origin[0]
    norm = math.hypot(dx, dy) or 1.0
    shift_deg = offset * haversine_mi(origin, destination) / 69.0
    return lat + (dx / norm) * shift_deg, lon + (-dy / norm) * shift_deg / cos


def find_routes(origin, destination, load_lb: float) -> tuple[list[Route], str]:
    """Up to three distinct routes, plus the engine used. The engine's own alternatives come first;
    when it returns fewer than three we force detours through points left/right of the main route.

    Valhalla (truck costing, weight-aware) is used whenever the public server's 1,500 km straight-line
    limit leaves room for detours; longer hauls, or a Valhalla outage, use OSRM at truck speeds."""
    tonnes = (TARE_LB + load_lb) * LB_TO_TONNES
    engine = "valhalla" if haversine_mi(origin, destination) <= VALHALLA_MAX_MI else "osrm"

    def route(points, alternates=0):
        if engine == "valhalla":
            return providers.truck_routes(points, tonnes, alternates)
        return providers.osrm_routes(points, alternates)

    try:
        routes = route([origin, destination], MAX_ROUTES - 1)[:MAX_ROUTES]
    except providers.ProviderError:
        if engine == "osrm":
            raise
        engine = "osrm"
        routes = route([origin, destination], MAX_ROUTES - 1)[:MAX_ROUTES]
    fastest = routes[0]
    for batch in ([(0.5, 0.2), (0.5, -0.2)], [(0.35, 0.35), (0.65, -0.35)]):
        if len(routes) >= MAX_ROUTES:
            break
        vias = [_via_point(fastest, origin, destination, f, o) for f, o in batch]

        def attempt(via):
            try:
                return route([origin, via, destination])[0]
            except providers.ProviderError:
                return None  # via point landed somewhere unroutable; just skip it

        with ThreadPoolExecutor(max_workers=len(vias)) as pool:
            candidates = [r for r in pool.map(attempt, vias) if r]
        for cand in sorted(candidates, key=lambda r: r.drive_s):
            if (
                len(routes) < MAX_ROUTES
                and cand.drive_s <= fastest.drive_s * MAX_DETOUR
                and all(cand.overlap(r) < MAX_OVERLAP and r.overlap(cand) < MAX_OVERLAP for r in routes)
            ):
                routes.append(cand)
    return routes, engine


# --- Checkpoints & scoring -----------------------------------------------------------------------


def checkpoint_miles(length: float, interval: float) -> list[float]:
    """0, interval, 2*interval, ... and always the destination."""
    return [i * interval for i in range(math.ceil(length / interval))] + [length]


def spans(marks: list[float]) -> list[float]:
    """Miles each checkpoint represents: half the gap to each neighbour (sums to the route length)."""
    padded = [marks[0], *marks, marks[-1]]
    return [(padded[i + 2] - padded[i]) / 2 for i in range(len(marks))]


def _hour_index(t: datetime, start: datetime, size: int, precip: bool) -> int:
    """Open-Meteo wind is instantaneous at the hour; precipitation is the total for the hour *ending*
    at the timestamp, so the bucket covering `t` is the next whole hour."""
    x = (t - start).total_seconds() / 3600
    return max(0, min(size - 1, math.ceil(x) if precip else round(x)))


def summarize(checkpoints: list[dict]) -> dict:
    miles = Counter()
    for cp in checkpoints:
        miles[cp["risk"]] += cp["span_mi"]
    total = sum(miles.values()) or 1.0
    return {
        "risk_miles": [round(miles[r], 1) for r in Risk],
        "avg_risk": round(sum(r * m for r, m in miles.items()) / total, 2),
        "max_risk": max(cp["risk"] for cp in checkpoints),
    }


def rank_key(route: dict):
    """The spec's preference order. No-Travel miles are ranked first since they are worse than Severe."""
    m = route["risk_miles"]
    return (m[Risk.NO_TRAVEL], m[Risk.SEVERE], m[Risk.HIGH], route["avg_risk"], round(route["duration_h"], 2))


CRITERIA = (
    ("No-Travel miles", lambda r: f"{r['risk_miles'][Risk.NO_TRAVEL]:g} mi"),
    ("Severe miles", lambda r: f"{r['risk_miles'][Risk.SEVERE]:g} mi"),
    ("High-risk miles", lambda r: f"{r['risk_miles'][Risk.HIGH]:g} mi"),
    ("average risk", lambda r: f"{r['avg_risk']:.2f}"),
    ("travel time", lambda r: f"{int(r['duration_h'])}h {round(r['duration_h'] % 1 * 60):02d}m"),
)


def explain(best: dict, runner_up: dict | None) -> str:
    if runner_up is None:
        return "Only one viable route was found."
    a, b = rank_key(best), rank_key(runner_up)
    for i, (label, fmt) in enumerate(CRITERIA):
        if a[i] != b[i]:
            verb = "Shortest" if i == 4 else "Lowest" if i == 3 else "Fewest"
            tied = f"Ties Route {runner_up['letter']} on {', '.join(c[0] for c in CRITERIA[1:i])}. " if i > 1 else ""
            return f"{tied}{verb} {label}: {fmt(best)} vs {fmt(runner_up)} on Route {runner_up['letter']}."
    return f"Equivalent to Route {runner_up['letter']} on every criterion."


# --- Heatmap grid --------------------------------------------------------------------------------


def corridor_grid(routes: list[Route]) -> tuple[list[tuple[float, float]], float]:
    """A regular lat/lon grid covering a band ~2 cells either side of every route.
    Returns (points, spacing in degrees latitude); spacing grows until the grid fits the budget."""
    mid_lat = sum(r.at(r.length_mi / 2)[0] for r in routes) / len(routes)
    spacing_mi = max(5.0, max(r.length_mi for r in routes) / 40)
    while True:
        dlat = spacing_mi / 69.0
        dlon = dlat / math.cos(math.radians(mid_lat))
        cells = set()
        for r in routes:
            for k in range(int(r.length_mi / (spacing_mi / 2)) + 2):
                lat, lon, _ = r.at(k * spacing_mi / 2)
                i0, j0 = round(lat / dlat), round(lon / dlon)
                cells.update((i0 + di, j0 + dj) for di in range(-2, 3) for dj in range(-2, 3) if di * di + dj * dj <= 5)
        if len(cells) <= MAX_HEAT_POINTS:
            return [(i * dlat, j * dlon) for i, j in sorted(cells)], dlat
        spacing_mi *= 1.2


# --- Plan ----------------------------------------------------------------------------------------


def _thin(route: Route, clock):
    """Map geometry: at most ~3,000 points (and none closer than 0.2 mi), each with wall-clock seconds."""
    min_gap_mi = max(0.2, route.length_mi / 3000)
    coords, times, last = [], [], -1e9
    for i, (la, lo) in enumerate(route.coords):
        if route.miles[i] - last >= min_gap_mi or i == len(route.coords) - 1:
            coords.append([round(lo, 5), round(la, 5)])
            times.append(round(clock(route.secs[i])))
            last = route.miles[i]
    return coords, times


def build_plan(origin: dict, destination: dict, departure: datetime, load_lb: float, interval_mi: int, hos: bool) -> dict:
    o, d = (origin["lat"], origin["lon"]), (destination["lat"], destination["lon"])
    if haversine_mi(o, d) < 1:
        raise PlanError("Origin and destination are the same place.")
    routes, engine = find_routes(o, d, load_lb)
    clock = hos_clock if hos else (lambda s: s)

    # Checkpoints with ETAs.
    plans = []
    for r in routes:
        marks = checkpoint_miles(r.length_mi, interval_mi)
        cps = []
        for mile, span in zip(marks, spans(marks)):
            lat, lon, drive = r.at(mile)
            cps.append({"mile": round(mile, 1), "lat": lat, "lon": lon, "span_mi": span,
                        "eta": departure + timedelta(seconds=clock(drive))})
        plans.append(cps)

    # One weather window covers every checkpoint ETA and the 48 h heatmap.
    start = departure.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
    trip_h = max(clock(r.drive_s) for r in routes) / 3600
    hours = math.ceil((max(HEAT_HOURS, trip_h) + 2) / 24) * 24
    horizon = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=FORECAST_DAYS)
    if start + timedelta(hours=hours) > horizon:
        raise PlanError("This trip runs past the 16-day forecast horizon. Choose an earlier departure.")

    grid, spacing = corridor_grid(routes)
    cp_points = [(cp["lat"], cp["lon"]) for cps in plans for cp in cps]
    step = 0.02
    while len({(round(la / step), round(lo / step)) for la, lo in cp_points}) > MAX_WEATHER_CELLS:
        step *= 1.5
    points = [(round(la / step) * step, round(lo / step) * step) for la, lo in cp_points] + grid
    weather = providers.hourly_weather(points, start, hours)
    cp_weather, grid_weather = iter(weather[: len(points) - len(grid)]), weather[len(points) - len(grid):]

    out = []
    for letter, r, cps in zip("ABC", routes, plans):
        for cp in cps:
            wx = next(cp_weather)
            wi, pi = (_hour_index(cp["eta"], start, hours, p) for p in (False, True))
            cp.update(wind=round(wx["wind"][wi], 1), gust=round(wx["gust"][wi], 1),
                      rain=round(wx["rain"][pi], 3), snow=round(wx["snow"][pi], 3))
            risk, factor = assess(cp["wind"], cp["rain"], cp["snow"], load_lb)
            cp.update(risk=int(risk), factor=factor, eta=cp["eta"].isoformat(),
                      lat=round(cp["lat"], 5), lon=round(cp["lon"], 5), span_mi=round(cp["span_mi"], 2))
        coords, times = _thin(r, clock)
        out.append({
            "letter": letter,
            "name": r.name,
            "distance_mi": round(r.length_mi, 1),
            "drive_h": round(r.drive_s / 3600, 2),
            "duration_h": round(clock(r.drive_s) / 3600, 2),
            "arrival": (departure + timedelta(seconds=clock(r.drive_s))).isoformat(),
            "coords": coords,
            "times": times,
            "checkpoints": cps,
            **summarize(cps),
        })

    ranked = sorted(out, key=rank_key)
    best = ranked[0]
    warnings = []
    if best["risk_miles"][Risk.NO_TRAVEL] > 0:
        warnings.append("Every route crosses No-Travel conditions at the planned time. Consider delaying departure.")
    if len(out) < MAX_ROUTES:
        warnings.append(f"Only {len(out)} distinct route(s) exist between these points.")

    heat_hours = HEAT_HOURS + 1
    return {
        "departure": departure.isoformat(),
        "load_lb": load_lb,
        "interval_mi": interval_mi,
        "hos": hos,
        "origin": origin,
        "destination": destination,
        "engine": engine,
        "weather_grid_deg": round(step, 3),
        "routes": out,
        "recommended": best["letter"],
        "reason": explain(best, ranked[1] if len(ranked) > 1 else None),
        "warnings": warnings,
        "heatmap": {
            "start": start.isoformat(),
            "hours": heat_hours,
            "spacing_deg": round(spacing, 4),
            "points": [[round(lo, 3), round(la, 3)] for la, lo in grid],
            "risk": [[int(assess(w["wind"][h], w["rain"][h], w["snow"][h], load_lb)[0]) for h in range(heat_hours)]
                     for w in grid_weather],
            "wind": [[round(v) for v in w["wind"][:heat_hours]] for w in grid_weather],
            "rain": [[round(v, 2) for v in w["rain"][:heat_hours]] for w in grid_weather],
            "snow": [[round(v, 2) for v in w["snow"][:heat_hours]] for w in grid_weather],
        },
    }
