"""Tests for raceday.py, reminders.py and backup.py."""

import csv
import os
import sqlite3
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

import backup
import db
import raceday
import reminders


def fuel_log(rate, gi="none", **extra):
    row = {"run_date": "2027-03-20", "carbs_per_hour_g": rate, "gi_rating": gi,
           "carbs_per_gel_g": 25, "drink_carbs_g": None, "fluids_oz": None,
           "used_electrolytes": 1, "first_fuel_minute": 40,
           "change_note": None, "run_duration_seconds": 6000,
           "run_type": "long"}
    row.update(extra)
    return row


class ParsingTests(unittest.TestCase):
    def test_start_times(self):
        for text, expected in (("7:00", "07:00"), ("07:00", "07:00"),
                               ("7:00 AM", "07:00"), ("7am", "07:00"),
                               ("7:30 a.m.", "07:30"), ("1:15 PM", "13:15"),
                               ("  6:45am ", "06:45")):
            self.assertEqual(raceday.parse_start_time(text), expected, text)

    def test_bad_start_times(self):
        for text in ("", "soon", "25:00", "7:75"):
            with self.assertRaises(ValueError):
                raceday.parse_start_time(text)

    def test_temperature(self):
        self.assertEqual(raceday.parse_temperature("35"), 35.0)
        self.assertEqual(raceday.parse_temperature("35 F"), 35.0)
        self.assertEqual(raceday.parse_temperature("35°F"), 35.0)
        for text in ("", "cold", "500", "-100"):
            with self.assertRaises(ValueError):
                raceday.parse_temperature(text)

    def test_clock_text(self):
        self.assertEqual(raceday.clock_text("07:00", 40), "7:40 AM")
        self.assertEqual(raceday.clock_text("07:00", -180), "4:00 AM")
        self.assertEqual(raceday.clock_text("11:30", 45), "12:15 PM")


class RaceDayPlanTests(unittest.TestCase):
    def test_starting_plan_for_a_two_hour_goal(self):
        plan = raceday.race_day_plan(7200, [])
        self.assertEqual(plan["finish_clock"], "9:00 AM")
        self.assertEqual([g["minute"] for g in plan["gels"]], [40, 70, 105])
        self.assertEqual([g["clock"] for g in plan["gels"]],
                         ["7:40 AM", "8:10 AM", "8:45 AM"])
        self.assertAlmostEqual(plan["gels"][0]["mile"], 4.4)
        self.assertIn("starting rules", plan["based_on"])

    def test_cold_cuts_fluids_and_adds_tips(self):
        cold = raceday.race_day_plan(7200, [], temp_f=35)
        mild = raceday.race_day_plan(7200, [], temp_f=60)
        self.assertLess(cold["fluids_total_oz"], mild["fluids_total_oz"])
        self.assertIn("because it will be cold", cold["fluids_note"])
        self.assertTrue(any("gloves" in t for t in cold["tips"]))
        self.assertFalse(any("gloves" in t for t in mild["tips"]))

    def test_plan_follows_the_fueling_logs(self):
        clean = raceday.race_day_plan(7200, [fuel_log(35), fuel_log(35)])
        trouble = raceday.race_day_plan(7200, [fuel_log(50, "severe")])
        self.assertLess(trouble["rec"]["target_carbs_per_hour"],
                        clean["rec"]["target_carbs_per_hour"])
        self.assertIn("fueled run", clean["based_on"])

    def test_notes_and_start_time_flow_through(self):
        plan = raceday.race_day_plan(
            7200, [fuel_log(35, change_note="go earlier")], start="08:30")
        self.assertTrue(any("go earlier" in t for t in plan["tips"]))
        self.assertEqual(plan["before"][0][0], "5:30 AM")

    def test_plan_text_has_every_section(self):
        text = raceday.plan_text(raceday.race_day_plan(7200, []))
        for piece in ("BEFORE THE START", "DURING THE RACE", "WHERE THIS",
                      "TIPS", "Gel (25 g carbs)", "9:09/mi",
                      "not medical advice"):
            self.assertIn(piece, text)

    def test_drink_only_plan_has_no_gels(self):
        plan = raceday.race_day_plan(7200, [fuel_log(40, drink_carbs_g=120)])
        self.assertEqual(plan["gels"], [])
        self.assertIn("Sports drink", raceday.plan_text(plan))


