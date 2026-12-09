"""
Tests for runlog.py (validation of logged workouts and weekly totals).

Run from the project folder with:   python -m unittest tests.test_runlog -v
"""

import os
import tempfile
import unittest
from datetime import date

import db
import runlog

TODAY = date(2026, 11, 18)     # a Wednesday


def entry(**overrides):
    """A valid set of form values; tests change one field at a time."""
    values = dict(date_text="2026-11-17", workout_type="easy",
                  distance_text="3.1", time_text="35:00",
                  hr_text="150", notes_text="Felt good", today=TODAY)
    values.update(overrides)
    return values


class ValidationTests(unittest.TestCase):
    def test_valid_entry_is_cleaned(self):
        result = runlog.validate_run_entry(**entry())
        self.assertEqual(result, {
            "date": "2026-11-17", "workout_type": "easy",
            "distance_miles": 3.1, "duration_seconds": 2100,
            "avg_hr": 150, "notes": "Felt good", "temp_f": None})

    def test_today_is_allowed_future_is_not(self):
        runlog.validate_run_entry(**entry(date_text="2026-11-18"))
        with self.assertRaises(ValueError):
            runlog.validate_run_entry(**entry(date_text="2026-11-19"))

    def test_bad_date(self):
        for bad in ["", "11/17/2026", "yesterday"]:
            with self.subTest(text=bad):
                with self.assertRaises(ValueError):
                    runlog.validate_run_entry(**entry(date_text=bad))

    def test_unknown_workout_type(self):
        with self.assertRaises(ValueError):
            runlog.validate_run_entry(**entry(workout_type="nap"))

    def test_distance_rules_for_running(self):
        for bad in ["", "abc", "0", "-2", "150"]:
            with self.subTest(text=bad):
                with self.assertRaises(ValueError):
                    runlog.validate_run_entry(**entry(distance_text=bad))

    def test_distance_optional_for_cross_training_and_strength(self):
        for kind in ("cross", "strength"):
            result = runlog.validate_run_entry(
                **entry(workout_type=kind, distance_text="", time_text="45:00"))
            self.assertEqual(result["distance_miles"], 0.0)
            self.assertEqual(result["duration_seconds"], 2700)

    def test_time_must_be_valid(self):
        for bad in ["", "abc", "35", "0:00"]:
            with self.subTest(text=bad):
                with self.assertRaises(ValueError):
                    runlog.validate_run_entry(**entry(time_text=bad))

    def test_unrealistic_pace_is_caught(self):
        with self.assertRaises(ValueError):       # 3.1 miles in 5 minutes
            runlog.validate_run_entry(**entry(time_text="5:00"))
        with self.assertRaises(ValueError):       # 3.1 miles in 3 hours
            runlog.validate_run_entry(**entry(time_text="3:00:00"))

    def test_heart_rate_optional_and_ranged(self):
        self.assertIsNone(
            runlog.validate_run_entry(**entry(hr_text=""))["avg_hr"])
        for bad in ["abc", "12.5", "20", "300"]:
            with self.subTest(text=bad):
                with self.assertRaises(ValueError):
                    runlog.validate_run_entry(**entry(hr_text=bad))

    def test_blank_notes_become_none(self):
        self.assertIsNone(
            runlog.validate_run_entry(**entry(notes_text="   "))["notes"])


class PaceTextTests(unittest.TestCase):
    def test_pace_text(self):
        self.assertEqual(runlog.pace_text(3.1, 2100), "11:17")
        self.assertEqual(runlog.pace_text(0, 2700), "\u2014")
        self.assertEqual(runlog.pace_text(None, 2700), "\u2014")


