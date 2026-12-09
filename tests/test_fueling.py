"""
Tests for fueling.py (fueling recommendations).

Run from the project folder with:   python -m unittest tests.test_fueling -v
"""

import os
import tempfile
import unittest
from datetime import date

import db
import fitness
import fueling as fu
import fuellog
import plan_store

MARATHON = fitness.DISTANCES["Marathon"]


def log(run_date, rate, gi="none", **extra):
    """A fake fueling-log row like db.get_fueling_logs returns."""
    row = {"run_date": run_date, "carbs_per_hour_g": rate, "gi_rating": gi,
           "carbs_per_gel_g": 25, "drink_carbs_g": None, "fluids_oz": None,
           "used_electrolytes": 1, "first_fuel_minute": 40,
           "change_note": None, "run_duration_seconds": 6000, "run_type": "long"}
    row.update(extra)
    return row


class RunLengthTests(unittest.TestCase):
    def test_estimate_minutes(self):
        self.assertAlmostEqual(fu.estimate_minutes(
            {"distance_miles": 6.0, "target_pace_secs": 600}), 60.0)
        self.assertAlmostEqual(fu.estimate_minutes(
            {"distance_miles": 6.0, "target_pace_secs": None}), 66.0)
        self.assertEqual(fu.estimate_minutes(
            {"distance_miles": None, "target_pace_secs": 600}), 0)

    def test_start_rate_steps(self):
        self.assertEqual(fu.start_rate(60), 0)
        self.assertEqual(fu.start_rate(74.9), 0)
        # Every fueled run starts at 50 g/h, whatever its length.
        for minutes in (75, 119, 120, 179, 180, 300):
            self.assertEqual(fu.start_rate(minutes), 50)

    def test_ceiling(self):
        self.assertEqual(fu.duration_ceiling(90), 50)
        self.assertEqual(fu.duration_ceiling(105), 60)
        self.assertEqual(fu.duration_ceiling(300), 60)


class InformativeLogTests(unittest.TestCase):
    def test_water_only_and_missing_rates_are_skipped(self):
        logs = [log("2026-12-12", 0), log("2026-12-05", None),
                log("2026-11-28", 35)]
        self.assertEqual([l["run_date"] for l in fu.informative_logs(logs)],
                         ["2026-11-28"])

    def test_only_the_most_recent_few_count(self):
        logs = [log(f"2026-12-{day:02d}", 30) for day in range(20, 10, -1)]
        self.assertEqual(len(fu.informative_logs(logs)), fu.RECENT_LOGS)


