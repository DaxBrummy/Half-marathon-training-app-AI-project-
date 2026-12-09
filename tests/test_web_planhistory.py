"""Earlier weeks (before the plan, or from an old plan) in the Plan tab."""

import unittest

import db
import fitness
from tests.test_web_log import WebCase


class HistoryWeekTests(WebCase):
    def setUp(self):
        super().setUp()
        db.add_best_time("Marathon", fitness.DISTANCES["Marathon"], 5 * 3600,
                         "2026-10-01", db_path=self.path)
        # runs from before the plan started (plan starts Mon Nov 16)
        db.add_run_log("2026-09-08", "easy", 4.0, 2400, db_path=self.path)
        db.add_run_log("2026-09-10", "long", 8.0, 5400, avg_hr=150,
                       db_path=self.path)
        db.add_run_log("2026-09-10", "easy", 2.0, 1300, db_path=self.path)
        db.add_run_log("2025-12-02", "easy", 3.0, 1900, db_path=self.path)
        self.post("/plan/generate")

    def test_previous_weeks_are_in_the_picker(self):
        page = self.text(self.client.get("/plan"))
        self.assertIn('optgroup label="Earlier weeks"', page)
        self.assertIn('optgroup label="Plan"', page)
        self.assertIn("Dec 1 – 7, 2025 · history", page)
        self.assertIn("Sep 7 – 13 · history", page)

    def test_prev_from_the_first_plan_week_goes_into_history(self):
        page = self.text(self.client.get("/plan?week=1"))
        self.assertIn("week=2026-11-09", page)
        history = self.text(self.client.get("/plan?week=2026-11-09"))
        self.assertIn("No runs logged this week", history)
        self.assertIn("week=1", history)             # Next goes back to plan

    def test_a_history_week_shows_what_you_ran(self):
        page = self.text(self.client.get("/plan?week=2026-09-07"))
        self.assertIn("Logged 14.0 mi", page)
        self.assertIn("3 runs", page)
        self.assertIn("Long run", page)
        self.assertIn("Also:", page)
        self.assertIn("Easy run 2.00 mi @ 10:50", page)
        self.assertIn("8.00 mi @ 11:15", page)
        self.assertIn("An earlier week", page)
        self.assertNotIn("Weekly setup", page)
        self.assertNotIn("/plan/edit/", page)
        self.assertIn("/log/edit/", page)

    def test_old_year_week_and_bad_values(self):
        self.assertIn("3.00 mi", self.text(
            self.client.get("/plan?week=2025-12-01")))
        for bad in ("2020-01-06", "abc", "999", "2026-13-45"):
            self.assertEqual(self.client.get(f"/plan?week={bad}").status_code,
                             200)

    def test_unplanned_runs_show_in_plan_weeks_too(self):
        # Wednesday of week 2 is a different run than planned: log a bonus run
        db.add_run_log("2026-11-24", "tempo", 5.0, 2700, db_path=self.path)
        page = self.text(self.client.get("/plan?week=2"))
        self.assertIn("5.00 mi", page)

    def test_current_week_button_returns_to_the_plan(self):
        page = self.text(self.client.get("/plan?week=2026-09-07"))
        self.assertIn("This week", page)

    def test_no_plan_but_runs_still_show_history(self):
        for w in db.get_plan_weeks(self.path):
            db.delete_plan_week(w["id"], self.path)
        page = self.text(self.client.get("/plan"))
        self.assertEqual(self.client.get("/plan").status_code, 200)
        self.assertIn("Earlier weeks", page)


class ArchivedPlanTests(WebCase):
    def test_weeks_of_an_old_plan_appear_as_history(self):
        db.add_best_time("Marathon", fitness.DISTANCES["Marathon"], 5 * 3600,
                         "2026-10-01", db_path=self.path)
        self.post("/plan/generate")
        self.post("/goals/add", {"kind": "race", "name": "Winter Half",
                                 "distance": "Half Marathon",
                                 "date": "2027-02-20", "time": ""})
        page = self.text(self.client.get("/plan"))
        self.assertEqual(self.client.get("/plan").status_code, 200)
        self.assertIn("Winter Half", page)


class CleanupTests(WebCase):
    def test_phase_shown_as_easing_in(self):
        import planedit
        self.assertEqual(planedit.phase_name("recovery"), "easing in")
        self.assertEqual(planedit.phase_name("base"), "base")
        db.add_best_time("Marathon", fitness.DISTANCES["Marathon"], 5 * 3600,
                         "2026-10-01", db_path=self.path)
        self.post("/plan/generate")
        page = self.text(self.client.get("/plan?week=1"))
        self.assertIn("easing in", page)
        self.assertNotIn("\u00b7 recovery", page)

    def test_ultra_distances_in_best_times(self):
        page = self.text(self.client.get("/best-times"))
        self.assertIn("50K", page)
        self.assertIn("50 Miles", page)
        self.post("/best-times/add", {"distance": "50K", "time": "5:30:00",
                                      "date": "2026-10-01", "notes": ""})
        self.assertIn("50K", self.text(self.client.get("/best-times")))

    def test_fresh_install_asks_for_a_first_goal(self):
        import os, tempfile
        from webapp import create_app
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            db.init_db(path)               # no profile, no goals
            app = create_app(path)
            app.config["TODAY"] = self.app.config["TODAY"]
            page = self.text(app.test_client().get("/"))
            self.assertIsNone(db.get_profile(path))
        finally:
            os.remove(path)
        self.assertIn("Set your first goal", page)


if __name__ == "__main__":
    unittest.main()