class MatchingTests(unittest.TestCase):
    def workout(self, kind="tempo", miles=2.5, day="2026-11-17", wid=1):
        return {"id": wid, "date": day, "workout_type": kind,
                "distance_miles": miles}

    def log(self, kind="tempo", miles=2.5, day="2026-11-17", lid=1):
        return {"id": lid, "date": day, "workout_type": kind,
                "distance_miles": miles}

    def test_a_planned_run_day_accepts_any_kind_of_run(self):
        for kind in ("easy", "long", "tempo", "intervals", "race"):
            self.assertTrue(runlog.fits_workout(self.workout("tempo"),
                                                self.log(kind)))

    def test_cross_and_strength_days_accept_any_workout(self):
        for planned in ("strength", "cross"):
            for done in ("strength", "cross", "easy"):
                self.assertTrue(runlog.fits_workout(
                    self.workout(planned, None), self.log(done)), (planned, done))
        # ...but a planned run is only done by a run
        self.assertFalse(runlog.fits_workout(self.workout("easy"),
                                             self.log("strength")))
        self.assertFalse(runlog.fits_workout(self.workout("easy"),
                                             self.log("cross")))

    def test_rest_days_and_other_dates_never_match(self):
        self.assertFalse(runlog.fits_workout(self.workout("rest", None),
                                             self.log("easy")))
        self.assertFalse(runlog.fits_workout(self.workout("easy"),
                                             self.log("easy", day="2026-11-18")))

    def test_closest_is_same_kind_then_nearest_miles(self):
        planned = self.workout("tempo", 2.5)
        logs = [self.log("easy", 2.5, lid=1),      # right distance, wrong kind
                self.log("tempo", 6.0, lid=2),     # right kind, far
                self.log("tempo", 3.0, lid=3)]     # right kind, nearer
        self.assertEqual(runlog.best_log_for_workout(planned, logs)["id"], 3)

    def test_without_a_same_kind_run_the_nearest_miles_wins(self):
        planned = self.workout("tempo", 2.5)
        logs = [self.log("easy", 6.0, lid=1), self.log("long", 2.7, lid=2)]
        self.assertEqual(runlog.best_log_for_workout(planned, logs)["id"], 2)

    def test_none_when_nothing_fits(self):
        self.assertIsNone(runlog.best_log_for_workout(self.workout(), []))
        self.assertIsNone(runlog.best_log_for_workout(
            self.workout(), [self.log(day="2026-11-20")]))


class WeekSummaryTests(unittest.TestCase):
    def test_week_start_is_monday(self):
        self.assertEqual(runlog.week_start(date(2026, 11, 18)),
                         date(2026, 11, 16))
        self.assertEqual(runlog.week_start(date(2026, 11, 22)),   # Sunday
                         date(2026, 11, 16))
        self.assertEqual(runlog.week_start(date(2026, 11, 16)),   # Monday
                         date(2026, 11, 16))

    def test_week_summary_counts_only_this_week(self):
        logs = [
            {"date": "2026-11-15", "distance_miles": 5.0},   # last Sunday
            {"date": "2026-11-16", "distance_miles": 3.0},   # Monday
            {"date": "2026-11-18", "distance_miles": 4.5},   # today
            {"date": "2026-11-22", "distance_miles": 1.0},   # Sunday
            {"date": "2026-11-23", "distance_miles": 9.0},   # next Monday
        ]
        miles, count, monday, sunday = runlog.week_summary(logs, TODAY)
        self.assertEqual((miles, count), (8.5, 3))
        self.assertEqual((monday, sunday),
                         (date(2026, 11, 16), date(2026, 11, 22)))


class DatabaseRoundTripTests(unittest.TestCase):
    """A cleaned entry should go straight into the database."""

    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        db.init_db(self.path)

    def tearDown(self):
        os.remove(self.path)

    def test_validated_entry_saves_and_links_to_plan(self):
        week_id = db.add_plan_week(1, "2026-11-16", "recovery", 12.0,
                                   db_path=self.path)
        planned_id = db.add_workout(week_id, "2026-11-17", "easy", 3.0,
                                    db_path=self.path)
        cleaned = runlog.validate_run_entry(**entry())
        db.add_run_log(**cleaned, db_path=self.path)
        import plan_store
        plan_store.link_logs_to_workouts(self.path)

        saved = db.get_run_logs(db_path=self.path)[0]
        self.assertEqual(saved["workout_id"], planned_id)
        self.assertEqual(saved["duration_seconds"], 2100)

    def test_editing_a_log_can_clear_heart_rate(self):
        cleaned = runlog.validate_run_entry(**entry())
        log_id = db.add_run_log(**cleaned, db_path=self.path)
        db.update_run_log(log_id, avg_hr=None, db_path=self.path)
        self.assertIsNone(db.get_run_logs(db_path=self.path)[0]["avg_hr"])


if __name__ == "__main__":
    unittest.main()
