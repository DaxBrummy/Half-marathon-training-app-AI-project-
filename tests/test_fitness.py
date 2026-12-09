"""
Tests for fitness.py.

Reference values come from Jack Daniels' published VDOT tables: a VDOT of 50
is a 19:57 5K or a 3:10:49 marathon, with a 6:51/mile (4:15/km) tempo pace.

Run from the project folder with:   python -m unittest tests.test_fitness -v
"""

import unittest

import fitness as f

FIVE_K = f.DISTANCES["5K"]
MARATHON = f.DISTANCES["Marathon"]
HALF = f.HALF_MARATHON_MILES


def result(label, time_seconds):
    """Build a fake best_times row like the ones db.get_best_times returns."""
    return {"distance_label": label,
            "distance_miles": f.DISTANCES[label],
            "time_seconds": time_seconds,
            "date": "2026-10-18"}


class ParsingAndFormattingTests(unittest.TestCase):
    def test_parse_time_formats(self):
        self.assertEqual(f.parse_time("2:05:30"), 7530)
        self.assertEqual(f.parse_time("19:57"), 1197)
        self.assertEqual(f.parse_time(" 19:57.4 "), 1197)   # rounds
        self.assertEqual(f.parse_time("5:00:00"), 18000)

    def test_parse_time_rejects_bad_input(self):
        for bad in ["", "abc", "45", "1:2:3:4", "1:75:00", "10:75", "-5:00",
                    "0:00"]:
            with self.subTest(text=bad):
                with self.assertRaises(ValueError):
                    f.parse_time(bad)

    def test_format_time(self):
        self.assertEqual(f.format_time(7200), "2:00:00")
        self.assertEqual(f.format_time(1197), "19:57")
        self.assertEqual(f.format_time(18000), "5:00:00")

    def test_format_pace(self):
        self.assertEqual(f.format_pace(549), "9:09")
        self.assertEqual(f.format_pace(599.6), "10:00")   # rounds up cleanly

    def test_validate_result(self):
        f.validate_result(1500, FIVE_K)                    # 25:00 5K is fine
        with self.assertRaises(ValueError):
            f.validate_result(7200, FIVE_K)                # 5K in 2 hours
        with self.assertRaises(ValueError):
            f.validate_result(60, 1.0)                     # 1:00 mile


class RiegelTests(unittest.TestCase):
    def test_same_distance_returns_same_time(self):
        self.assertAlmostEqual(f.riegel_predict(1500, FIVE_K, FIVE_K), 1500)

    def test_five_hour_marathon_predicts_about_2_24_half(self):
        predicted = f.riegel_predict(18000, MARATHON, HALF)
        self.assertAlmostEqual(predicted, 8633, delta=10)   # ~2:23:53

    def test_longer_distance_takes_more_than_proportionally_longer(self):
        # Doubling distance should MORE than double the time (exponent > 1).
        self.assertGreater(f.riegel_predict(1500, FIVE_K, FIVE_K * 2), 3000)


class VdotTests(unittest.TestCase):
    def test_matches_daniels_table_for_vdot_50(self):
        self.assertAlmostEqual(
            f.vdot_from_performance(19 * 60 + 57, FIVE_K), 50, delta=0.2)
        self.assertAlmostEqual(
            f.vdot_from_performance(3 * 3600 + 10 * 60 + 49, MARATHON),
            50, delta=0.2)

    def test_faster_time_gives_higher_vdot(self):
        self.assertGreater(f.vdot_from_performance(1400, FIVE_K),
                           f.vdot_from_performance(1500, FIVE_K))

    def test_time_from_vdot_round_trip(self):
        vdot = f.vdot_from_performance(18000, MARATHON)
        self.assertAlmostEqual(f.time_from_vdot(vdot, MARATHON), 18000,
                               delta=1)

    def test_vdot_50_half_marathon_time(self):
        # Daniels table lists about 1:31:35 for VDOT 50.
        self.assertAlmostEqual(f.time_from_vdot(50, HALF), 5495, delta=15)

    def test_vdot_50_tempo_pace(self):
        paces = f.training_paces(50)
        self.assertAlmostEqual(paces["tempo"], 6 * 60 + 51, delta=4)

    def test_pace_ordering_is_sensible(self):
        p = f.training_paces(36)
        order = ["easy_slow", "easy", "easy_fast", "marathon",
                 "half_marathon", "tempo", "interval"]
        values = [p[name] for name in order]
        # Each pace should be faster (fewer seconds per mile) than the last.
        self.assertEqual(values, sorted(values, reverse=True))

    def test_goal_two_hour_half_pace(self):
        vdot = f.vdot_from_performance(7200, HALF)
        paces = f.training_paces(vdot)
        self.assertAlmostEqual(paces["half_marathon"], 7200 / HALF, delta=1)
        self.assertAlmostEqual(7200 / HALF, 549, delta=1)    # 9:09 / mile


class SummaryTests(unittest.TestCase):
    def test_no_results(self):
        self.assertEqual(f.best_fitness_source([]), (None, None))
        summary = f.fitness_summary([], 7200)
        self.assertFalse(summary["has_data"])
        self.assertAlmostEqual(summary["goal_pace"], 549, delta=1)

    def test_picks_highest_vdot_result(self):
        slow_marathon = result("Marathon", 18000)           # VDOT ~28.7
        quick_10k = result("10K", 3300)                      # 55:00 -> higher
        vdot, source = f.best_fitness_source([slow_marathon, quick_10k])
        self.assertEqual(source["distance_label"], "10K")
        self.assertGreater(vdot, 35)

    def test_ignores_mile_when_longer_results_exist(self):
        fast_mile = result("Mile", 360)                      # 6:00 mile
        marathon = result("Marathon", 18000)
        _, source = f.best_fitness_source([fast_mile, marathon])
        self.assertEqual(source["distance_label"], "Marathon")

    def test_uses_mile_if_it_is_the_only_result(self):
        _, source = f.best_fitness_source([result("Mile", 480)])
        self.assertEqual(source["distance_label"], "Mile")

    def test_summary_for_five_hour_marathon(self):
        summary = f.fitness_summary([result("Marathon", 18000)], 7200)
        self.assertTrue(summary["has_data"])
        self.assertAlmostEqual(summary["vdot"], 28.7, delta=0.3)
        self.assertAlmostEqual(summary["predicted_half_seconds"], 8633,
                               delta=10)
        # Predicted is slower than the 2:00 goal, so the gap is positive.
        self.assertAlmostEqual(summary["gap_seconds"], 1433, delta=10)
        self.assertIn("easy", summary["paces"])

    def test_summary_gap_is_negative_when_ahead_of_goal(self):
        summary = f.fitness_summary([result("Half Marathon", 6900)], 7200)
        self.assertLess(summary["gap_seconds"], 0)


if __name__ == "__main__":
    unittest.main()
