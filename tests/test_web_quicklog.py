"""Quick-log form on the dashboard."""

import unittest

import db
import fitness
from tests.test_web_log import WebCase, TODAY


class QuickLogTests(WebCase):
    def setUp(self):
        super().setUp()
        db.add_best_time("Marathon", fitness.DISTANCES["Marathon"], 5 * 3600,
                         "2026-10-01", db_path=self.path)
        self.post("/plan/generate")           # TODAY is a Wednesday: easy run

    def today_log(self):
        return [l for l in db.get_run_logs(db_path=self.path)
                if l["date"] == TODAY.isoformat()]

    def test_form_is_prefilled_from_todays_plan(self):
        page = self.text(self.client.get("/"))
        self.assertIn("Log today's run", page)
        self.assertIn('value="2.5"', page)
        self.assertIn('<option value="easy" selected>', page)

    def test_saving_completes_the_planned_workout(self):
        page = self.text(self.post("/log/quick", {
            "type": "easy", "distance": "2.5", "time": "27:30"}))
        self.assertIn("Saved. Nice work!", page)
        logs = self.today_log()
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["duration_seconds"], 27 * 60 + 30)
        self.assertIsNotNone(logs[0]["workout_id"])
        self.assertIn("Done", page)
        self.assertNotIn("Log today's run", page)      # form is gone

    def test_always_logs_for_today_whatever_the_form_says(self):
        self.post("/log/quick", {"type": "easy", "distance": "3", "time": "30:00",
                                 "date": "2020-01-01"})
        self.assertEqual(len(self.today_log()), 1)

    def test_a_mistake_opens_the_full_form_with_what_was_typed(self):
        response = self.post("/log/quick", {"type": "tempo", "distance": "5",
                                            "time": "abc"})
        page = self.text(response)
        self.assertEqual(self.today_log(), [])
        self.assertIn('value="5"', page)
        self.assertIn('<option value="tempo" selected>', page)
        self.assertIn("Time", page)
        self.assertIn("flash error", page)

    def test_type_can_be_changed_and_races_are_flagged(self):
        page = self.text(self.post("/log/quick", {
            "type": "race", "distance": "6.2", "time": "50:00"}))
        self.assertIn("fitness score", page)
        self.assertEqual(self.today_log()[0]["workout_type"], "race")

    def test_works_without_a_plan(self):
        for w in db.get_plan_weeks(self.path):
            db.delete_plan_week(w["id"], self.path)
        page = self.text(self.client.get("/"))
        self.assertIn("Log today's run", page)
        self.post("/log/quick", {"type": "easy", "distance": "4",
                                 "time": "40:00"})
        self.assertEqual(len(self.today_log()), 1)

    def test_form_hidden_when_something_is_already_logged(self):
        db.add_run_log(TODAY.isoformat(), "easy", 3.0, 1800, db_path=self.path)
        self.assertNotIn("Log today's run", self.text(self.client.get("/")))

    def test_needs_csrf(self):
        response = self.client.post("/log/quick", data={
            "type": "easy", "distance": "3", "time": "30:00"})
        self.assertEqual(response.status_code, 400)


if __name__ == "__main__":
    unittest.main()
