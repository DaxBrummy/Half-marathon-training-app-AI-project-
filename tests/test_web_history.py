"""Past runs: the importer, race runs counting as fitness, new branding."""

import unittest
from datetime import date

import db
import fitness
import results
from tests.test_web_log import WebCase


class ImportTests(WebCase):
    def send(self, text):
        return self.post("/log/import", {"runs": text})

    def test_page_and_link(self):
        self.assertIn("Add many past runs", self.text(self.client.get("/log")))
        self.assertIn("Add past runs", self.text(self.client.get("/log/import")))

    def test_imports_a_year_of_runs(self):
        page = self.text(self.send(
            "date, type, miles, time, hr, notes\n"
            "2026-03-14, easy, 5.2, 48:30\n"
            "2026-03-16, Tempo run, 6, 52:10, 162\n"
            "2025-12-01\tlong\t10\t1:35:00\t150\tcold, windy\n"))
        self.assertIn("Added 3 runs", page)
        logs = {l["date"]: l for l in self.logs()}
        self.assertEqual(logs["2026-03-16"]["workout_type"], "tempo")
        self.assertEqual(logs["2026-03-16"]["avg_hr"], 162)
        self.assertEqual(logs["2025-12-01"]["notes"], "cold, windy")

    def test_a_problem_saves_nothing(self):
        page = self.text(self.send("2026-03-14, easy, 5.2, 48:30\n"
                                   "2026-03-15, jog, 3, 30:00\n"
                                   "tomorrow, easy, 3, 30:00\n"
                                   "2026-03-17, easy, 3"))
        self.assertIn("Nothing was saved", page)
        for words in ("Line 2", "isn&#39;t a workout type", "Line 3",
                      "Enter the date", "Line 4", "need date"):
            self.assertIn(words, page)
        self.assertEqual(self.logs(), [])

    def test_duplicates_are_skipped(self):
        self.send("2026-03-14, easy, 5.2, 48:30")
        page = self.text(self.send("2026-03-14, easy, 5.2, 48:30\n"
                                   "2026-03-15, easy, 3, 30:00"))
        self.assertIn("Added 1 run.", page)
        self.assertIn("Skipped 1 already logged", page)
        self.assertEqual(len(self.logs()), 2)

    def test_empty_and_too_long(self):
        self.assertIn("Paste at least one run", self.text(self.send("  \n")))
        many = "\n".join(["2026-03-14, easy, 3, 30:00"] * 801)
        self.assertIn("at most 800", self.text(self.send(many)))

    def test_future_dates_are_refused(self):
        page = self.text(self.send("2027-01-01, easy, 3, 30:00"))
        self.assertIn("future", page)

    def test_needs_csrf(self):
        self.assertEqual(self.client.post("/log/import",
                                          data={"runs": "x"}).status_code, 400)


class RaceRunFitnessTests(WebCase):
    def test_logged_race_counts_as_a_result(self):
        db.add_run_log("2026-06-06", "race", 6.214, 3000, db_path=self.path)
        db.add_run_log("2026-06-07", "easy", 3.0, 1800, db_path=self.path)
        rows = results.fitness_results(self.path)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["distance_label"], results.RACE_RUN_LABEL)
        self.assertEqual(rows[0]["time_seconds"], 3000)

    def test_it_raises_the_fitness_score_everywhere(self):
        self.client.get("/goals")
        before = self.text(self.client.get("/best-times"))
        self.assertIn("Add a race result", before)
        self.post("/log", {"date": "2026-06-06", "type": "race",
                           "distance": "6.214", "time": "50:00"})
        page = self.text(self.client.get("/best-times"))
        self.assertNotIn("Add a race result to see", page)
        self.assertIn("Race (logged run) 50:00", page)
        self.assertIn("Predicted half", page)
        dash = self.text(self.client.get("/"))
        self.assertIn("Fitness score", dash)

    def test_it_can_build_a_plan(self):
        self.post("/log", {"date": "2026-06-06", "type": "race",
                           "distance": "6.214", "time": "50:00"})
        page = self.text(self.post("/plan/generate"))
        self.assertIn("plan is ready", page)

    def test_saving_a_race_says_so(self):
        page = self.text(self.post("/log", {
            "date": "2026-06-06", "type": "race", "distance": "6.214",
            "time": "50:00"}))
        self.assertIn("count toward your fitness score", page)

    def test_a_year_old_run_can_be_logged(self):
        self.post("/log", {"date": "2025-11-20", "type": "easy",
                           "distance": "4", "time": "40:00"})
        self.assertEqual(self.logs()[0]["date"], "2025-11-20")


class BrandingTests(WebCase):
    def test_every_page_says_run_planner(self):
        for url in ("/", "/plan", "/goals", "/log", "/best-times", "/charts",
                    "/race-day", "/fueling", "/plan-changes", "/backup"):
            page = self.text(self.client.get(url))
            self.assertIn('class="brand-name">Run Planner<', page, url)
            self.assertNotIn("Half Marathon Trainer", page, url)
            self.assertIn('rel="icon"', page)

    def test_the_goal_name_is_still_shown(self):
        self.assertIn('brand-sub">SLC Half<', self.text(self.client.get("/")))


if __name__ == "__main__":
    unittest.main()