class ReminderTests(unittest.TestCase):
    RACE = date(2027, 4, 24)

    def days_before(self, n):
        return reminders.headline(date.fromordinal(self.RACE.toordinal() - n),
                                  self.RACE)

    def test_stages(self):
        self.assertIn("Race is tomorrow", self.days_before(1))
        self.assertIn("Race day", self.days_before(0))
        self.assertIn("Race week", self.days_before(5))
        self.assertIn("Taper", self.days_before(10))
        self.assertIn("Peak training", self.days_before(17))
        self.assertIn("Keep runs short", self.days_before(3))

    def test_no_gaps_in_the_last_four_weeks(self):
        for n in range(0, 29):
            self.assertTrue(self.days_before(n), n)

    def test_quiet_when_far_away_and_recovery_after(self):
        self.assertEqual(self.days_before(60), "")
        self.assertIn("Recovery", self.days_before(-2))
        self.assertEqual(self.days_before(-30), "")

    def test_checklist_is_a_copy(self):
        items = reminders.checklist()
        items.append("x")
        self.assertNotIn("x", reminders.checklist())


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = Path(self.dir.name)
        self.db = str(self.root / "trainer.db")
        db.init_db(self.db)
        db.save_profile("SLC Half", "2027-04-24", 7200, "2026-11-16",
                        db_path=self.db)
        db.add_run_log("2026-11-20", "easy", 3.0, 2000, db_path=self.db)

    def tearDown(self):
        self.dir.cleanup()

    def test_backup_is_a_real_copy(self):
        path = backup.backup_database(self.db, self.root / "b",
                                      datetime(2026, 12, 1, 8, 0, 0))
        self.assertEqual(path.name, "half_marathon_backup_20261201_080000.db")
        self.assertEqual(len(db.get_run_logs(db_path=str(path))), 1)

    def test_auto_backup_once_per_day_and_prunes(self):
        folder = self.root / "b"
        first = backup.auto_backup(self.db, folder, date(2026, 12, 1), keep=2)
        self.assertIsNotNone(first)
        self.assertIsNone(backup.auto_backup(self.db, folder,
                                             date(2026, 12, 1), keep=2))
        for day in (2, 3, 4):
            # make older-looking and newer-looking names
            backup.backup_database(self.db, folder,
                                   datetime(2026, 12, day, 9, 0, 0))
        self.assertEqual(backup.prune_backups(folder, keep=2), 2)
        names = [p.name for p in backup.list_backups(folder)]
        self.assertEqual(len(names), 2)
        self.assertEqual(names[0][21:29], "20261204")       # newest first

    def test_auto_backup_with_no_database(self):
        self.assertIsNone(backup.auto_backup(str(self.root / "none.db"),
                                             self.root / "b"))

    def test_export_csv(self):
        folder, counts = backup.export_csv(self.db, self.root / "x",
                                           datetime(2026, 12, 1, 8, 0, 0))
        self.assertEqual(counts["run_logs"], 1)
        with open(folder / "run_logs.csv", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(rows[0]["distance_miles"], "3.0")
        self.assertEqual(rows[0]["workout_type"], "easy")

    def test_check_database(self):
        self.assertEqual(backup.check_database(self.db), (True, "ok"))
        junk = self.root / "junk.db"
        junk.write_text("this is not a database at all, just some text " * 20)
        self.assertFalse(backup.check_database(str(junk))[0])
        other = self.root / "other.db"
        conn = sqlite3.connect(other)
        conn.execute("CREATE TABLE t (x)")
        conn.commit()
        conn.close()
        ok, message = backup.check_database(str(other))
        self.assertFalse(ok)
        self.assertIn("isn't a Run Planner", message)

    def test_restore_puts_data_back_and_saves_a_safety_copy(self):
        folder = self.root / "b"
        good = backup.backup_database(self.db, folder,
                                      datetime(2026, 12, 1, 8, 0, 0))
        db.add_run_log("2026-11-21", "long", 5.0, 3500, db_path=self.db)
        self.assertEqual(len(db.get_run_logs(db_path=self.db)), 2)

        safety = backup.restore_database(str(good), self.db, folder)
        self.assertEqual(len(db.get_run_logs(db_path=self.db)), 1)
        self.assertEqual(len(db.get_run_logs(db_path=str(safety))), 2)

    def test_restore_refuses_a_bad_file_and_changes_nothing(self):
        junk = self.root / "junk.db"
        junk.write_text("nope " * 100)
        with self.assertRaises(ValueError):
            backup.restore_database(str(junk), self.db, self.root / "b")
        self.assertEqual(len(db.get_run_logs(db_path=self.db)), 1)


if __name__ == "__main__":
    unittest.main()
