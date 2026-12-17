import hashlib
import json
from datetime import datetime, timedelta, timezone

from django.core.cache import cache
from django.http import JsonResponse
from django.views.decorators.http import require_GET, require_POST

from . import providers
from .plan import PlanError, build_plan

MAX_LOAD_LB = 80_000
INTERVALS = (10, 25, 50)
MAX_DAYS_AHEAD = 7


def _number(value, name: str, lo: float, hi: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not lo <= value <= hi:
        raise PlanError(f"{name} must be a number between {lo:,g} and {hi:,g}.")
    return float(value)


def _place(value, name: str) -> dict:
    """Accept {label, lat, lon} from an autocomplete pick, or free text to geocode."""
    if isinstance(value, dict) and value.get("lat") is not None and value.get("lon") is not None:
        lat = _number(value["lat"], f"{name} latitude", -90, 90)
        lon = _number(value["lon"], f"{name} longitude", -180, 180)
        return {"label": str(value.get("label") or f"{lat:.4f}, {lon:.4f}")[:200], "lat": lat, "lon": lon}
    text = (value.get("label") if isinstance(value, dict) else value) or ""
    text = str(text).strip()[:200]
    if not text:
        raise PlanError(f"{name} is required.")
    hits = providers.geocode(text, limit=1)
    if not hits:
        raise PlanError(f"Couldn't find \u201c{text}\u201d. Try a city and state.")
    return hits[0]


def _departure(value) -> datetime:
    try:
        dt = datetime.fromisoformat(str(value))
    except ValueError:
        raise PlanError("Departure must be an ISO 8601 date/time.") from None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    now = datetime.now(timezone.utc)
    if not now - timedelta(hours=1) <= dt <= now + timedelta(days=MAX_DAYS_AHEAD):
        raise PlanError(f"Departure must be between now and {MAX_DAYS_AHEAD} days from now (forecast range).")
    return dt


@require_POST
def plan(request):
    try:
        body = json.loads(request.body or b"{}")
        if not isinstance(body, dict):
            raise PlanError("Expected a JSON object.")
        interval = body.get("interval_mi", 25)
        if interval not in INTERVALS:
            raise PlanError("Checkpoint interval must be 10, 25 or 50 miles.")
        args = dict(
            origin=_place(body.get("origin"), "Origin"),
            destination=_place(body.get("destination"), "Destination"),
            departure=_departure(body.get("departure")),
            load_lb=_number(body.get("load_lb"), "Load weight", 0, MAX_LOAD_LB),
            interval_mi=interval,
            hos=bool(body.get("hos", True)),
        )
        key = "plan:" + hashlib.sha1(json.dumps(args, default=str, sort_keys=True).encode()).hexdigest()
        result = cache.get(key)
        if result is None:
            result = build_plan(**args)
            cache.set(key, result, 10 * 60)
        return JsonResponse(result)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Request body is not valid JSON."}, status=400)
    except PlanError as e:
        return JsonResponse({"error": str(e)}, status=400)
    except providers.ProviderError as e:
        return JsonResponse({"error": str(e)}, status=502)


@require_GET
def geocode(request):
    q = request.GET.get("q", "").strip()[:200]
    if len(q) < 3:
        return JsonResponse({"results": []})
    try:
        return JsonResponse({"results": providers.geocode(q)})
    except providers.ProviderError as e:
        return JsonResponse({"error": str(e)}, status=502)
