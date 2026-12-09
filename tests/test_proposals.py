"""
Tests for proposals.py: WHEN a plan change is due. Detection is read-only; the
tests for making and reverting the changes are in test_plan_changes.py.

Run with:   python -m unittest tests.test_proposals -v
"""

import os
import tempfile
import unittest
from datetime import date, timedelta

import db
import fitness
import plan_store
import proposals as pr

MARATHON = fitness.DISTANCES["Marathon"]
TEN_K = fitness.DISTANCES["10K"]
PLAN_START = date(2026, 11, 16)


class Base(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        db.init_db(self.path)
        db.save_profile("SLC Half", "2027-04-24", 7200, "2026-11-16",
                        db_path=self.path)
        db.add_best_time("Marathon", MARATHON, 18000, "2026-10-18",
                         db_path=self.path)
        plan_store.generate_and_apply(today=PLAN_START, db_path=self.path)

    def tearDown(self):
        os.remove(self.path)

    def workouts(self):
        return db.get_workouts(db_path=self.path)

    def snapshot(self):
        return [(w["id"], w["date"], w["workout_type"], w["distance_miles"],
                 w["target_pace_secs"], w["is_edited"])
                for w in self.workouts()]

    def found(self, today, trigger=None):
        """The changes that are due on `today` (read-only)."""
        return [c for c in pr.detect(today, self.path)
                if trigger is None or c["trigger_type"] == trigger]

    def log(self, day, kind="easy", miles=3.0, seconds=2000, hr=None,
            workout_id=None):
        return db.add_run_log(day, kind, miles, seconds, avg_hr=hr,
                              workout_id=workout_id, db_path=self.path)

    def first_hard_week_monday(self):
        hard = next(w for w in self.workouts()
                    if w["workout_type"] in ("tempo", "intervals"))
        day = date.fromisoformat(hard["date"])
        return day - timedelta(days=day.weekday()), hard


class FitnessChangeTests(Base):
    def test_nothing_due_when_fitness_has_not_changed(self):
        self.assertEqual(self.found(PLAN_START), [])

    def test_a_faster_result_is_detected_but_changes_nothing(self):
        db.add_best_time("10K", TEN_K, 3300, "2026-12-01", db_path=self.path)
        before = self.snapshot()
        found = self.found(date(2026, 12, 2))
        self.assertEqual(len(found), 1)
        change = found[0]
        self.assertEqual(change["trigger_type"], "new_best_time")
        self.assertIn("raises your fitness score", change["reason"])
        self.assertEqual(change["action"], {"type": "update_paces"})
        self.assertTrue(any("Easy pace" in l for l in change["before_lines"]))
        self.assertEqual(self.snapshot(), before)          # plan untouched

    def test_the_key_names_the_new_fitness(self):
        db.add_best_time("10K", TEN_K, 3300, "2026-12-01", db_path=self.path)
        db.add_best_time("10K", TEN_K, 3100, "2026-12-05", db_path=self.path)
        key = self.found(date(2026, 12, 6))[0]["key"]
        self.assertTrue(key.startswith("fitness:"))

    def test_a_tiny_change_is_ignored(self):
        # 1 second faster marathon: far below the threshold.
        db.add_best_time("Marathon", MARATHON, 17999, "2026-12-01",
                         db_path=self.path)
        self.assertEqual(self.found(date(2026, 12, 2)), [])

    def test_no_plan_means_nothing_is_due(self):
        fd, empty = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            db.init_db(empty)
            db.save_profile("R", "2027-04-24", 7200, "2026-11-16", db_path=empty)
            db.add_best_time("10K", TEN_K, 3300, "2026-12-01", db_path=empty)
            self.assertEqual(pr.detect(date(2026, 12, 2), empty), [])
        finally:
            os.remove(empty)

    def test_a_lower_fitness_estimate_is_also_detected(self):
        profile = {"plan_vdot": 40.0, "vdot": 40.0}
        results = [{"distance_label": "10K", "distance_miles": TEN_K,
                    "time_seconds": 3600, "date": "2026-12-01"}]
        found = pr.detect_fitness_change(profile, results, True)
        self.assertIn("lowers", found["reason"])


class MissedWorkoutTests(Base):
    def test_two_missed_runs_in_the_last_week_ease_the_next_days(self):
        self.log("2026-11-23", "easy", 3.0)          # did one run only
        found = self.found(date(2026, 11, 30), "missed_workouts")
        self.assertEqual(len(found), 1)
        change = found[0]
        self.assertEqual(change["key"], "missed:2")
        self.assertIn("missed 3 planned runs", change["reason"])
        # Week 3's Saturday long run (5.5 mi) is trimmed.
        self.assertEqual(change["action"]["changes"][0]["fields"]
                         ["distance_miles"], 5.0)

    def test_one_missed_run_is_not_enough(self):
        for day, miles in (("2026-11-23", 3.0), ("2026-11-25", 2.5),
                           ("2026-11-27", 2.5)):
            self.log(day, "easy", miles)                # skipped only the long run
        self.assertEqual(self.found(date(2026, 11, 30)), [])

    def test_no_logs_at_all_means_the_app_is_not_in_use_yet(self):
        self.assertEqual(self.found(date(2026, 11, 30)), [])

    def test_days_marked_as_time_off_are_not_missed_runs(self):
        self.log("2026-11-23", "easy", 3.0)          # one run of four
        db.add_time_off("sick", "2026-11-25", "2026-11-29", "2026-11-25",
                        db_path=self.path)
        self.assertEqual(self.found(date(2026, 11, 30), "missed_workouts"), [])

    def test_old_weeks_are_not_reacted_to(self):
        self.log("2026-11-16", "easy", 2.5)
        self.assertEqual(self.found(date(2026, 12, 20)), [])

    def test_hard_sessions_become_easy_runs(self):
        monday, hard = self.first_hard_week_monday()
        self.log((monday - timedelta(days=7)).isoformat(), "easy", 3.0)
        change = self.found(monday, "missed_workouts")[0]
        edit = next(c for c in change["action"]["changes"]
                    if c["workout_id"] == hard["id"])
        self.assertEqual(edit["fields"]["workout_type"], "easy")
        self.assertGreater(edit["fields"]["target_pace_secs"],
                           hard["target_pace_secs"])

    def test_days_you_already_changed_are_never_touched(self):
        monday, hard = self.first_hard_week_monday()
        self.log((monday - timedelta(days=7)).isoformat(), "easy", 3.0)
        db.update_workout(hard["id"], description="my own tempo",
                          db_path=self.path)
        change = self.found(monday, "missed_workouts")[0]
        self.assertNotIn(hard["id"],
                         [c["workout_id"] for c in change["action"]["changes"]])


class HighHeartRateTests(Base):
    def add_easy_runs(self, start, hrs, seconds=2100):
        day = date.fromisoformat(start)
        for i, hr in enumerate(hrs):
            self.log((day + timedelta(days=2 * i)).isoformat(), "easy", 3.0,
                     seconds, hr)

    def test_a_clear_rise_at_the_same_pace_is_flagged(self):
        monday, hard = self.first_hard_week_monday()
        base = monday - timedelta(days=24)
        self.add_easy_runs(base.isoformat(), [140, 142, 141, 140, 143, 141,
                                              152, 153, 154])
        found = self.found(monday, "high_hr")
        self.assertEqual(len(found), 1)
        self.assertIn("bpm higher", found[0]["reason"])
        self.assertIn(hard["id"], [c["workout_id"]
                                   for c in found[0]["action"]["changes"]])

    def test_a_rise_on_hot_days_is_not_flagged(self):
        """Heat raises heart rate on its own, so hot runs say nothing."""
        monday, _ = self.first_hard_week_monday()
        base = monday - timedelta(days=24)
        self.add_easy_runs(base.isoformat(), [140, 142, 141, 140, 143, 141,
                                              152, 153, 154])
        for run in db.get_run_logs(db_path=self.path):
            if run["avg_hr"] >= 150:
                db.update_run_log(run["id"], db_path=self.path, temp_f=88)
        self.assertEqual(self.found(monday, "high_hr"), [])

    def test_a_rise_explained_by_running_faster_is_not_flagged(self):
        logs = []
        for i, (hr, secs) in enumerate([(140, 2100)] * 6 + [(152, 1800)] * 3):
            logs.append({"id": i, "workout_type": "easy", "avg_hr": hr,
                         "distance_miles": 3.0, "duration_seconds": secs,
                         "date": f"2026-12-{i + 1:02d}"})
        self.assertIsNone(pr.detect_high_hr(logs, [], set(), 650,
                                            date(2026, 12, 12)))

    def test_not_enough_history_is_not_flagged(self):
        logs = [{"id": i, "workout_type": "easy", "avg_hr": 150,
                 "distance_miles": 3.0, "duration_seconds": 2100,
                 "date": f"2026-12-{i + 1:02d}"} for i in range(5)]
        self.assertIsNone(pr.detect_high_hr(logs, [], set(), 650,
                                            date(2026, 12, 8)))

    def test_small_rise_is_not_flagged(self):
        logs = [{"id": i, "workout_type": "easy",
                 "avg_hr": 140 if i < 6 else 145,
                 "distance_miles": 3.0, "duration_seconds": 2100,
                 "date": f"2026-12-{i + 1:02d}"} for i in range(9)]
        workouts = [{"id": 1, "date": "2026-12-12", "workout_type": "tempo",
                     "distance_miles": 4.0}]
        self.assertIsNone(pr.detect_high_hr(logs, workouts, set(), 650,
                                            date(2026, 12, 11)))


class SafetyTests(Base):
    def test_detection_never_changes_the_plan(self):
        before = self.snapshot()
        self.log("2026-11-23", "easy", 3.0)
        db.add_best_time("10K", TEN_K, 3300, "2026-12-01", db_path=self.path)
        pr.detect(date(2026, 11, 30), self.path)
        pr.detect(date(2026, 12, 2), self.path)
        self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