class AdaptTests(unittest.TestCase):
    def test_no_logs_means_the_starting_plan(self):
        rate, basis, reason = fu.adapt([])
        self.assertIsNone(rate)
        self.assertEqual(basis, "start")
        self.assertIn("starting plan", reason)

    def test_severe_trouble_backs_off_15(self):
        rate, basis, _ = fu.adapt([log("2026-12-05", 50, "severe")])
        self.assertEqual((rate, basis), (35, "severe"))

    def test_severe_trouble_never_goes_below_the_floor(self):
        rate, _, _ = fu.adapt([log("2026-12-05", 30, "severe")])
        self.assertEqual(rate, fu.MIN_CARBS_PER_HOUR)

    def test_mild_trouble_returns_to_the_last_rate_that_felt_fine(self):
        logs = [log("2026-12-12", 45, "mild"), log("2026-12-05", 35, "none")]
        rate, basis, reason = fu.adapt(logs)
        self.assertEqual((rate, basis), (35, "mild"))
        self.assertIn("felt fine", reason)

    def test_mild_trouble_with_no_clean_history_eases_5(self):
        rate, basis, _ = fu.adapt([log("2026-12-12", 40, "mild")])
        self.assertEqual((rate, basis), (35, "mild"))

    def test_one_clean_run_repeats_the_same_rate(self):
        rate, basis, _ = fu.adapt([log("2026-12-05", 35)])
        self.assertEqual((rate, basis), (35, "confirm"))

    def test_two_clean_runs_raise_by_10_when_under_40(self):
        logs = [log("2026-12-12", 35), log("2026-12-05", 30)]
        rate, basis, _ = fu.adapt(logs)
        self.assertEqual((rate, basis), (45, "raise"))

    def test_two_clean_runs_raise_by_5_from_40_up(self):
        logs = [log("2026-12-12", 45), log("2026-12-05", 45)]
        self.assertEqual(fu.adapt(logs)[0], 50)

    def test_raises_never_pass_the_top_of_the_range(self):
        logs = [log("2026-12-12", 58), log("2026-12-05", 57)]
        self.assertEqual(fu.adapt(logs)[0], 60)
        logs = [log("2026-12-12", 60), log("2026-12-05", 60)]
        rate, basis, _ = fu.adapt(logs)
        self.assertEqual((rate, basis), (60, "hold_max"))

    def test_a_clean_run_at_a_much_lower_rate_does_not_count_toward_a_streak(self):
        # 45 g/h clean, but the run before was 30 g/h: only one clean run
        # at the current level, so repeat it once more.
        logs = [log("2026-12-12", 45), log("2026-12-05", 30)]
        self.assertEqual(fu.adapt(logs)[1], "confirm")

    def test_a_problem_run_breaks_the_streak(self):
        logs = [log("2026-12-12", 40), log("2026-12-05", 40, "mild"),
                log("2026-11-28", 40)]
        self.assertEqual(fu.adapt(logs)[1], "confirm")

    def test_water_only_runs_do_not_disturb_the_learning(self):
        logs = [log("2026-12-19", 0, "none"), log("2026-12-12", 35),
                log("2026-12-05", 35)]
        self.assertEqual(fu.adapt(logs)[0:2], (45, "raise"))

    def test_progression_over_a_season(self):
        """severe -> back off -> clean x2 -> step up."""
        history = []
        history.insert(0, log("2026-12-05", 45, "severe"))
        self.assertEqual(fu.adapt(history)[0], 30)
        history.insert(0, log("2027-01-02", 30))            # clean at 30
        self.assertEqual(fu.adapt(history)[:2], (30, "confirm"))
        history.insert(0, log("2027-01-09", 30))            # clean again
        self.assertEqual(fu.adapt(history)[:2], (40, "raise"))


