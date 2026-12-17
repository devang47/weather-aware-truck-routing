"""Weather risk rules, exactly as given in the assessment.

Boundary convention: the precipitation tables share endpoints (rain 0.25 is
listed as both Moderate and High). A value sitting exactly on a shared
endpoint goes to the *higher* level, the conservative choice for a safety
rule. The No Travel column is stated explicitly (">1.00", ">3.0", "≥55 mph")
and is followed literally. Wind bands are integer mph ranges, so 34.6 mph is
still Moderate (25 ≤ v < 35).
"""

from enum import IntEnum


class Risk(IntEnum):
    LOW = 0
    MODERATE = 1
    HIGH = 2
    SEVERE = 3
    NO_TRAVEL = 4

    @property
    def label(self) -> str:
        return ("Low", "Moderate", "High", "Severe", "No Travel")[self]


def wind_risk(mph: float, load_lb: float) -> Risk:
    """Sustained wind, with the load rules applied."""
    if mph >= 55:
        return Risk.NO_TRAVEL  # any load
    if mph >= 45:
        return Risk.NO_TRAVEL if load_lb > 30_000 else Risk.SEVERE
    if mph >= 35:
        return Risk.SEVERE if load_lb > 40_000 else Risk.HIGH
    if mph >= 25:
        return Risk.MODERATE
    return Risk.LOW


def _band(rate: float, moderate: float, high: float, severe: float, no_travel: float) -> Risk:
    if rate > no_travel:
        return Risk.NO_TRAVEL
    if rate >= severe:
        return Risk.SEVERE
    if rate >= high:
        return Risk.HIGH
    if rate >= moderate:
        return Risk.MODERATE
    return Risk.LOW


def rain_risk(in_per_hr: float) -> Risk:
    return _band(in_per_hr, 0.10, 0.25, 0.50, 1.00)


def snow_risk(in_per_hr: float) -> Risk:
    return _band(in_per_hr, 0.5, 1.0, 2.0, 3.0)


def assess(wind_mph: float, rain_in: float, snow_in: float, load_lb: float) -> tuple[Risk, str | None]:
    """Overall risk is the worst of the three conditions. Returns (risk, driving factor)."""
    levels = {
        "wind": wind_risk(wind_mph, load_lb),
        "rain": rain_risk(rain_in),
        "snow": snow_risk(snow_in),
    }
    factor = max(levels, key=levels.get)
    return levels[factor], (factor if levels[factor] > Risk.LOW else None)
