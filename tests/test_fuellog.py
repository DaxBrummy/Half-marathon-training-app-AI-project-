"""
Tests for fuellog.py (fueling log validation, carbs per hour, saving).

Run from the project folder with:   python -m unittest tests.test_fuellog -v
"""

import os
import tempfile
import unittest

import db
import fuellog as fl

# A 90-minute (5400 s) long run.
RUN = {"id": 1, "date": "2026-12-05", "workout_type": "long",
       "distance_miles": 7.5, "duration_seconds": 5400}


def entry(**overrides):
    """A valid fueling form; tests change one field at a time."""
    values = dict(run=RUN, gels_text="3", gel_carbs_text="25",
                  drink_carbs_text="15", first_fuel_text="30",
                  fluids_text="20", used_electrolytes=True,
                  gi_rating="none", product_text="Maurten",
                  notes_text="Felt strong", change_text="Start earlier")
    values.update(overrides)
    return values


class RunSelectionTests(unittest.TestCase):
    def test_is_fuelable(self):
        long_run = {"workout_type": "long", "duration_seconds": 1800}
        race = {"workout_type": "race", "duration_seconds": 1500}
        slow_easy = {"workout_type": "easy", "duration_seconds": 80 * 60}
        short_easy = {"workout_type": "easy", "duration_seconds": 74 * 60}
        gym = {"workout_type": "strength", "duration_seconds": 90 * 60}
        self.assertTrue(fl.is_fuelable(long_run))
        self.assertTrue(fl.is_fuelable(race))
        self.assertTrue(fl.is_fuelable(slow_easy))       # 75+ minutes
        self.assertFalse(fl.is_fuelable(short_easy))
        self.assertTrue(fl.is_fuelable(gym))             # long enough to fuel

    def test_runs_needing_a_fuel_log(self):
        logs = [
            {"id": 3, "workout_type": "long", "duration_seconds": 5000},
            {"id": 2, "workout_type": "easy", "duration_seconds": 2000},
            {"id": 1, "workout_type": "long", "duration_seconds": 4000},
        ]
        fuel = [{"run_log_id": 1}]
        self.assertEqual([r["id"] for r in fl.runs_needing_fuel_log(logs, fuel)],
                         [3])                       # 2 isn't long, 1 has a log
        self.assertEqual(
            [r["id"] for r in fl.runs_needing_fuel_log(logs, fuel,
                                                       include_run_id=1)],
            [3, 1])                                 # keep it while editing

    def test_run_label(self):
        self.assertEqual(fl.run_label(RUN),
                         "Sat Dec 05 - Long run - 7.5 mi (1:30:00)")


class MathTests(unittest.TestCase):
    def test_carbs_per_hour(self):
        # 3 gels x 25 g + 15 g drink = 90 g in 1.5 h = 60 g/h
        self.assertAlmostEqual(fl.carbs_per_hour(3, 25, 15, 5400), 60.0)
        self.assertEqual(fl.carbs_per_hour(0, None, 0, 3600), 0)
        self.assertAlmostEqual(fl.carbs_per_hour(2, 22, 0, 7200), 22.0)

    def test_gel_interval_text(self):
        self.assertEqual(fl.gel_interval_text(5400, 0, None), "")
        self.assertEqual(fl.gel_interval_text(5400, 1, 30), "1 gel")
        # (90 min - 30 min start) / 3 gels = every 20 min
        self.assertEqual(fl.gel_interval_text(5400, 3, 30),
                         "about 1 gel every 20 min")
        self.assertEqual(fl.gel_interval_text(5400, 3, None),
                         "about 1 gel every 30 min")


