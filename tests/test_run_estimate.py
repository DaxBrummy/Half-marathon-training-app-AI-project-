"""Tests for fitness from ordinary tempo runs (run_estimate.py) and how it
reaches predictions, the plan and suggestions."""

import unittest
from datetime import date

import db
import fitness
import plan_store
import proposals
import results
import run_estimate
from tests.test_web_log import WebCase

TODAY = date(2026, 11, 18)


def log(day, kind, miles, seconds, ident=1):
    return {"id": ident, "date": day, "workout_type": kind,
            "distance_miles": miles, "duration_seconds": seconds,
            "avg_hr": None}


def tempo_seconds(vdot, miles):
    return fitness.pace_at_intensity(vdot, 0.88) * miles


def race(day, seconds=2820, label="10K"):
    return {"id": 1, "distance_label": label,
            "distance_miles": fitness.DISTANCES[label],
            "time_seconds": seconds, "date": day, "notes": ""}


def tempos(vdot, days):
    return [log(d, "tempo", 4, tempo_seconds(vdot, 4), i)
            for i, d in enumerate(days)]


class EvidenceTests(unittest.TestCase):
    def test_no_tempo_runs_means_no_estimate(self):
        r = run_estimate.estimate([log("2026-11-10", "easy", 5, 2900)], TODAY)
        self.assertFalse(r["has_estimate"])

    def test_single_run_with_no_race_is_too_thin(self):
        runs = tempos(48, ["2026-11-10"])
        self.assertFalse(run_estimate.estimate(runs, TODAY)["has_estimate"])

    def test_two_runs_and_no_race_use_the_runs_alone(self):
        runs = tempos(48, ["2026-11-10", "2026-11-03"])
        r = run_estimate.estimate(runs, TODAY, race_miles=13.1)
        self.assertEqual(r["vdot"], 48.0)
        self.assertEqual(r["confidence"], "low")
        self.assertGreater(r["predicted_seconds"], 0)

    def test_blends_toward_the_tempo_runs_and_rounds_to_half_points(self):
        base = fitness.vdot_from_performance(2820, fitness.DISTANCES["10K"])
        runs = tempos(base + 2, ["2026-11-10", "2026-11-03", "2026-10-27"])
        r = run_estimate.estimate(runs, TODAY, [race("2026-10-01")])
        self.assertEqual(r["confidence"], "fair")
        self.assertAlmostEqual(r["vdot"], round((base + 1.0) * 2) / 2)
        self.assertEqual(r["comment"], "higher")

    def test_one_or_two_runs_move_it_less_than_three(self):
        base = fitness.vdot_from_performance(2820, fitness.DISTANCES["10K"])
        two = run_estimate.estimate(tempos(base + 2, ["2026-11-10", "2026-11-03"]),
                                    TODAY, [race("2026-10-01")])
        three = run_estimate.estimate(
            tempos(base + 2, ["2026-11-10", "2026-11-03", "2026-10-27"]),
            TODAY, [race("2026-10-01")])
        self.assertLess(two["vdot"], three["vdot"])

    def test_change_is_capped_while_the_race_is_recent(self):
        base = fitness.vdot_from_performance(2820, fitness.DISTANCES["10K"])
        runs = tempos(base + 12, ["2026-11-10", "2026-11-03", "2026-10-27"])
        r = run_estimate.estimate(runs, TODAY, [race("2026-10-01")])
        self.assertTrue(r["capped"])
        self.assertLessEqual(r["vdot"], base + 3.01)

    def test_old_race_no_longer_holds_it_back(self):
        base = fitness.vdot_from_performance(2820, fitness.DISTANCES["10K"])
        runs = tempos(base + 8, ["2026-11-10", "2026-11-03", "2026-10-27"])
        r = run_estimate.estimate(runs, TODAY, [race("2025-06-01")])
        self.assertFalse(r["capped"])
        self.assertGreater(r["vdot"], base + 5)

    def test_tempo_runs_before_a_newer_race_stop_counting(self):
        runs = tempos(50, ["2026-11-03", "2026-10-27", "2026-10-20"])
        r = run_estimate.estimate(runs, TODAY, [race("2026-11-10")])
        self.assertFalse(r["has_estimate"])

    def test_old_short_and_wrong_type_runs_are_ignored(self):
        runs = [log("2026-08-01", "tempo", 4, tempo_seconds(48, 4), 1),
                log("2026-11-10", "tempo", 1.5, 600, 2),
                log("2026-11-11", "tempo", 3, 800, 3),
                log("2026-11-12", "long", 8, 4000, 4),
                log("2026-11-25", "tempo", 4, tempo_seconds(48, 4), 5)]
        self.assertFalse(run_estimate.estimate(runs, TODAY, [race("2026-10-01")])["has_estimate"])

    def test_median_ignores_one_odd_run(self):
        runs = (tempos(48, ["2026-11-10", "2026-11-03", "2026-10-27"])
                + [log("2026-10-20", "tempo", 4, tempo_seconds(38, 4), 9)])
        r = run_estimate.estimate(runs, TODAY)
        self.assertAlmostEqual(r["estimate"], 48, places=1)

    def test_easy_check(self):
        paces = fitness.training_paces(45)
        def easy(pace):
            return [log(f"2026-11-{d:02d}", "easy", 5, pace * 5, d) for d in (3, 5, 8)]
        self.assertEqual(run_estimate.easy_check(easy(paces["easy"]), TODAY, 45)["verdict"], "in_range")
        self.assertEqual(run_estimate.easy_check(easy(paces["easy_fast"] - 40), TODAY, 45)["verdict"], "fast")
        self.assertEqual(run_estimate.easy_check(easy(paces["easy_slow"] + 80), TODAY, 45)["verdict"], "slow")
        self.assertIsNone(run_estimate.easy_check(easy(500)[:2], TODAY, 45))
        self.assertIsNone(run_estimate.easy_check(easy(500), TODAY, None))


