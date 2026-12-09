"""
Tests for planedit.py (editing rules, day status, weekly totals).

Run from the project folder with:   python -m unittest tests.test_planedit -v
"""

import unittest
from datetime import date

import planedit as pe

TODAY = date(2026, 11, 18)       # a Wednesday


def workout(wid, day, kind="easy", miles=3.0):
    return {"id": wid, "date": day, "workout_type": kind,
            "distance_miles": miles}


class ValidateEditTests(unittest.TestCase):
    def test_valid_run_edit(self):
        result = pe.validate_workout_edit("tempo", "5.5", "10:40",
                                          "Hard but controlled")
        self.assertEqual(result, {
            "workout_type": "tempo", "distance_miles": 5.5,
            "target_pace_secs": 640, "description": "Hard but controlled"})

    def test_pace_is_optional(self):
        result = pe.validate_workout_edit("easy", "3", "", "Easy")
        self.assertIsNone(result["target_pace_secs"])

    def test_run_needs_a_distance(self):
        for bad in ["", "abc", "0", "-1", "80"]:
            with self.subTest(text=bad):
                with self.assertRaises(ValueError):
                    pe.validate_workout_edit("easy", bad, "", "x")

    def test_bad_pace(self):
        for bad in ["abc", "2:00", "40:00", "9"]:
            with self.subTest(text=bad):
                with self.assertRaises(ValueError):
                    pe.validate_workout_edit("easy", "3", bad, "x")

    def test_non_run_types_ignore_distance_and_pace(self):
        for kind in ("cross", "strength", "rest"):
            result = pe.validate_workout_edit(kind, "junk", "junk", "Notes")
            self.assertIsNone(result["distance_miles"])
            self.assertIsNone(result["target_pace_secs"])

    def test_unknown_type(self):
        with self.assertRaises(ValueError):
            pe.validate_workout_edit("nap", "3", "", "x")

    def test_blank_description_gets_a_default(self):
        result = pe.validate_workout_edit("long", "8", "", "  ")
        self.assertEqual(result["description"], pe.default_description("long"))

    def test_changing_type_replaces_stale_description(self):
        result = pe.validate_workout_edit(
            "tempo", "4", "", "Easy run, conversational pace.",
            old_type="easy", old_description="Easy run, conversational pace.")
        self.assertEqual(result["description"],
                         pe.default_description("tempo"))

    def test_changing_type_keeps_a_description_you_rewrote(self):
        result = pe.validate_workout_edit(
            "tempo", "4", "", "Tempo on the canal path",
            old_type="easy", old_description="Easy run, conversational pace.")
        self.assertEqual(result["description"], "Tempo on the canal path")

    def test_same_type_keeps_description(self):
        result = pe.validate_workout_edit(
            "easy", "4", "", "Easy run, conversational pace.",
            old_type="easy", old_description="Easy run, conversational pace.")
        self.assertEqual(result["description"],
                         "Easy run, conversational pace.")


class StatusTests(unittest.TestCase):
    def test_statuses(self):
        done_ids = {1}
        cases = [
            (workout(1, "2026-11-16"), "done"),
            (workout(2, "2026-11-17"), "missed"),
            (workout(3, "2026-11-18"), "today"),
            (workout(4, "2026-11-19"), "upcoming"),
            (workout(5, "2026-11-17", "rest", None), "rest"),
            (workout(6, "2026-11-17", "strength", None), "missed"),
        ]
        for w, expected in cases:
            with self.subTest(id=w["id"]):
                self.assertEqual(pe.workout_status(w, done_ids, TODAY),
                                 expected)

    def test_describe_actual(self):
        run = {"distance_miles": 3.1, "duration_seconds": 2100}
        gym = {"distance_miles": 0, "duration_seconds": 2700}
        self.assertEqual(pe.describe_actual(run), "3.10 mi @ 11:17")
        self.assertEqual(pe.describe_actual(gym), "45:00")


