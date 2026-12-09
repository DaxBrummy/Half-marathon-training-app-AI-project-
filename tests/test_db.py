"""
Tests for db.py.

Each test gets a brand-new temporary database file, so these tests never touch
your real half_marathon.db. Run them from the project folder with:

    python -m unittest tests.test_db -v
"""

import json
import os
import sqlite3
import tempfile
import unittest

import db


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        # Make a temp file, then point every db call at it via db_path.
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        db.init_db(self.path)

    def tearDown(self):
        os.remove(self.path)

    # --- setup ---------------------------------------------------------
    def test_all_seven_tables_exist(self):
        with db.connect(self.path) as conn:
            names = {r["name"] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
        expected = {"profile", "best_times", "plan_weeks", "workouts",
                    "run_logs", "fueling_logs", "proposals"}
        self.assertTrue(expected.issubset(names))

    def test_init_db_twice_keeps_data(self):
        db.add_best_time("5K", 3.107, 1500, "2026-10-01", db_path=self.path)
        db.init_db(self.path)  # simulates relaunching the app
        self.assertEqual(len(db.get_best_times(self.path)), 1)

    # --- profile -------------------------------------------------------
    def test_profile_save_and_replace(self):
        self.assertIsNone(db.get_profile(self.path))
        db.save_profile("SLC Half", "2027-04-24", 7200, "2026-11-16",
                        db_path=self.path)
        db.save_profile("SLC Half", "2027-04-24", 7260, "2026-11-16",
                        db_path=self.path)  # replaces, not duplicates
        profile = db.get_profile(self.path)
        self.assertEqual(profile["goal_time_seconds"], 7260)
        db.update_vdot(38.5, self.path)
        self.assertEqual(db.get_profile(self.path)["vdot"], 38.5)

    # --- best times ----------------------------------------------------
    def test_best_times_roundtrip_and_delete(self):
        marathon_id = db.add_best_time("Marathon", 26.2, 18000, "2026-10-18",
                                       db_path=self.path)
        db.add_best_time("5K", 3.107, 1620, "2026-09-01", db_path=self.path)
        rows = db.get_best_times(self.path)
        self.assertEqual([r["distance_label"] for r in rows],
                         ["Marathon", "5K"])  # newest first
        db.delete_best_time(marathon_id, self.path)
        self.assertEqual(len(db.get_best_times(self.path)), 1)

    # --- plan + workouts -----------------------------------------------
    def _make_week_with_workouts(self):
        week_id = db.add_plan_week(1, "2026-11-16", "recovery", 12.0,
                                   long_run_day=5, run_days=4,
                                   db_path=self.path)
        db.add_workout(week_id, "2026-11-17", "easy", 3.0, 660,
                       db_path=self.path)
        long_id = db.add_workout(week_id, "2026-11-21", "long", 5.0, 690,
                                 db_path=self.path)
        return week_id, long_id

    def test_plan_week_and_workout_roundtrip(self):
        week_id, _ = self._make_week_with_workouts()
        weeks = db.get_plan_weeks(self.path)
        self.assertEqual(weeks[0]["phase"], "recovery")
        workouts = db.get_workouts(db_path=self.path)
        self.assertEqual([w["date"] for w in workouts],
                         ["2026-11-17", "2026-11-21"])

    def test_get_workouts_date_range(self):
        self._make_week_with_workouts()
        only_long = db.get_workouts("2026-11-20", "2026-11-22", self.path)
        self.assertEqual(len(only_long), 1)
        self.assertEqual(only_long[0]["workout_type"], "long")

    def test_editing_workout_sets_edited_flag(self):
        _, long_id = self._make_week_with_workouts()
        db.update_workout(long_id, distance_miles=6.0, db_path=self.path)
        w = [x for x in db.get_workouts(db_path=self.path)
             if x["id"] == long_id][0]
        self.assertEqual(w["distance_miles"], 6.0)
        self.assertEqual(w["is_edited"], 1)

    def test_update_rejects_unknown_column(self):
        _, long_id = self._make_week_with_workouts()
        with self.assertRaises(ValueError):
            db.update_workout(long_id, bogus_column=1, db_path=self.path)

    def test_duplicate_week_number_is_rejected(self):
        db.add_plan_week(1, "2026-11-16", "recovery", 12.0, db_path=self.path)
        with self.assertRaises(sqlite3.IntegrityError):
            db.add_plan_week(1, "2026-11-23", "recovery", 13.0,
                             db_path=self.path)

    def test_clear_plan_removes_workouts_too(self):
        self._make_week_with_workouts()
        db.clear_plan(self.path)
        self.assertEqual(db.get_plan_weeks(self.path), [])
        self.assertEqual(db.get_workouts(db_path=self.path), [])

    # --- run logs + fueling --------------------------------------------
    def test_run_log_roundtrip(self):
        db.add_run_log("2026-11-17", "easy", 3.1, 1950, avg_hr=145,
                       notes="Felt good", db_path=self.path)
        logs = db.get_run_logs(db_path=self.path)
        self.assertEqual(logs[0]["avg_hr"], 145)
        self.assertEqual(logs[0]["notes"], "Felt good")

    def test_run_log_can_link_to_planned_workout(self):
        _, long_id = self._make_week_with_workouts()
        run_id = db.add_run_log("2026-11-21", "long", 5.0, 3500,
                                workout_id=long_id, db_path=self.path)
        self.assertEqual(db.get_run_logs(db_path=self.path)[0]["workout_id"],
                         long_id)
        self.assertIsNotNone(run_id)

    def test_fueling_log_roundtrip_and_cascade(self):
        run_id = db.add_run_log("2026-12-05", "long", 10.0, 6600,
                                db_path=self.path)
        db.add_fueling_log(run_id, carbs_per_hour_g=45, gels_taken=3,
                           first_fuel_minute=40, fluids_oz=20,
                           used_electrolytes=True, gi_rating="mild",
                           notes="Slight cramp at mile 8", db_path=self.path)
        logs = db.get_fueling_logs(self.path)
        self.assertEqual(logs[0]["gi_rating"], "mild")
        self.assertEqual(logs[0]["run_distance_miles"], 10.0)
        # Deleting the run should also delete its fueling log.
        db.delete_run_log(run_id, self.path)
        self.assertEqual(db.get_fueling_logs(self.path), [])

    def test_invalid_gi_rating_is_rejected(self):
        run_id = db.add_run_log("2026-12-05", "long", 10.0, 6600,
                                db_path=self.path)
        with self.assertRaises(sqlite3.IntegrityError):
            db.add_fueling_log(run_id, gi_rating="terrible",
                               db_path=self.path)

    # --- proposals -----------------------------------------------------
    def test_proposal_lifecycle(self):
        pid = db.add_proposal(
            "new_best_time", "Faster 10K entered; paces can be updated.",
            before_json=json.dumps({"easy_pace": 660}),
            after_json=json.dumps({"easy_pace": 640}),
            db_path=self.path)
        self.assertEqual(len(db.get_proposals("pending", self.path)), 1)
        db.resolve_proposal(pid, approved=True, db_path=self.path)
        self.assertEqual(db.get_proposals("pending", self.path), [])
        approved = db.get_proposals("approved", self.path)
        self.assertEqual(len(approved), 1)
        self.assertIsNotNone(approved[0]["resolved_at"])
        self.assertEqual(json.loads(approved[0]["after_json"])["easy_pace"], 640)


    # --- weekly setups -------------------------------------------
    def test_week_setups_roundtrip(self):
        self.assertEqual(db.get_week_setups(self.path), {})
        db.set_week_setup(5, 6, None, self.path)
        db.set_week_setup(6, 2, 5, self.path)
        db.set_week_setup(5, 0, 4, self.path)            # replaces week 5
        self.assertEqual(db.get_week_setups(self.path), {
            5: {"long_day": 0, "run_days": 4},
            6: {"long_day": 2, "run_days": 5}})
        db.delete_week_setup(6, self.path)
        self.assertEqual(list(db.get_week_setups(self.path)), [5])

    def test_week_setup_rejects_impossible_values(self):
        with self.assertRaises(sqlite3.IntegrityError):
            db.set_week_setup(1, 9, None, self.path)
        with self.assertRaises(sqlite3.IntegrityError):
            db.set_week_setup(1, 2, 7, self.path)

    def test_plan_vdot_is_stored_and_survives_profile_updates(self):
        db.save_profile("A", "2027-04-24", 7200, "2026-11-16",
                        db_path=self.path)
        db.set_plan_vdot(30.0, self.path)
        db.save_profile("A", "2027-04-24", 7100, "2026-11-16", vdot=33.0,
                        db_path=self.path)
        profile = db.get_profile(self.path)
        self.assertEqual(profile["plan_vdot"], 30.0)
        self.assertEqual(profile["vdot"], 33.0)

    def test_older_database_files_are_upgraded(self):
        """A database made by Steps 1-6 has no plan_vdot column or table."""
        fd, old_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            conn = sqlite3.connect(old_path)
            conn.execute("""CREATE TABLE profile (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                race_name TEXT NOT NULL, race_date TEXT NOT NULL,
                goal_time_seconds INTEGER NOT NULL,
                plan_start_date TEXT NOT NULL, vdot REAL)""")
            conn.execute("INSERT INTO profile VALUES "
                         "(1, 'Old', '2027-04-24', 7200, '2026-11-16', 28.7)")
            conn.commit()
            conn.close()

            db.init_db(old_path)                      # the upgrade
            db.init_db(old_path)                      # and it is repeatable
            profile = db.get_profile(old_path)
            self.assertEqual(profile["race_name"], "Old")     # data kept
            self.assertEqual(profile["vdot"], 28.7)
            self.assertIsNone(profile["plan_vdot"])           # new column
            db.set_plan_vdot(28.7, old_path)
            db.set_week_setup(3, 6, None, old_path)           # new table
            self.assertEqual(db.get_profile(old_path)["plan_vdot"], 28.7)
        finally:
            os.remove(old_path)


    def test_temperature_columns_are_added_to_older_databases(self):
        fd, old_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            conn = sqlite3.connect(old_path)
            conn.execute("""CREATE TABLE run_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT, workout_id INTEGER,
                date TEXT NOT NULL, workout_type TEXT NOT NULL,
                distance_miles REAL NOT NULL, duration_seconds INTEGER NOT NULL,
                avg_hr INTEGER, notes TEXT)""")
            conn.execute("INSERT INTO run_logs (date, workout_type, "
                         "distance_miles, duration_seconds) "
                         "VALUES ('2026-11-01', 'easy', 3, 2400)")
            conn.commit()
            conn.close()
            db.init_db(old_path)
            self.assertIsNone(db.get_run_logs(db_path=old_path)[0]["temp_f"])
            db.add_run_log("2026-11-02", "easy", 3, 2400, temp_f=88,
                           db_path=old_path)
            db.add_best_time("5K", 3.1, 1500, "2026-11-02", temp_f=90,
                             db_path=old_path)
            self.assertEqual(db.get_run_logs(db_path=old_path)[0]["temp_f"], 88)
            self.assertEqual(db.get_best_times(old_path)[0]["temp_f"], 90)
        finally:
            os.remove(old_path)

    # --- fueling log additions --------------------------------
    def test_fueling_log_extra_fields_and_update(self):
        run_id = db.add_run_log("2026-12-05", "long", 7.5, 5400,
                                db_path=self.path)
        fuel_id = db.add_fueling_log(
            run_id, carbs_per_hour_g=60, gels_taken=3, carbs_per_gel_g=25,
            drink_carbs_g=15, product="Maurten", change_note="Start earlier",
            used_electrolytes=True, db_path=self.path)
        db.update_fueling_log(fuel_id, gi_rating="severe",
                              used_electrolytes=False, product="Gu",
                              db_path=self.path)
        log = db.get_fueling_logs(self.path)[0]
        self.assertEqual((log["gi_rating"], log["product"]), ("severe", "Gu"))
        self.assertEqual(log["used_electrolytes"], 0)
        self.assertEqual(log["carbs_per_gel_g"], 25)
        self.assertEqual(log["change_note"], "Start earlier")
        self.assertEqual(log["run_duration_seconds"], 5400)
        self.assertEqual(log["run_type"], "long")

    def test_update_fueling_log_rejects_unknown_column(self):
        run_id = db.add_run_log("2026-12-05", "long", 7.5, 5400,
                                db_path=self.path)
        fuel_id = db.add_fueling_log(run_id, db_path=self.path)
        with self.assertRaises(ValueError):
            db.update_fueling_log(fuel_id, bogus=1, db_path=self.path)

    def test_old_fueling_table_is_upgraded_and_keeps_its_rows(self):
        """An older database has a fueling_logs table without the newer
        columns."""
        fd, old_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            conn = sqlite3.connect(old_path)
            conn.executescript("""
                CREATE TABLE run_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, workout_id INTEGER,
                    date TEXT NOT NULL, workout_type TEXT NOT NULL,
                    distance_miles REAL NOT NULL,
                    duration_seconds INTEGER NOT NULL,
                    avg_hr INTEGER, notes TEXT);
                CREATE TABLE fueling_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_log_id INTEGER NOT NULL REFERENCES run_logs(id)
                        ON DELETE CASCADE,
                    carbs_per_hour_g REAL, gels_taken INTEGER,
                    first_fuel_minute INTEGER, fluids_oz REAL,
                    used_electrolytes INTEGER NOT NULL DEFAULT 0,
                    gi_rating TEXT NOT NULL DEFAULT 'none'
                        CHECK (gi_rating IN ('none','mild','severe')),
                    notes TEXT);
                INSERT INTO run_logs (date, workout_type, distance_miles,
                    duration_seconds) VALUES ('2026-12-05','long',7.5,5400);
                INSERT INTO fueling_logs (run_log_id, gels_taken, gi_rating)
                    VALUES (1, 3, 'mild');
            """)
            conn.commit()
            conn.close()

            db.init_db(old_path)
            db.init_db(old_path)                         # repeatable
            log = db.get_fueling_logs(old_path)[0]
            self.assertEqual((log["gels_taken"], log["gi_rating"]), (3, "mild"))
            self.assertIsNone(log["carbs_per_gel_g"])    # new column, empty
            db.update_fueling_log(log["id"], product="Gu", db_path=old_path)
            self.assertEqual(db.get_fueling_logs(old_path)[0]["product"], "Gu")
        finally:
            os.remove(old_path)


if __name__ == "__main__":
    unittest.main()
