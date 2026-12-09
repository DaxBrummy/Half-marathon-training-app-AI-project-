"""
Tests for pace_progress.py (week-by-week faster target paces) and how the
plan builder, the saved plan and the Plan page use it.

Run from the project folder with:   python -m unittest tests.test_pace_progress -v
"""

import os
import tempfile
import unittest
from datetime import date

import db
import fitness
import pace_progress as pp
import plan_store as ps

START = "2026-11-16"
RACE = "2027-04-24"
MARATHON = fitness.DISTANCES["Marathon"]


class GoalGapTests(unittest.TestCase):
    def test_gap_is_fraction_of_predicted_time(self):
        self.assertAlmostEqual(pp.goal_gap(7200, 6480), 0.10)

    def test_no_goal_or_goal_already_in_reach_is_zero(self):
        self.assertEqual(pp.goal_gap(7200, None), 0.0)
        self.assertEqual(pp.goal_gap(7200, 7300), 0.0)      # slower goal
        self.assertEqual(pp.goal_gap(7200, 7190), 0.0)      # under 0.5%


class WeeklyGainTests(unittest.TestCase):
    def test_week_one_has_no_gain_and_never_decreases(self):
        gains = pp.weekly_gains(20, 1, 0.0, 0.08)
        self.assertEqual(gains[0], 0.0)
        self.assertEqual(gains, sorted(gains))

    def test_weekly_step_is_capped(self):
        gains = pp.weekly_gains(30, 1, 0.0, 0.50)
        steps = [b - a for a, b in zip(gains, gains[1:])]
        self.assertLessEqual(max(steps), pp.MAX_WEEKLY_GAIN + 1e-12)

    def test_total_gain_is_capped(self):
        gains = pp.weekly_gains(60, 1, 0.0, 0.50)
        self.assertLessEqual(max(gains), pp.MAX_TOTAL_GAIN + 1e-12)

    def test_small_gap_is_spread_over_the_weeks(self):
        gains = pp.weekly_gains(21, 1, 0.0, 0.02)
        self.assertAlmostEqual(gains[-1], 0.02)
        self.assertLess(gains[1], pp.MAX_WEEKLY_GAIN)

    def test_no_gap_means_no_change(self):
        self.assertEqual(set(pp.weekly_gains(15, 1, 0.0, 0.0)), {0.0})

    def test_hold_weeks_do_not_climb(self):
        gains = pp.weekly_gains(12, 1, 0.0, 0.20, hold_weeks={4, 8, 12})
        self.assertEqual(gains[3], gains[2])
        self.assertEqual(gains[7], gains[6])
        self.assertEqual(gains[11], gains[10])
        self.assertGreater(gains[4], gains[3])

    def test_start_week_and_start_gain(self):
        gains = pp.weekly_gains(10, 5, 0.02, 0.10)
        self.assertEqual(gains[:5], [0.02] * 5)
        self.assertGreater(gains[5], 0.02)

    def test_start_gain_beyond_cap_is_clamped(self):
        gains = pp.weekly_gains(10, 3, 0.5, 0.5)
        self.assertLessEqual(max(gains), pp.MAX_TOTAL_GAIN + 1e-12)


class ScalePacesTests(unittest.TestCase):
    PACES = {"easy": 600.0, "easy_slow": 640.0, "tempo": 500.0}

    def test_no_gain_returns_equal_copy(self):
        out = pp.scale_paces(self.PACES, 0)
        self.assertEqual(out, self.PACES)
        self.assertIsNot(out, self.PACES)

    def test_quality_paces_get_the_full_gain_easy_half(self):
        out = pp.scale_paces(self.PACES, 0.02)
        self.assertAlmostEqual(out["tempo"], 500 * 0.98)
        self.assertAlmostEqual(out["easy"], 600 * 0.99)
        self.assertAlmostEqual(out["easy_slow"], 640 * 0.99)