class RecommendTests(unittest.TestCase):
    def test_short_runs_are_water_only(self):
        rec = fu.recommend(60, [])
        self.assertTrue(rec["water_only"])
        self.assertEqual(rec["gels"], 0)
        self.assertEqual(fu.summary_line(rec), "Water only (under 75 minutes)")

    def test_starting_plan_is_at_least_50_for_every_fueled_run(self):
        targets = [fu.recommend(m, [])["target_carbs_per_hour"]
                   for m in (80, 130, 190)]
        self.assertEqual(targets, [50, 50, 50])

    def test_starting_plan_for_90_minutes(self):
        rec = fu.recommend(90, [])
        self.assertEqual(rec["gel_minutes"], [40, 75])
        self.assertEqual(rec["gels"], 2)
        self.assertEqual(rec["gel_carbs"], 25)
        self.assertTrue(rec["electrolytes"])
        self.assertEqual(rec["fluids_total_oz"], 30)        # 20 oz/h x 1.5 h
        self.assertEqual(rec["basis"], "start")

    def test_ceiling_caps_a_high_rate_on_a_shorter_run(self):
        logs = [log("2026-12-12", 58), log("2026-12-05", 57)]   # wants 60
        rec = fu.recommend(95, logs)
        self.assertEqual(rec["target_carbs_per_hour"], 50)
        self.assertIn("Capped at 50", rec["reason"])

    def test_severe_log_lowers_the_target_below_the_start_value(self):
        rec = fu.recommend(150, [log("2026-12-05", 50, "severe")])
        self.assertEqual(rec["target_carbs_per_hour"], 35)       # backs off from the 50 start
        self.assertEqual(rec["basis"], "severe")
        self.assertTrue(any("doctor" in tip for tip in rec["tips"]))

    def test_mild_log_gives_split_gel_advice(self):
        rec = fu.recommend(150, [log("2026-12-05", 40, "mild")])
        self.assertTrue(any("two halves" in tip for tip in rec["tips"]))

    def test_uses_the_gel_size_from_your_last_log(self):
        rec = fu.recommend(150, [log("2026-12-05", 40, carbs_per_gel_g=40)])
        self.assertEqual(rec["gel_carbs"], 40)
        self.assertLess(rec["gels"], 4)                  # fewer, bigger gels

    def test_sports_drink_carbs_reduce_the_gels(self):
        # 6000 s = 100 min run with 50 g of drink carbs = 30 g/h from drink.
        no_drink = fu.recommend(150, [log("2026-12-05", 40)])
        with_drink = fu.recommend(150, [log("2026-12-05", 40,
                                            drink_carbs_g=50)])
        self.assertEqual(with_drink["drink_carbs_per_hour"], 30.0)
        self.assertLess(with_drink["gels"], no_drink["gels"])
        self.assertIn("sports drink", fu.summary_line(with_drink))

    def test_drink_that_covers_everything_means_no_gels(self):
        rec = fu.recommend(150, [log("2026-12-05", 40, drink_carbs_g=100)])
        self.assertEqual(rec["gels"], 0)
        self.assertNotIn("gel", fu.summary_line(rec))
        self.assertIn("sports drink", fu.summary_line(rec))

    def test_first_fuel_time_comes_from_the_last_clean_run(self):
        rec = fu.recommend(150, [log("2026-12-05", 35, first_fuel_minute=30)])
        self.assertEqual(rec["gel_minutes"][0], 30)

    def test_fluids_follow_what_you_actually_drank(self):
        # 30 oz over a 100-minute run = 18 oz/hour
        rec = fu.recommend(150, [log("2026-12-05", 35, fluids_oz=30)])
        self.assertEqual(rec["fluids_oz_per_hour"], 18)
        # An implausible amount is ignored in favour of the default.
        rec = fu.recommend(150, [log("2026-12-05", 35, fluids_oz=150)])
        self.assertEqual(rec["fluids_oz_per_hour"], 20)

    def test_your_own_change_note_is_shown(self):
        rec = fu.recommend(150, [log("2026-12-05", 35,
                                     change_note="start earlier")])
        self.assertIn("start earlier", rec["last_note"])
        self.assertIn("Dec 05", rec["last_note"])

    def test_electrolyte_reminder(self):
        rec = fu.recommend(150, [log("2026-12-05", 35, used_electrolytes=0)])
        self.assertTrue(any("electrolytes" in tip for tip in rec["tips"]))
        rec = fu.recommend(150, [log("2026-12-05", 35, used_electrolytes=1)])
        self.assertFalse(any("didn't use electrolytes" in tip
                             for tip in rec["tips"]))

    def test_schedule_rules_hold_for_many_runs_and_rates(self):
        for minutes in range(75, 301, 5):
            for rate in (None, 25, 40, 55, 60):
                logs = [] if rate is None else [log("2026-12-05", rate)]
                rec = fu.recommend(minutes, logs)
                times = rec["gel_minutes"]
                with self.subTest(minutes=minutes, rate=rate):
                    self.assertEqual(times, sorted(set(times)))
                    if times:
                        self.assertLessEqual(times[-1], minutes - 15)
                        self.assertGreaterEqual(times[0], 0)
                    # 25 minutes apart (20 for targets above 50 g/h), minus
                    # the 5-minute rounding.
                    shortest = 20 if rec["target_carbs_per_hour"] <= 50 else 15
                    for a, b in zip(times, times[1:]):
                        self.assertGreaterEqual(b - a, shortest)
                        self.assertLessEqual(b - a, 50)
                    self.assertLessEqual(rec["target_carbs_per_hour"], 60)
                    # The plan never over-delivers by much; and on longer
                    # runs (where the first-gel delay matters less) it also
                    # gets close to the target.
                    gap = rec["achieved_carbs_per_hour"] - rec["target_carbs_per_hour"]
                    self.assertLessEqual(gap, 14)
                    if minutes >= 150 and rate in (None, 25, 40):
                        self.assertGreaterEqual(gap, -14)


class WordingTests(unittest.TestCase):
    def test_summary_line(self):
        line = fu.summary_line(fu.recommend(120, []))
        self.assertEqual(
            line, "3 gels (25 g) at minutes 40, 70, 105; about 38 g carbs/h; "
                  "40 oz fluids with electrolytes")

    def test_single_gel_wording(self):
        rec = fu.recommend(90, [])
        rec.update(gels=1, gel_minutes=[40])
        self.assertIn("1 gel (25 g) at minute 40", fu.summary_line(rec))

    def test_detail_text(self):
        text = fu.detail_text(fu.recommend(150, [log("2026-12-05", 40,
                                                     change_note="go earlier")]))
        for piece in ("Target: about", "Gels:", "Fluids:", "go earlier",
                      "not medical advice", "- "):
            self.assertIn(piece, text)

    def test_water_only_detail_is_short(self):
        text = fu.detail_text(fu.recommend(50, []))
        self.assertIn("Water is fine", text)
        self.assertNotIn("Gels:", text)