class ValidationTests(unittest.TestCase):
    def test_valid_entry(self):
        result = fl.validate_fuel_entry(**entry())
        self.assertEqual(result, {
            "carbs_per_hour_g": 60.0, "gels_taken": 3,
            "first_fuel_minute": 30, "fluids_oz": 20.0,
            "used_electrolytes": True, "gi_rating": "none",
            "notes": "Felt strong", "carbs_per_gel_g": 25.0,
            "drink_carbs_g": 15.0, "product": "Maurten",
            "change_note": "Start earlier"})

    def test_result_fits_the_database_function(self):
        # Every key must be an add_fueling_log argument.
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            db.init_db(path)
            run_id = db.add_run_log("2026-12-05", "long", 7.5, 5400,
                                    db_path=path)
            db.add_fueling_log(run_id, db_path=path,
                               **fl.validate_fuel_entry(**entry()))
            self.assertEqual(db.get_fueling_logs(path)[0]["product"],
                             "Maurten")
        finally:
            os.remove(path)

    def test_blank_numbers_mean_none(self):
        result = fl.validate_fuel_entry(**entry(
            gels_text="", gel_carbs_text="", drink_carbs_text="",
            first_fuel_text="", fluids_text=""))
        self.assertEqual(result["gels_taken"], 0)
        self.assertEqual(result["carbs_per_hour_g"], 0.0)
        self.assertIsNone(result["fluids_oz"])
        self.assertIsNone(result["carbs_per_gel_g"])

    def test_water_only_is_allowed_and_ignores_first_fuel_time(self):
        result = fl.validate_fuel_entry(**entry(
            gels_text="0", drink_carbs_text="0", first_fuel_text="45"))
        self.assertEqual(result["carbs_per_hour_g"], 0.0)
        self.assertIsNone(result["first_fuel_minute"])

    def test_gels_need_a_carb_amount(self):
        with self.assertRaises(ValueError) as caught:
            fl.validate_fuel_entry(**entry(gel_carbs_text=""))
        self.assertIn("carbs in one gel", str(caught.exception))

    def test_carb_amount_ignored_without_gels(self):
        result = fl.validate_fuel_entry(**entry(
            gels_text="0", gel_carbs_text="garbage"))
        self.assertIsNone(result["carbs_per_gel_g"])

    def test_bad_numbers(self):
        for field, bad in [("gels_text", "abc"), ("gels_text", "2.5"),
                           ("gels_text", "-1"), ("gels_text", "50"),
                           ("gel_carbs_text", "abc"),
                           ("gel_carbs_text", "2"),
                           ("gel_carbs_text", "500"),
                           ("drink_carbs_text", "-5"),
                           ("fluids_text", "abc"),
                           ("fluids_text", "999"),
                           ("first_fuel_text", "abc"),
                           ("first_fuel_text", "-3"),
                           ("first_fuel_text", "200")]:   # run is 90 minutes
            with self.subTest(field=field, text=bad):
                with self.assertRaises(ValueError):
                    fl.validate_fuel_entry(**entry(**{field: bad}))

    def test_absurd_carb_rate_is_caught(self):
        with self.assertRaises(ValueError) as caught:
            fl.validate_fuel_entry(**entry(gels_text="10"))   # 250 g in 1.5 h
        self.assertIn("typo", str(caught.exception))

    def test_gi_rating_is_checked(self):
        for bad in ["", "terrible", None]:
            with self.subTest(rating=bad):
                with self.assertRaises(ValueError):
                    fl.validate_fuel_entry(**entry(gi_rating=bad))
        for good in fl.GI_LEVELS:
            fl.validate_fuel_entry(**entry(gi_rating=good))

    def test_text_fields_are_trimmed_and_blank_becomes_none(self):
        result = fl.validate_fuel_entry(**entry(
            product_text="  ", notes_text="", change_text=" hi "))
        self.assertIsNone(result["product"])
        self.assertIsNone(result["notes"])
        self.assertEqual(result["change_note"], "hi")

    def test_first_fuel_at_the_very_end_is_allowed(self):
        self.assertEqual(fl.validate_fuel_entry(
            **entry(first_fuel_text="90"))["first_fuel_minute"], 90)


class PreviewTests(unittest.TestCase):
    def test_preview(self):
        self.assertEqual(fl.preview_text(RUN, "3", "25", "15", "30"),
                         "60 g carbs/hour  -  about 1 gel every 20 min")
        self.assertEqual(fl.preview_text(RUN, "", "", "30", ""),
                         "20 g carbs/hour")

    def test_preview_is_blank_for_bad_input(self):
        for args in [("abc", "25", "0", ""), ("3", "x", "0", ""),
                     ("3", "25", "0", "x"), ("-1", "25", "0", "")]:
            with self.subTest(args=args):
                self.assertEqual(fl.preview_text(RUN, *args), "")


