"""Small geometry helpers: distance and a route polyline you can query by mile."""

import bisect
import math
from dataclasses import dataclass, field

EARTH_RADIUS_MI = 3958.8


def haversine_mi(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_MI * math.asin(math.sqrt(h))


@dataclass
class Route:
    """A routed path. `secs[i]` is cumulative *driving* seconds at `coords[i]`."""

    coords: list[tuple[float, float]]  # (lat, lon)
    secs: list[float]
    name: str = ""
    miles: list[float] = field(init=False, repr=False)

    def __post_init__(self):
        self.miles = [0.0]
        for a, b in zip(self.coords, self.coords[1:]):
            self.miles.append(self.miles[-1] + haversine_mi(a, b))

    @property
    def length_mi(self) -> float:
        return self.miles[-1]

    @property
    def drive_s(self) -> float:
        return self.secs[-1]

    def at(self, mile: float) -> tuple[float, float, float]:
        """(lat, lon, driving seconds) at `mile` along the route, linearly interpolated."""
        i = bisect.bisect_left(self.miles, mile)
        if i <= 0:
            return (*self.coords[0], self.secs[0])
        if i >= len(self.miles):
            return (*self.coords[-1], self.secs[-1])
        m0, m1 = self.miles[i - 1], self.miles[i]
        f = (mile - m0) / (m1 - m0) if m1 > m0 else 0.0
        (la0, lo0), (la1, lo1) = self.coords[i - 1], self.coords[i]
        s0, s1 = self.secs[i - 1], self.secs[i]
        return la0 + (la1 - la0) * f, lo0 + (lo1 - lo0) * f, s0 + (s1 - s0) * f

    def overlap(self, other: "Route") -> float:
        """Share of this route's miles that run on `other`'s road geometry (0..1)."""
        theirs = {(round(la, 4), round(lo, 4)) for la, lo in other.coords}
        shared = sum(
            self.miles[i + 1] - self.miles[i]
            for i, (la, lo) in enumerate(self.coords[:-1])
            if (round(la, 4), round(lo, 4)) in theirs
        )
        return shared / self.length_mi if self.length_mi else 1.0