class DatabaseTests(unittest.TestCase):
    TODAY = date(2026, 11, 16)

    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        db.init_db(self.path)
        db.save_profile("SLC Half", "2027-04-24", 7200, "2026-11-16",
                        db_path=self.path)
        db.add_best_time("Marathon", MARATHON, 18000, "2026-10-18",
                         db_path=self.path)
        plan_store.generate_and_apply(today=self.TODAY, db_path=self.path)

    def tearDown(self):
        os.remove(self.path)

    def test_early_short_long_runs_are_left_out(self):
        found = fu.upcoming_recommendations(self.TODAY, self.path, limit=50)
        self.assertTrue(found)
        for item in found:
            self.assertGreaterEqual(item["minutes"], 75)
        first = found[0]["workout"]
        self.assertGreater(first["date"], "2026-12-20")   # not weeks 1-5

    def test_results_are_in_date_order_and_limited(self):
        found = fu.upcoming_recommendations(self.TODAY, self.path, limit=3)
        self.assertEqual(len(found), 3)
        dates = [i["workout"]["date"] for i in found]
        self.assertEqual(dates, sorted(dates))

    def test_completed_runs_are_not_listed(self):
        first = fu.upcoming_recommendations(self.TODAY, self.path)[0]["workout"]
        db.add_run_log(first["date"], first["workout_type"], 7.0, 5400,
                       workout_id=first["id"], db_path=self.path)
        again = fu.upcoming_recommendations(self.TODAY, self.path)
        self.assertNotIn(first["id"], [i["workout"]["id"] for i in again])

    def test_plan_line_for_a_long_run_and_for_other_days(self):
        found = fu.upcoming_recommendations(self.TODAY, self.path)
        line = fu.plan_line(found[0]["workout"], self.TODAY, self.path)
        self.assertTrue(line.startswith("Fueling: "))
        easy = [w for w in db.get_workouts(db_path=self.path)
                if w["workout_type"] == "easy" and w["distance_miles"] < 4][0]
        self.assertEqual(fu.plan_line(easy, self.TODAY, self.path), "")
        strength = [w for w in db.get_workouts(db_path=self.path)
                    if w["workout_type"] == "strength"][0]
        self.assertEqual(fu.plan_line(strength, self.TODAY, self.path), "")

    def test_short_long_runs_say_water_only(self):
        week1_long = db.get_workouts("2026-11-21", "2026-11-21", self.path)[0]
        self.assertEqual(week1_long["workout_type"], "long")
        self.assertEqual(fu.plan_line(week1_long, self.TODAY, self.path),
                         "Fueling: Water only (under 75 minutes)")

    def test_past_and_completed_days_have_no_line(self):
        found = fu.upcoming_recommendations(self.TODAY, self.path)
        workout = found[0]["workout"]
        self.assertEqual(
            fu.plan_line(workout, date.fromisoformat(workout["date"])
                         .replace(year=2028), self.path), "")
        db.add_run_log(workout["date"], "long", 7.0, 5400,
                       workout_id=workout["id"], db_path=self.path)
        self.assertEqual(fu.plan_line(workout, self.TODAY, self.path), "")

    def test_logging_a_severe_run_changes_the_next_recommendation(self):
        found = fu.upcoming_recommendations(self.TODAY, self.path)
        first = found[0]["workout"]
        run_id = db.add_run_log(first["date"], "long", 7.0, 5400,
                                workout_id=first["id"], db_path=self.path)
        run = db.get_run_logs(db_path=self.path)[0]
        # 2 gels of 25 g in 90 minutes = about 33 g/h, with severe GI trouble.
        db.add_fueling_log(run_id, db_path=self.path,
                           **fuellog.validate_fuel_entry(
                               run, "2", "25", "", "30", "30", True, "severe"))
        after = fu.upcoming_recommendations(self.TODAY, self.path)[0]
        start = fu.start_rate(after["minutes"])
        self.assertEqual(after["rec"]["basis"], "severe")
        self.assertLess(after["rec"]["target_carbs_per_hour"], start)


if __name__ == "__main__":
    unittest.main()