class SummaryTests(unittest.TestCase):
    def logs(self):
        return [{"gi_rating": "none", "carbs_per_hour_g": 30.0},
                {"gi_rating": "mild", "carbs_per_hour_g": 50.0},
                {"gi_rating": "none", "carbs_per_hour_g": None}]

    def test_summarize(self):
        s = fl.summarize(self.logs())
        self.assertEqual(s["count"], 3)
        self.assertEqual(s["avg_carbs"], 40.0)          # None is skipped
        self.assertEqual(s["gi"], {"none": 2, "mild": 1, "severe": 0})

    def test_summary_text(self):
        self.assertEqual(fl.summary_text([]), "No fueling logged yet.")
        self.assertEqual(
            fl.summary_text(self.logs()),
            "3 fueled runs   |   average 40 g/hour   |   stomach: 2 fine, 1 mild")
        self.assertEqual(
            fl.summary_text([{"gi_rating": "severe",
                              "carbs_per_hour_g": None}]),
            "1 fueled run   |   stomach: 1 severe")

    def test_fuel_description(self):
        full = {"gels_taken": 3, "drink_carbs_g": 15.0, "used_electrolytes": 1}
        self.assertEqual(fl.fuel_description(full),
                         "3 gels, drink (15 g), electrolytes")
        self.assertEqual(fl.fuel_description(
            {"gels_taken": 1, "drink_carbs_g": 0, "used_electrolytes": 0}),
            "1 gel")
        self.assertEqual(fl.fuel_description(
            {"gels_taken": 0, "drink_carbs_g": None, "used_electrolytes": 0}),
            "water only")


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        db.init_db(self.path)
        self.run_id = db.add_run_log("2026-12-05", "long", 7.5, 5400,
                                     db_path=self.path)
        self.run = db.get_run_logs(db_path=self.path)[0]

    def tearDown(self):
        os.remove(self.path)

    def cleaned(self, **overrides):
        return fl.validate_fuel_entry(**entry(run=self.run, **overrides))

    def test_save_adds_then_updates(self):
        first = fl.save_fuel_log(self.run_id, self.cleaned(),
                                 db_path=self.path)
        second = fl.save_fuel_log(self.run_id,
                                  self.cleaned(gi_rating="mild"),
                                  db_path=self.path)
        self.assertEqual(first, second)                 # same row, edited
        logs = db.get_fueling_logs(self.path)
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["gi_rating"], "mild")
        self.assertEqual(logs[0]["used_electrolytes"], 1)

    def test_save_for_a_missing_run_raises(self):
        with self.assertRaises(ValueError):
            fl.save_fuel_log(999, self.cleaned(), db_path=self.path)

    def test_fuel_log_for_run(self):
        self.assertIsNone(fl.fuel_log_for_run(self.run_id, self.path))
        fl.save_fuel_log(self.run_id, self.cleaned(), db_path=self.path)
        found = fl.fuel_log_for_run(self.run_id, self.path)
        self.assertEqual(found["run_duration_seconds"], 5400)
        self.assertEqual(found["run_type"], "long")

    def test_once_logged_the_run_leaves_the_picker(self):
        runs = lambda: fl.runs_needing_fuel_log(
            db.get_run_logs(db_path=self.path), db.get_fueling_logs(self.path))
        self.assertEqual([r["id"] for r in runs()], [self.run_id])
        fl.save_fuel_log(self.run_id, self.cleaned(), db_path=self.path)
        self.assertEqual(runs(), [])

    def test_recompute_after_the_run_time_changes(self):
        fl.save_fuel_log(self.run_id, self.cleaned(), db_path=self.path)
        self.assertEqual(fl.fuel_log_for_run(self.run_id, self.path)
                         ["carbs_per_hour_g"], 60.0)
        db.update_run_log(self.run_id, duration_seconds=7200,
                          db_path=self.path)           # now 2 hours
        self.assertEqual(fl.recompute_carbs_for_run(self.run_id, self.path),
                         45.0)                          # 90 g / 2 h
        self.assertEqual(fl.fuel_log_for_run(self.run_id, self.path)
                         ["carbs_per_hour_g"], 45.0)

    def test_recompute_without_a_fuel_log_does_nothing(self):
        self.assertIsNone(fl.recompute_carbs_for_run(self.run_id, self.path))

    def test_deleting_the_run_deletes_its_fueling_log(self):
        fl.save_fuel_log(self.run_id, self.cleaned(), db_path=self.path)
        db.delete_run_log(self.run_id, self.path)
        self.assertEqual(db.get_fueling_logs(self.path), [])


if __name__ == "__main__":
    unittest.main()
