from unittest import mock

from django.test import SimpleTestCase

from .geo import Route
from .plan import checkpoint_miles, explain, hos_clock, rank_key, spans
from .providers import decode_polyline6
from .risk import Risk, assess, rain_risk, snow_risk, wind_risk

H = 3600


class RiskRules(SimpleTestCase):
    def test_wind_bands(self):
        cases = [(24.9, Risk.LOW), (25, Risk.MODERATE), (34.9, Risk.MODERATE), (35, Risk.HIGH),
                 (44.9, Risk.HIGH), (45, Risk.SEVERE), (54.9, Risk.SEVERE), (55, Risk.NO_TRAVEL)]
        for mph, expected in cases:
            self.assertEqual(wind_risk(mph, 10_000), expected, mph)

    def test_load_rules(self):
        self.assertEqual(wind_risk(60, 0), Risk.NO_TRAVEL)  # >=55 no travel for any load
        self.assertEqual(wind_risk(50, 30_000), Risk.SEVERE)
        self.assertEqual(wind_risk(50, 30_001), Risk.NO_TRAVEL)
        self.assertEqual(wind_risk(40, 40_000), Risk.HIGH)
        self.assertEqual(wind_risk(40, 40_001), Risk.SEVERE)
        self.assertEqual(wind_risk(30, 80_000), Risk.MODERATE)  # load rules only touch 35+ mph

    def test_precip_bands(self):
        for rate, expected in [(0.09, Risk.LOW), (0.10, Risk.MODERATE), (0.25, Risk.HIGH),
                               (0.50, Risk.SEVERE), (1.00, Risk.SEVERE), (1.01, Risk.NO_TRAVEL)]:
            self.assertEqual(rain_risk(rate), expected, rate)
        for rate, expected in [(0.4, Risk.LOW), (0.5, Risk.MODERATE), (1.0, Risk.HIGH),
                               (2.0, Risk.SEVERE), (3.0, Risk.SEVERE), (3.1, Risk.NO_TRAVEL)]:
            self.assertEqual(snow_risk(rate), expected, rate)

    def test_worst_condition_wins(self):
        self.assertEqual(assess(10, 0.3, 0.6, 0), (Risk.HIGH, "rain"))
        self.assertEqual(assess(40, 0, 0, 45_000), (Risk.SEVERE, "wind"))
        self.assertEqual(assess(5, 0, 0, 45_000), (Risk.LOW, None))


class Checkpoints(SimpleTestCase):
    def test_marks_include_origin_and_destination(self):
        self.assertEqual(checkpoint_miles(100, 25), [0, 25, 50, 75, 100])
        self.assertEqual(checkpoint_miles(60, 25), [0, 25, 50, 60])

    def test_spans_cover_the_route(self):
        marks = checkpoint_miles(137.4, 10)
        self.assertAlmostEqual(sum(spans(marks)), 137.4)
        self.assertEqual(spans([0, 10, 20])[1], 10)

    def test_route_interpolation(self):
        r = Route([(0.0, 0.0), (0.0, 1.0)], [0, 3600])
        lat, lon, secs = r.at(r.length_mi / 2)
        self.assertAlmostEqual(lon, 0.5)
        self.assertAlmostEqual(secs, 1800)

    def test_polyline6(self):
        # Two points: (38.5, -120.2), (40.7, -120.95) encoded at 1e6 precision.
        self.assertEqual(decode_polyline6("_izlhA~rlgdF_{geC~ywl@"), [(38.5, -120.2), (40.7, -120.95)])


class HoursOfService(SimpleTestCase):
    def test_short_trip_unchanged(self):
        self.assertEqual(hos_clock(5 * H), 5 * H)

    def test_break_after_eight_hours(self):
        self.assertEqual(hos_clock(9 * H), 9.5 * H)

    def test_reset_after_eleven_hours(self):
        self.assertEqual(hos_clock(11 * H), 11.5 * H)  # arriving at the limit needs no reset
        self.assertEqual(hos_clock(12 * H), 12 * H + 0.5 * H + 10 * H)


def route(letter, nt=0, severe=0, high=0, avg=0.0, hours=10.0):
    return {"letter": letter, "risk_miles": [0, 0, high, severe, nt], "avg_risk": avg, "duration_h": hours}


class Recommendation(SimpleTestCase):
    def test_preference_order(self):
        routes = [
            route("A", severe=20, hours=8),           # fastest but most severe miles
            route("B", severe=0, high=50, hours=12),
            route("C", severe=0, high=10, avg=0.9, hours=14),
        ]
        ranked = sorted(routes, key=rank_key)
        self.assertEqual([r["letter"] for r in ranked], ["C", "B", "A"])
        self.assertIn("Fewest High-risk miles", explain(ranked[0], ranked[1]))

    def test_no_travel_beats_everything(self):
        a, b = route("A", nt=5), route("B", severe=100)
        self.assertEqual(min([a, b], key=rank_key)["letter"], "B")

    def test_time_breaks_ties(self):
        a, b = route("A", avg=0.2, hours=11), route("B", avg=0.2, hours=10)
        best, other = sorted([a, b], key=rank_key)
        self.assertEqual(best["letter"], "B")
        self.assertIn("Shortest travel time", explain(best, other))


class Api(SimpleTestCase):
    def test_validation_errors_are_400(self):
        r = self.client.post("/api/plan", {"origin": "", "load_lb": 1}, content_type="application/json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("error", r.json())

    def test_bad_interval(self):
        r = self.client.post("/api/plan", {"interval_mi": 7}, content_type="application/json")
        self.assertContains(r, "interval", status_code=400)

    @mock.patch("planner.views.providers.geocode", return_value=[])
    def test_unknown_place(self, _):
        body = {"origin": "nowhere-ville", "destination": "x", "departure": "2999-01-01T00:00:00Z", "load_lb": 1}
        r = self.client.post("/api/plan", body, content_type="application/json")
        self.assertEqual(r.status_code, 400)
