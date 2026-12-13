"""
Tests for the weekly-score plan change: when two weeks of scores are outside
the limits the plan is rebuilt (paces about 3% faster or slower) or eased, it
can be reverted, and it does not fight the fitness-based change.

Run with:   python -m unittest tests.test_score_trigger -v
"""

import os
import tempfile
import unittest
from datetime import date, timedelta

import db
import fitness
import plan_changes as pc
import plan_store
import proposals
import runlog
import scoring

MARATHON = fitness.DISTANCES["Marathon"]
TEN_K = fitness.DISTANCES["10K"]
WEEK1 = date(2026, 11, 16)
WEEK2 = date(2026, 11, 23)
WEEK3 = date(2026, 11, 30)
AFTER_WEEK2 = date(2026, 11, 30)      # the Monday after week 2 ended
AFTER_WEEK3 = date(2026, 12, 7)


class Base(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        db.init_db(self.path)
        db.save_profile("SLC Half", "2027-04-24", 7200, "2026-11-16",
                        db_path=self.path)
        db.add_best_time("Marathon", MARATHON, 18000, "2026-10-18",
                         db_path=self.path)
        plan_store.generate_and_apply(today=WEEK1, db_path=self.path)

    def tearDown(self):
        os.remove(self.path)

    def do_week(self, monday, miles=1.0, pace=1.0, only=None):
        """Log every planned run of the week: `miles` times the planned miles
        at `pace` times the planned pace (pace 0.9 is 10% faster). `only`
        limits it to that many runs (the rest are missed)."""
        week = db.get_workouts(monday.isoformat(),
                               (monday + timedelta(days=6)).isoformat(),
                               db_path=self.path)
        runs = [w for w in week if w["workout_type"] in runlog.RUN_TYPES
                and w["distance_miles"]]
        for w in runs[:only]:
            ran = w["distance_miles"] * miles
            seconds = int(round(ran * w["target_pace_secs"] * pace))
            db.add_run_log(w["date"], w["workout_type"], ran, seconds,
                           workout_id=w["id"], db_path=self.path)

    def found(self, today):
        return [c for c in proposals.detect(today, self.path)
                if c["trigger_type"] == "score_streak"]

    def profile(self):
        return db.get_profile(self.path)

    def easy_paces(self, start="2026-12-14"):
        return {w["date"]: w["target_pace_secs"]
                for w in db.get_workouts(db_path=self.path)
                if w["date"] >= start and w["workout_type"] == "easy"}

    def two_fast_weeks(self):
        # 160% of the miles, 10% faster: scores 160 and 110, average 135
        self.do_week(WEEK1, 1.6, 0.9)
        self.do_week(WEEK2, 1.6, 0.9)


class TriggerTests(Base):
    def test_two_fast_high_weeks_speed_the_paces_up(self):
        self.two_fast_weeks()
        found = self.found(AFTER_WEEK2)
        self.assertEqual(len(found), 1)
        change = found[0]
        self.assertEqual(change["key"], "score:2")
        self.assertEqual(change["action"]["type"], "nudge_paces")
        self.assertGreater(change["action"]["offset"], 0)
        self.assertIn("faster", change["reason"])
        self.assertIn("135", change["reason"])

    def test_two_slow_low_weeks_slow_the_paces_down(self):
        # right miles, 70% slower: distance 100, pace 30, average 65
        self.do_week(WEEK1, 1.0, 1.7)
        self.do_week(WEEK2, 1.0, 1.7)
        found = self.found(AFTER_WEEK2)
        self.assertEqual(len(found), 1)
        self.assertLess(found[0]["action"]["offset"], 0)
        self.assertIn("slower", found[0]["reason"])

    def test_high_only_because_of_extra_miles_changes_nothing(self):
        self.do_week(WEEK1, 1.7, 1.0)
        self.do_week(WEEK2, 1.7, 1.0)
        self.assertEqual(self.found(AFTER_WEEK2), [])

    def test_two_weeks_inside_the_limits_change_nothing(self):
        self.do_week(WEEK1, 1.2, 0.95)
        self.do_week(WEEK2, 1.0, 1.0)
        self.assertEqual(self.found(AFTER_WEEK2), [])

    def test_a_slack_week_then_a_big_week_is_fine(self):
        self.do_week(WEEK1, 0.4, 1.0)      # 70
        self.do_week(WEEK2, 1.9, 1.0)      # 145
        self.assertEqual(self.found(AFTER_WEEK2), [])

    def test_short_runs_ease_the_next_week(self):
        # every run done, but at 40% of the miles: distance 40, pace 100 = 70
        self.do_week(WEEK1, 0.4, 1.0)
        self.do_week(WEEK2, 0.4, 1.0)
        found = self.found(AFTER_WEEK2)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["action"]["type"], "edit_workouts")
        self.assertIn("eased", found[0]["reason"])

    def test_missed_runs_are_left_to_the_missed_workouts_change(self):
        self.do_week(WEEK1, 1.0, 1.0, only=1)
        self.do_week(WEEK2, 1.0, 1.0, only=1)
        found = proposals.detect(AFTER_WEEK2, self.path)
        kinds = [c["trigger_type"] for c in found]
        self.assertIn("missed_workouts", kinds)
        self.assertNotIn("score_streak", kinds)

    def test_nothing_before_you_started_logging(self):
        self.do_week(WEEK2, 1.6, 0.9)          # week 1 has no logs at all
        db.add_run_log("2026-11-23", "easy", 3.0, 2000, db_path=self.path)
        self.assertEqual(self.found(AFTER_WEEK2), [])

    def test_only_looks_in_the_week_after(self):
        self.two_fast_weeks()
        self.assertEqual(self.found(date(2026, 12, 7)), [])
        self.assertEqual(len(self.found(date(2026, 11, 30))), 1)

    def test_time_off_days_are_not_held_against_you(self):
        self.do_week(WEEK1, 1.0, 1.0)
        # skip two of week 2's runs but say you were sick those days
        week = db.get_workouts("2026-11-23", "2026-11-29", db_path=self.path)
        runs = [w for w in week if w["workout_type"] in runlog.RUN_TYPES
                and w["distance_miles"]]
        for w in runs[2:]:
            db.add_time_off("sick", w["date"], w["date"], "2026-11-23",
                            db_path=self.path)
        for w in runs[:2]:
            db.add_run_log(w["date"], w["workout_type"], w["distance_miles"],
                           int(w["distance_miles"] * w["target_pace_secs"]),
                           workout_id=w["id"], db_path=self.path)
        self.assertEqual(proposals.detect(AFTER_WEEK2, self.path), [])