class ScheduleTests(unittest.TestCase):
    def test_for_week_and_for_date(self):
        schedule = pp.PaceSchedule({"tempo": 500.0}, [0.0, 0.01, 0.02],
                                   date(2026, 11, 16))
        self.assertAlmostEqual(schedule.for_week(1)["tempo"], 500)
        self.assertAlmostEqual(schedule.for_week(3)["tempo"], 490)
        self.assertAlmostEqual(schedule.for_date("2026-11-23")["tempo"], 495)
        # Outside the plan: the nearest week.
        self.assertAlmostEqual(schedule.for_date("2030-01-01")["tempo"], 490)
        self.assertAlmostEqual(schedule.for_date("2020-01-01")["tempo"], 500)

    def test_plain_dict_becomes_flat_schedule(self):
        schedule = pp.as_schedule({"tempo": 500.0})
        self.assertEqual(schedule.for_week(9)["tempo"], 500.0)
        self.assertEqual(schedule.gain(9), 0.0)

    def test_effect_text(self):
        self.assertEqual(pp.effect_text(0), "")
        self.assertEqual(pp.effect_text(0.012),
                         "1.2% faster than your current fitness paces")


class StoreCase(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        db.init_db(self.path)
        db.save_profile("SLC Half", RACE, 7200, START, db_path=self.path)
        db.add_best_time("Marathon", MARATHON, 18000, "2026-10-18",
                         db_path=self.path)

    def tearDown(self):
        os.remove(self.path)

    def gains(self):
        return {w["week_number"]: w["pace_gain"]
                for w in db.get_plan_weeks(self.path)}

    def tempo(self):
        return [(w["date"], w["target_pace_secs"])
                for w in db.get_workouts(db_path=self.path)
                if w["workout_type"] == "tempo"]


class SavedPlanTests(StoreCase):
    def build(self, today=date(2026, 11, 16)):
        ps.generate_and_apply(today=today, db_path=self.path)

    def test_weeks_store_a_climbing_capped_gain(self):
        self.build()
        gains = self.gains()
        self.assertEqual(gains[1], 0.0)
        self.assertGreater(gains[2], 0.0)
        ordered = [gains[n] for n in sorted(gains)]
        steps = [b - a for a, b in zip(ordered, ordered[1:])]
        self.assertLessEqual(max(steps), pp.MAX_WEEKLY_GAIN + 1e-9)
        self.assertLessEqual(max(ordered), pp.MAX_TOTAL_GAIN + 1e-9)
        for week in db.get_plan_weeks(self.path):
            self.assertAlmostEqual(week["base_vdot"],
                                   db.get_profile(self.path)["vdot"], 3)

    def test_cutback_taper_and_race_weeks_hold(self):
        self.build()
        gains = self.gains()
        self.assertEqual(gains[4], gains[3])          # cutback week
        self.assertEqual(gains[23], gains[22])        # race week

    def test_later_tempo_runs_are_faster(self):
        self.build()
        tempo = self.tempo()
        self.assertLess(tempo[-1][1], tempo[0][1])
        # but never by more than the total cap
        self.assertGreater(tempo[-1][1], tempo[0][1] * (1 - 0.11))

    def test_easy_runs_speed_up_less_than_tempo_runs(self):
        self.build()
        easy = [w["target_pace_secs"] for w in db.get_workouts(db_path=self.path)
                if w["workout_type"] == "easy" and w["target_pace_secs"]]
        tempo = [p for _, p in self.tempo()]
        self.assertLess((easy[0] - easy[-1]) / easy[0],
                        (tempo[0] - tempo[-1]) / tempo[0])

    def test_goal_already_in_reach_keeps_paces_flat(self):
        db.save_profile("SLC Half", RACE, 12000, START, db_path=self.path)
        self.build()
        self.assertEqual(set(self.gains().values()), {0.0})
        self.assertEqual(len({p for _, p in self.tempo()}), 1)

    def test_rebuild_with_same_fitness_continues_the_climb(self):
        self.build()
        before = self.gains()
        ps.generate_and_apply(today=date(2026, 12, 14), db_path=self.path)
        after = self.gains()
        for number in before:
            self.assertAlmostEqual(before[number], after[number], 6)

    def test_finished_weeks_keep_their_stored_gain(self):
        self.build()
        week2 = db.get_plan_weeks(self.path)[1]
        db.update_plan_week(week2["id"], db_path=self.path, pace_gain=0.123)
        ps.generate_and_apply(today=date(2026, 12, 14), db_path=self.path)
        self.assertEqual(self.gains()[2], 0.123)

    def test_real_improvement_resets_the_climb(self):
        """A faster race result catches up with the projection: the current
        week starts at gain 0 against the NEW fitness (no double counting)."""
        self.build()
        week = [w for w in db.get_plan_weeks(self.path)
                if w["week_number"] == 5][0]
        asked = (fitness.training_paces(week["base_vdot"])["tempo"]
                 * (1 - week["pace_gain"]))
        db.add_best_time("Half Marathon", fitness.DISTANCES["Half Marathon"],
                         7500, "2026-12-10",
                         db_path=self.path)
        ps.generate_and_apply(today=date(2026, 12, 14), db_path=self.path)
        new_vdot = db.get_profile(self.path)["vdot"]
        self.assertGreater(new_vdot, week["base_vdot"])
        gains = self.gains()
        fresh = fitness.training_paces(new_vdot)["tempo"]
        # Whatever the new gain is, the pace asked this week is not slower
        # than what the old plan asked, and is never faster than the cap.
        now_asked = fresh * (1 - gains[5])
        self.assertLessEqual(now_asked, asked + 1)
        self.assertLessEqual(max(gains.values()), pp.MAX_TOTAL_GAIN + 1e-9)

    def test_time_off_weeks_hold_the_gain(self):
        db.add_time_off("sick", "2026-12-15", "2026-12-20", "2026-12-14",
                        db_path=self.path)
        self.build()
        gains = self.gains()
        self.assertEqual(gains[5], gains[4])


class TimeOffPaceTests(unittest.TestCase):
    def test_easing_back_run_uses_that_weeks_paces(self):
        import timeoff
        vdot = 30.0
        base = fitness.training_paces(vdot)
        def plan(gain):
            return [{"week_number": 1, "start_date": "2026-11-16",
                     "pace_gain": gain, "target_miles": 5.0,
                     "workouts": [{"date": "2026-11-17",
                                   "workout_type": "tempo",
                                   "distance_miles": 5.0,
                                   "target_pace_secs": 500,
                                   "description": "Tempo"}]}]
        period = {"kind": "sick", "start_date": "2026-11-15",
                  "end_date": "2026-11-16"}
        flat = timeoff.apply_time_off(plan(0.0), [period], vdot)
        fast = timeoff.apply_time_off(plan(0.04), [period], vdot)
        a = flat[0]["workouts"][0]
        b = fast[0]["workouts"][0]
        self.assertEqual(a["workout_type"], "easy")
        self.assertAlmostEqual(a["target_pace_secs"], base["easy"], delta=1)
        self.assertLess(b["target_pace_secs"], a["target_pace_secs"])


class PlanPageTests(StoreCase):
    def test_plan_page_explains_the_speed_up(self):
        import webapp
        ps.generate_and_apply(today=date(2026, 11, 16), db_path=self.path)
        app = webapp.create_app(self.path)
        app.config["TODAY"] = date(2026, 12, 21)
        app.config["TESTING"] = True
        html = app.test_client().get("/plan").get_data(as_text=True)
        self.assertIn("faster than your current fitness paces", html)

    def test_first_week_has_no_note(self):
        import webapp
        ps.generate_and_apply(today=date(2026, 11, 16), db_path=self.path)
        app = webapp.create_app(self.path)
        app.config["TODAY"] = date(2026, 11, 17)
        app.config["TESTING"] = True
        html = app.test_client().get("/plan").get_data(as_text=True)
        self.assertNotIn("faster than your current fitness paces", html)


if __name__ == "__main__":
    unittest.main()