class FlowsIntoFitnessTests(WebCase):
    def setUp(self):
        super().setUp()
        db.add_best_time("10K", fitness.DISTANCES["10K"], 2820, "2026-10-01",
                         db_path=self.path)
        self.base = fitness.vdot_from_performance(2820, fitness.DISTANCES["10K"])
        plan_store.generate_and_apply(today=date(2026, 11, 16), db_path=self.path)

    def add_tempos(self, vdot, days):
        for d in days:
            db.add_run_log(d, "tempo", 4.0, int(tempo_seconds(vdot, 4)), 150,
                           None, db_path=self.path)

    def source(self):
        return fitness.best_fitness_source(
            results.fitness_results(self.path, TODAY))

    def test_without_tempo_runs_nothing_changes(self):
        vdot, src = self.source()
        self.assertAlmostEqual(vdot, self.base, places=3)
        self.assertFalse(src.get("adjusted"))

    def test_tempo_runs_change_fitness_and_prediction(self):
        self.add_tempos(self.base + 4, ["2026-11-17", "2026-11-10", "2026-11-03"])
        vdot, src = self.source()
        self.assertTrue(src["adjusted"])
        self.assertGreater(vdot, self.base + 1)
        page = self.text(self.client.get("/best-times"))
        self.assertIn("Used in your plan", page)
        self.assertIn("Recent tempo runs", page)

    def test_new_race_takes_over_again(self):
        self.add_tempos(self.base + 4, ["2026-11-17", "2026-11-10", "2026-11-03"])
        db.add_best_time("5K", fitness.DISTANCES["5K"], 1300, "2026-11-18",
                         db_path=self.path)
        _, src = self.source()
        self.assertFalse(src.get("adjusted"))

    def test_suggestion_to_update_paces_appears_and_plan_follows(self):
        self.add_tempos(self.base + 5, ["2026-11-17", "2026-11-10", "2026-11-03"])
        found = proposals.detect(TODAY, self.path)
        fit = [c for c in found if c["action"].get("type") == "update_paces"]
        self.assertEqual(len(fit), 1)
        self.assertIn("recent tempo runs", fit[0]["reason"])

    def test_small_tempo_drift_makes_no_suggestion(self):
        self.add_tempos(self.base + 0.8, ["2026-11-17", "2026-11-10", "2026-11-03"])
        found = proposals.detect(TODAY, self.path)
        self.assertEqual([c for c in found if c["action"].get("type") == "update_paces"], [])

    def test_predicted_chart_gets_a_point_per_tempo_date(self):
        import charts
        self.add_tempos(self.base + 3, ["2026-11-17", "2026-11-10", "2026-11-03"])
        history = charts.predicted_history(
            results.fitness_results(self.path, TODAY), fitness.HALF_MARATHON_MILES)
        self.assertEqual(len(history), 4)      # the race plus 3 tempo dates

    def test_page_explains_when_nothing_to_estimate(self):
        page = self.text(self.client.get("/best-times"))
        self.assertIn("Tempo runs and your fitness", page)
        self.assertIn("at least 2 miles and 15 minutes", page)

    def test_plan_can_be_built_from_tempo_runs_alone(self):
        import tempfile, os
        fd, path = tempfile.mkstemp(suffix=".db"); os.close(fd)
        db.init_db(path)
        import config
        config.ensure_default_profile(path)
        for d in ("2026-11-17", "2026-11-10"):
            db.add_run_log(d, "tempo", 4.0, int(tempo_seconds(45, 4)), 150, None, db_path=path)
        vdot, src = fitness.best_fitness_source(results.fitness_results(path, TODAY))
        self.assertAlmostEqual(vdot, 45, delta=0.3)
        os.remove(path)


if __name__ == "__main__":
    unittest.main()
