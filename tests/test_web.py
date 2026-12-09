"""
Tests for the web pages. Flask's test client sends requests to the app
directly (no server, no browser), so these run fast.

Run with:   python3 -m unittest tests.test_web -v
"""

import os
import tempfile
import unittest
from datetime import date

import db
import fitness
import plan_store
from webapp import create_app, NAV
from webapp.viewmodels import dashboard_view, short_date
import dashboard


class WebTestCase(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        db.init_db(self.path)
        db.save_profile("SLC Half", "2027-04-24", 7200, "2026-11-16",
                        db_path=self.path)
        self.app = create_app(self.path)
        self.client = self.app.test_client()

    def tearDown(self):
        os.remove(self.path)

    def make_plan(self):
        db.add_best_time("Marathon", fitness.DISTANCES["Marathon"], 18000,
                         "2026-10-18", db_path=self.path)
        plan_store.generate_and_apply(today=date(2026, 11, 16),
                                      db_path=self.path)


class PageTests(WebTestCase):
    def test_dashboard_without_a_plan(self):
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        text = page.get_data(as_text=True)
        self.assertIn("SLC Half", text)
        self.assertIn("Goal 2:00:00", text)
        self.assertIn("No training plan yet", text)
        self.assertIn("Add a race result", text)

    def test_dashboard_with_a_plan_and_a_result(self):
        # Which week shows depends on today's real date, so only check things
        # that are true on any day (the week table itself is tested in
        # ViewModelTests with a fixed date).
        self.make_plan()
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        text = page.get_data(as_text=True)
        self.assertIn("Predicted half", text)
        self.assertNotIn("No training plan yet", text)

    def test_every_nav_page_loads(self):
        for url, label, _step in NAV:
            page = self.client.get(url)
            self.assertEqual(page.status_code, 200, url)
            self.assertIn(label, page.get_data(as_text=True))

    def test_the_active_tab_is_marked(self):
        text = self.client.get("/plan").get_data(as_text=True)
        self.assertIn('href="/plan" class="active"', text)
        self.assertNotIn('href="/" class="active"', text)

    def test_unknown_page_is_a_friendly_404(self):
        page = self.client.get("/nope")
        self.assertEqual(page.status_code, 404)
        self.assertIn("Page not found", page.get_data(as_text=True))

    def test_stylesheet_is_served(self):
        page = self.client.get("/static/style.css")
        self.assertEqual(page.status_code, 200)
        self.assertIn("--accent", page.get_data(as_text=True))
        page.close()

    def test_text_is_escaped(self):
        db.save_profile("<script>alert(1)</script>", "2027-04-24", 7200,
                        "2026-11-16", db_path=self.path)
        text = self.client.get("/").get_data(as_text=True)
        self.assertNotIn("<script>alert(1)</script>", text)
        self.assertIn("&lt;script&gt;", text)


class SecurityTests(WebTestCase):
    def test_other_host_names_are_refused(self):
        for host in ("evil.example.com", "192.168.1.5:8765"):
            page = self.client.get("/", headers={"Host": host})
            self.assertEqual(page.status_code, 400, host)

    def test_local_host_names_are_allowed(self):
        for host in ("127.0.0.1:8765", "localhost:8765", "localhost"):
            page = self.client.get("/", headers={"Host": host})
            self.assertEqual(page.status_code, 200, host)


class PlanChangeTests(WebTestCase):
    def test_loading_a_page_updates_the_plan_and_dashboard_says_so(self):
        self.make_plan()
        db.add_best_time("10K", fitness.DISTANCES["10K"], 3300, "2026-12-01",
                         db_path=self.path)
        text = self.client.get("/").get_data(as_text=True)
        self.assertEqual(len(db.get_plan_changes(self.path)), 1)
        self.assertIn("Your plan has changed", text)
        self.assertIn('href="/plan-changes"', text)


class ViewModelTests(WebTestCase):
    def test_short_date(self):
        self.assertEqual(short_date(date(2026, 11, 5)), "Thu Nov 5")
        self.assertEqual(short_date(date(2026, 11, 15)), "Sun Nov 15")

    def test_week_rows_for_an_active_plan(self):
        self.make_plan()
        data = dashboard.build_dashboard(today=date(2026, 11, 18),
                                         db_path=self.path)
        view = dashboard_view(data)
        self.assertEqual(len(view["week_rows"]), 7)
        today_rows = [r for r in view["week_rows"] if r["is_today"]]
        self.assertEqual(len(today_rows), 1)
        self.assertEqual(today_rows[0]["day"], "Wed Nov 18")
        self.assertEqual(today_rows[0]["label"], "Easy run")
        self.assertEqual(today_rows[0]["miles"], "2.5")
        self.assertEqual(today_rows[0]["status"], "today")
        self.assertIn("Nov 16 \u2013 22", view["week_heading"])
        self.assertTrue(view["week_totals"].startswith("Planned"))

    def test_completed_and_edited_days(self):
        self.make_plan()
        monday = db.get_workouts("2026-11-16", "2026-11-16", self.path)[0]
        db.add_run_log("2026-11-16", "easy", 2.5, 1700,
                       workout_id=monday["id"], db_path=self.path)
        wednesday = db.get_workouts("2026-11-18", "2026-11-18", self.path)[0]
        db.update_workout(wednesday["id"], distance_miles=3.0,
                          db_path=self.path)
        data = dashboard.build_dashboard(today=date(2026, 11, 19),
                                         db_path=self.path)
        rows = {r["day"]: r for r in dashboard_view(data)["week_rows"]}
        done = rows["Mon Nov 16"]
        self.assertEqual((done["status"], done["status_text"]),
                         ("done", "✓ Done"))
        self.assertIn("2.50 mi @", done["actual"])
        self.assertEqual(rows["Wed Nov 18"]["label"], "Easy run *")
        self.assertEqual(rows["Wed Nov 18"]["status"], "missed")
        self.assertEqual(rows["Tue Nov 17"]["label"], "Cross-training")

    def test_without_a_plan(self):
        data = dashboard.build_dashboard(today=date(2026, 11, 18),
                                         db_path=self.path)
        view = dashboard_view(data)
        self.assertEqual(view["week_rows"], [])
        self.assertEqual(view["week_heading"], "No plan yet")

    def test_race_countdown_reminder_appears(self):
        data = dashboard.build_dashboard(today=date(2027, 4, 19),
                                         db_path=self.path)
        self.assertIn("Race week", dashboard_view(data)["reminder"])


if __name__ == "__main__":
    unittest.main()