class ApplyTests(Base):
    def test_the_rebuild_makes_future_paces_about_three_percent_faster(self):
        before = self.easy_paces()
        self.two_fast_weeks()
        self.assertEqual(pc.apply_automatic_changes(AFTER_WEEK2, self.path), 1)
        after = self.easy_paces()
        self.assertEqual(before.keys(), after.keys())
        for day in before:
            self.assertAlmostEqual(after[day] / before[day], 0.97, delta=0.01,
                                   msg=day)
        change = db.get_plan_changes(self.path)[0]
        self.assertEqual(change["trigger_type"], "score_streak")
        self.assertEqual(change["status"], "applied")
        self.assertTrue(change["can_revert"])

    def test_slower_is_about_three_percent_slower(self):
        before = self.easy_paces()
        self.do_week(WEEK1, 1.0, 1.7)
        self.do_week(WEEK2, 1.0, 1.7)
        pc.apply_automatic_changes(AFTER_WEEK2, self.path)
        for day, pace in self.easy_paces().items():
            self.assertAlmostEqual(pace / before[day], 1.03, delta=0.01)

    def test_the_offset_is_saved_and_the_fitness_trigger_stays_quiet(self):
        self.two_fast_weeks()
        pc.apply_automatic_changes(AFTER_WEEK2, self.path)
        profile = self.profile()
        self.assertGreater(profile["score_offset"], 0)
        self.assertAlmostEqual(profile["plan_vdot"] - profile["score_offset"],
                               profile["vdot"], places=6)
        kinds = [c["trigger_type"] for c in proposals.detect(AFTER_WEEK2,
                                                             self.path)]
        self.assertNotIn("new_best_time", kinds)

    def test_it_is_made_once_for_the_same_weeks(self):
        self.two_fast_weeks()
        self.assertEqual(pc.apply_automatic_changes(AFTER_WEEK2, self.path), 1)
        self.assertEqual(pc.apply_automatic_changes(AFTER_WEEK2, self.path), 0)

    def test_a_score_that_stays_high_brings_another_step_next_week(self):
        self.two_fast_weeks()
        pc.apply_automatic_changes(AFTER_WEEK2, self.path)
        first = self.profile()["score_offset"]
        self.do_week(WEEK3, 1.6, 0.9)      # week 3 is planned with the new paces
        self.assertEqual(pc.apply_automatic_changes(AFTER_WEEK3, self.path), 1)
        self.assertGreater(self.profile()["score_offset"], first * 1.9)

    def test_revert_puts_back_the_paces_and_the_offset(self):
        before = self.easy_paces()
        vdot = self.profile()["plan_vdot"]
        self.two_fast_weeks()
        pc.apply_automatic_changes(AFTER_WEEK2, self.path)
        change = db.get_plan_changes(self.path)[0]
        pc.revert(change["id"], self.path)
        self.assertEqual(self.easy_paces(), before)
        self.assertAlmostEqual(self.profile()["plan_vdot"], vdot)
        self.assertFalse(self.profile()["score_offset"])
        # and it is not made again for those weeks
        self.assertEqual(pc.apply_automatic_changes(AFTER_WEEK2, self.path), 0)

    def test_easing_edits_the_next_days_and_logs_it(self):
        self.do_week(WEEK1, 0.4, 1.0)
        self.do_week(WEEK2, 0.4, 1.0)
        long_before = {w["date"]: w["distance_miles"]
                       for w in db.get_workouts(db_path=self.path)
                       if w["workout_type"] == "long"}
        self.assertEqual(pc.apply_automatic_changes(AFTER_WEEK2, self.path), 1)
        long_after = {w["date"]: w["distance_miles"]
                      for w in db.get_workouts(db_path=self.path)
                      if w["workout_type"] == "long"}
        self.assertLess(long_after["2026-12-05"], long_before["2026-12-05"])
        self.assertEqual(db.get_plan_changes(self.path)[0]["trigger_type"],
                         "score_streak")