class WeekSummaryTests(unittest.TestCase):
    def test_totals(self):
        workouts = [
            workout(1, "2026-11-16", "easy", 3.0),       # done
            workout(2, "2026-11-17", "strength", None),  # missed
            workout(3, "2026-11-18", "tempo", 4.0),      # today
            workout(4, "2026-11-19", "rest", None),
            workout(5, "2026-11-21", "long", 6.0),       # upcoming
        ]
        logs = [
            {"workout_id": 1, "distance_miles": 3.2},
            {"workout_id": None, "distance_miles": 1.0},  # unplanned run
        ]
        summary = pe.week_summary(workouts, logs, TODAY)
        self.assertEqual(summary["planned_miles"], 13.0)
        self.assertAlmostEqual(summary["actual_miles"], 4.2)
        self.assertEqual(summary["workouts_total"], 4)    # rest not counted
        self.assertEqual(summary["workouts_done"], 1)
        self.assertEqual(summary["workouts_missed"], 1)


class WeekChoiceTests(unittest.TestCase):
    WEEKS = [{"week_number": n, "start_date": d, "phase": "base"}
             for n, d in [(1, "2026-11-16"), (2, "2026-11-23"),
                          (3, "2026-11-30")]]

    def test_current_week(self):
        self.assertEqual(pe.week_index_for_today(self.WEEKS,
                                                 date(2026, 11, 18)), 0)
        self.assertEqual(pe.week_index_for_today(self.WEEKS,
                                                 date(2026, 11, 29)), 1)
        self.assertEqual(pe.week_index_for_today(self.WEEKS,
                                                 date(2026, 11, 30)), 2)

    def test_before_and_after_the_plan(self):
        self.assertEqual(pe.week_index_for_today(self.WEEKS,
                                                 date(2026, 10, 1)), 0)
        self.assertEqual(pe.week_index_for_today(self.WEEKS,
                                                 date(2027, 6, 1)), 2)

    def test_week_label(self):
        label = pe.week_label({"week_number": 4, "start_date": "2026-12-07",
                               "phase": "base"})
        self.assertEqual(label, "Dec 7 \u2013 13 \u00b7 base, cutback")
        label = pe.week_label({"week_number": 5, "start_date": "2026-12-14",
                               "phase": "base"})
        self.assertEqual(label, "Dec 14 \u2013 20 \u00b7 base")
        label = pe.week_label({"week_number": 20, "start_date": "2027-03-29",
                               "phase": "peak"})
        self.assertEqual(label, "Mar 29 \u2013 Apr 4 \u00b7 peak")   # no cutback


class WeeklySetupHelperTests(unittest.TestCase):
    def test_parse_week_setup_choice(self):
        self.assertEqual(pe.parse_week_setup_choice("Saturday", "Automatic"),
                         (5, None))
        self.assertEqual(pe.parse_week_setup_choice("Sunday", "5 days"),
                         (6, 5))
        self.assertEqual(pe.parse_week_setup_choice("Monday", "4 days"),
                         (0, 4))

    def test_parse_rejects_blank_or_unknown_choices(self):
        for day, days in [("", "Automatic"), ("Funday", "4 days"),
                          ("Monday", ""), ("Monday", "7 days")]:
            with self.subTest(day=day, days=days):
                with self.assertRaises(ValueError):
                    pe.parse_week_setup_choice(day, days)

    def test_every_label_round_trips(self):
        for index, name in enumerate(pe.DAY_NAMES):
            self.assertEqual(
                pe.parse_week_setup_choice(name, "Automatic")[0], index)
        self.assertEqual([pe.parse_week_setup_choice("Monday", label)[1]
                          for label in pe.RUN_DAYS_LABELS],
                         [None, 4, 5, 6])

    def test_preview_line(self):
        day = {"date": "2026-12-05", "workout_type": "long",
               "distance_miles": 6.0, "kept": False}
        self.assertEqual(pe.preview_line(day),
                         "Sat Dec 05   Long run          6.0 mi")
        kept = dict(day, kept=True)
        self.assertIn("kept", pe.preview_line(kept))
        rest = {"date": "2026-12-06", "workout_type": "rest",
                "distance_miles": None, "kept": False}
        self.assertIn("Rest day", pe.preview_line(rest))

    def test_week_setup_text(self):
        self.assertEqual(
            pe.week_setup_text({"long_run_day": 5, "run_days": 4}),
            "Long run: Sat  |  4 run days")


if __name__ == "__main__":
    unittest.main()
