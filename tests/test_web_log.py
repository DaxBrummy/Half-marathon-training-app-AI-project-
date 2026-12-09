"""Tests for the Training Log and Best Times web pages."""

import os
import tempfile
import unittest
from datetime import date

import db
import fitness
import plan_store
from webapp import create_app

TODAY = date(2026, 11, 18)
TOKEN = "test-token"


class WebCase(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        db.init_db(self.path)
        db.save_profile("SLC Half", "2027-04-24", 7200, "2026-11-16",
                        db_path=self.path)
        self.app = create_app(self.path)
        self.app.config["TODAY"] = TODAY
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["csrf"] = TOKEN

    def tearDown(self):
        os.remove(self.path)

    def post(self, url, data=None, follow=True):
        return self.client.post(url, data=dict(data or {}, csrf_token=TOKEN),
                                follow_redirects=follow)

    def text(self, response):
        return response.get_data(as_text=True)

    def logs(self):
        return db.get_run_logs(db_path=self.path)

    def run_form(self, **overrides):
        data = {"date": "2026-11-17", "type": "easy", "distance": "3.1",
                "time": "35:00", "hr": "145", "notes": "felt good"}
        data.update(overrides)
        return data


class LogPageTests(WebCase):
    def test_empty_page(self):
        page = self.text(self.client.get("/log"))
        self.assertIn("No runs yet", page)
        self.assertIn('value="2026-11-18"', page)         # the add form's date
        self.assertIn("Add a run by hand", page)
        self.assertIn("Training Log", page)

    def test_saving_a_run(self):
        page = self.text(self.post("/log", self.run_form()))
        self.assertIn("Saved. Nice work!", page)
        self.assertNotIn("Fueling page", page)
        log = self.logs()[0]
        self.assertEqual((log["date"], log["workout_type"],
                          log["distance_miles"], log["duration_seconds"],
                          log["avg_hr"], log["notes"]),
                         ("2026-11-17", "easy", 3.1, 2100, 145, "felt good"))
        self.assertIn("11:17", page)                      # pace in the history
        self.assertIn("felt good", page)

    def test_after_saving_you_land_on_the_new_run(self):
        response = self.post("/log", self.run_form(
            date="2026-11-16", type="tempo", distance="5", time="40:00"),
            follow=False)
        run_id = self.logs()[0]["id"]
        self.assertTrue(response.headers["Location"].endswith(
            f"/log?run={run_id}#run-{run_id}"))
        page = self.text(self.client.get(response.headers["Location"]))
        self.assertIn(f'id="run-{run_id}"', page)
        self.assertIn("focus", page)

    def test_long_runs_nudge_you_to_the_fueling_page(self):
        page = self.text(self.post("/log", self.run_form(
            type="long", distance="9", time="1:40:00")))
        self.assertIn("Fueling page", page)

    def test_logging_links_to_the_planned_workout(self):
        db.add_best_time("Marathon", fitness.DISTANCES["Marathon"], 18000,
                         "2026-10-18", db_path=self.path)
        plan_store.generate_and_apply(today=date(2026, 11, 16),
                                      db_path=self.path)
        planned = db.get_workouts("2026-11-16", "2026-11-16", self.path)[0]
        self.post("/log", self.run_form(date="2026-11-16", distance="2.5",
                                        time="30:00"))
        self.assertEqual(self.logs()[0]["workout_id"], planned["id"])

    def test_each_kind_of_bad_input_is_explained_and_nothing_saved(self):
        cases = [
            ({"date": "yesterday"}, "Enter the date like"),
            ({"date": "2026-12-25"}, "future"),
            ({"distance": "abc"}, "Distance"),
            ({"time": "fast"}, "Enter time as"),
            ({"hr": "5"}, "heart rate"),
        ]
        for override, expected in cases:
            page = self.text(self.post("/log", self.run_form(**override)))
            self.assertIn(expected, page, override)
            self.assertIn("flash error", page)
        self.assertEqual(self.logs(), [])

    def test_what_you_typed_stays_in_the_form_after_an_error(self):
        page = self.text(self.post("/log", self.run_form(distance="abc",
                                                         notes="keep me")))
        self.assertIn('value="abc"', page)
        self.assertIn('value="keep me"', page)

    def test_notes_are_escaped(self):
        self.post("/log", self.run_form(notes="<script>x</script>"))
        page = self.text(self.client.get("/log"))
        self.assertNotIn("<script>x</script>", page)
        self.assertIn("&lt;script&gt;x&lt;/script&gt;", page)

    def test_this_week_total(self):
        self.post("/log", self.run_form(date="2026-11-17"))          # Tuesday
        self.post("/log", self.run_form(date="2026-11-10"))          # last week
        page = self.text(self.client.get("/log"))
        self.assertIn("This week", page)
        self.assertIn("3.1 mi", page)
        self.assertIn("6.2 mi", page)                  # this year / all time

    def test_error_keeps_the_add_form_open(self):
        page = self.text(self.post("/log", self.run_form(distance="abc")))
        self.assertIn('<details class="card add-run" id="add-run" open>', page)
        quiet = self.text(self.client.get("/log"))
        self.assertNotIn('id="add-run" open', quiet)


class EditDeleteTests(WebCase):
    def setUp(self):
        super().setUp()
        self.post("/log", self.run_form(type="long", distance="9",
                                        time="1:30:00", notes=""))
        self.log_id = self.logs()[0]["id"]

    def test_edit_form_is_prefilled(self):
        page = self.text(self.client.get(f"/log/edit/{self.log_id}"))
        self.assertIn('value="9"', page)
        self.assertIn('value="1:30:00"', page)
        self.assertIn('<option value="long" selected>', page)

    def test_edit_saves_and_recomputes_fueling_carbs(self):
        db.add_fueling_log(self.log_id, carbs_per_hour_g=60, gels_taken=3,
                           carbs_per_gel_g=30, db_path=self.path)
        self.assertEqual(db.get_fueling_logs(self.path)[0]["carbs_per_hour_g"], 60)
        self.post(f"/log/edit/{self.log_id}",
                  self.run_form(type="long", distance="9", time="2:00:00"))
        self.assertEqual(self.logs()[0]["duration_seconds"], 7200)
        # 3 gels x 30 g over 2 hours = 45 g/hour
        self.assertEqual(db.get_fueling_logs(self.path)[0]["carbs_per_hour_g"], 45)

    def test_a_bad_edit_shows_the_reason_and_keeps_the_run(self):
        page = self.text(self.post(f"/log/edit/{self.log_id}",
                                   self.run_form(distance="-1")))
        self.assertIn("flash error", page)
        self.assertEqual(self.logs()[0]["distance_miles"], 9.0)

    def test_delete_needs_confirmation_and_removes_the_fueling_log(self):
        db.add_fueling_log(self.log_id, carbs_per_hour_g=40, db_path=self.path)
        confirm = self.text(self.client.get(f"/log/delete/{self.log_id}"))
        self.assertIn("fueling log", confirm)
        self.assertEqual(len(self.logs()), 1)              # GET doesn't delete
        self.post(f"/log/delete/{self.log_id}")
        self.assertEqual(self.logs(), [])
        self.assertEqual(db.get_fueling_logs(self.path), [])

    def test_missing_run(self):
        for url in ("/log/edit/999", "/log/delete/999"):
            page = self.text(self.client.get(url, follow_redirects=True))
            self.assertIn("no longer exists", page)

    def test_forms_need_the_security_token(self):
        page = self.client.post(f"/log/delete/{self.log_id}", data={})
        self.assertEqual(page.status_code, 400)
        self.assertEqual(len(self.logs()), 1)


class BestTimesTests(WebCase):
    def result(self, **overrides):
        data = {"distance": "Marathon", "time": "5:00:00",
                "date": "2026-10-18", "notes": ""}
        data.update(overrides)
        return data

    def test_empty_page(self):
        page = self.text(self.client.get("/best-times"))
        self.assertIn("No results yet", page)
        self.assertIn("Add a race result to see your fitness score", page)
        self.assertIn("Goal: 2:00:00", page)

    def test_adding_a_result_shows_fitness_paces_and_prediction(self):
        page = self.text(self.post("/best-times", self.result(notes="Rough day")))
        self.assertIn("Added Marathon in 5:00:00", page)
        self.assertIn("Rough day", page)
        self.assertIn("28.7", page)                         # VDOT
        self.assertIn("2:23:5", page)                       # predicted half
        self.assertIn("to find", page)
        for label in ("Easy / long run", "Tempo", "Intervals"):
            self.assertIn(label, page)
        self.assertAlmostEqual(db.get_profile(self.path)["vdot"], 28.7, 1)

    def test_best_result_drives_the_summary(self):
        self.post("/best-times", self.result())
        page = self.text(self.post("/best-times", self.result(
            distance="5K", time="27:00", date="2026-11-10")))
        self.assertIn("5K 27:00", page)                     # "Based on"

    def test_bad_input_is_explained(self):
        cases = [
            ({"time": "soon"}, "Enter time as"),
            ({"time": "0:30:00", "distance": "Marathon"}, "faster than world"),
            ({"time": "20:00:00"}, "too"),
            ({"date": "last week"}, "Enter the date like"),
            ({"date": "2027-01-01"}, "future"),
            ({"distance": "Ultra"}, "Choose a distance"),
        ]
        for override, expected in cases:
            page = self.text(self.post("/best-times", self.result(**override)))
            self.assertIn(expected, page, override)
        self.assertEqual(db.get_best_times(self.path), [])

    def test_delete_needs_confirmation(self):
        self.post("/best-times", self.result())
        result_id = db.get_best_times(self.path)[0]["id"]
        self.assertIn("Delete the Marathon result",
                      self.text(self.client.get(f"/best-times/delete/{result_id}")))
        self.assertEqual(len(db.get_best_times(self.path)), 1)
        page = self.text(self.post(f"/best-times/delete/{result_id}"))
        self.assertIn("Result deleted", page)
        self.assertEqual(db.get_best_times(self.path), [])
        self.assertIsNone(db.get_profile(self.path)["vdot"])

    def test_adding_a_faster_result_updates_the_plan_when_a_plan_exists(self):
        self.post("/best-times", self.result())
        plan_store.generate_and_apply(today=date(2026, 11, 16),
                                      db_path=self.path)
        self.post("/best-times", self.result(distance="10K", time="55:00",
                                             date="2026-11-10"))
        self.client.get("/")                      # any page load checks
        self.assertEqual(len(db.get_plan_changes(self.path)), 1)


if __name__ == "__main__":
    unittest.main()