class FitnessInteractionTests(Base):
    def faster_10k(self, when="2026-11-29"):
        db.add_best_time("10K", TEN_K, 3300, when, db_path=self.path)

    def test_new_real_fitness_takes_over_from_the_score_step(self):
        self.two_fast_weeks()
        pc.apply_automatic_changes(AFTER_WEEK2, self.path)
        self.assertGreater(self.profile()["score_offset"], 0)
        self.faster_10k("2026-12-05")
        pc.apply_automatic_changes(AFTER_WEEK3, self.path)
        profile = self.profile()
        self.assertEqual(profile["score_offset"], 0)
        self.assertAlmostEqual(profile["plan_vdot"], profile["vdot"])

    def test_a_fitness_rebuild_and_a_score_step_are_not_stacked(self):
        self.two_fast_weeks()
        self.faster_10k()
        kinds = [c["trigger_type"] for c in proposals.detect(AFTER_WEEK2,
                                                             self.path)]
        self.assertIn("new_best_time", kinds)
        self.assertNotIn("score_streak", kinds)
        self.assertEqual(pc.apply_automatic_changes(AFTER_WEEK2, self.path), 1)
        self.assertEqual(pc.apply_automatic_changes(AFTER_WEEK2, self.path), 0)

    def test_an_unrelated_rebuild_keeps_the_score_step(self):
        self.two_fast_weeks()
        pc.apply_automatic_changes(AFTER_WEEK2, self.path)
        offset = self.profile()["score_offset"]
        plan_store.generate_and_apply(today=date(2026, 12, 1),
                                      db_path=self.path)
        self.assertAlmostEqual(self.profile()["score_offset"], offset)


if __name__ == "__main__":
    unittest.main()
