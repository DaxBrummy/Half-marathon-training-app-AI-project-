"""Tests for the public demo: the made-up data (demo_data.py), the demo mode of
the web app (switched-off pages, banner, reset), the entry file for the web
host (app.py) and the copy of the CSS/JavaScript the host serves (public/)."""

import filecmp
import os
import shutil
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

import db
import demo_data
import score_data
import scoring
from webapp import NAV, create_app

TODAY = date(2026, 12, 12)            # a Saturday
TOKEN = "test-token"
HERE = Path(__file__).resolve().parent.parent
BASE = "http://my-demo.vercel.app"      # a host name the app was never told about


def demo_path(folder):
    return os.path.join(folder, "run_planner_demo.db")


class DemoDataTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.path = demo_path(self.folder)

    def tearDown(self):
        shutil.rmtree(self.folder, ignore_errors=True)

    def build(self, today=TODAY):
        return demo_data.build_demo_db(self.path, today)

    def test_it_builds_the_whole_story(self):
        info = self.build()
        profile = db.get_profile(self.path)
        self.assertEqual(profile["race_name"], "Sample City Half Marathon")
        self.assertEqual(profile["goal_time_seconds"], 7500)
        self.assertGreaterEqual(len(db.get_plan_weeks(self.path)), 20)
        self.assertGreater(info["runs"], 28)
        self.assertEqual(len(db.get_best_times(self.path)), 2)
        self.assertEqual(db.get_fuel_goal(self.path),
                         {"goal": 70, "mode": "gradual"})
        self.assertGreaterEqual(len(db.get_fueling_logs(self.path)), 3)

    def test_the_two_big_weeks_already_changed_the_plan(self):
        self.build()
        changes = db.get_plan_changes(self.path)
        self.assertEqual([(c["trigger_type"], c["status"]) for c in changes],
                         [("score_streak", "applied")])
        self.assertIn("beating your plan", changes[0]["title"])
        self.assertGreater(db.get_profile(self.path)["score_offset"], 0)

    def test_the_last_two_finished_weeks_average_over_130(self):
        self.build()
        scores = score_data.Scores(self.path, TODAY)
        monday = scoring.monday(TODAY.isoformat())
        weeks = sorted(m for m in scores.weeks if m < monday)[-2:]
        average = sum(scores.weeks[m]["score"] for m in weeks) / 2
        self.assertGreater(average, 130)
        older = sorted(m for m in scores.weeks if m < monday)[:-2]
        for week in older:
            self.assertTrue(75 <= scores.weeks[week]["score"] <= 110, week)

    def test_the_current_week_shows_a_score_so_far(self):
        self.build()
        week = score_data.Scores(self.path, TODAY).week("2026-12-07")
        self.assertTrue(week["so_far"])
        self.assertEqual(week["band"], "range")

    def test_nothing_more_changes_on_a_later_page_view(self):
        import plan_changes
        self.build()
        self.assertEqual(plan_changes.apply_automatic_changes(TODAY, self.path), 0)

    def test_every_weekday_tells_the_same_story(self):
        """No matter which day of the week it is built, only the weekly score
        has changed the plan (no stray fitness or heart-rate change)."""
        for offset in range(7):
            day = date(2026, 12, 7) + timedelta(days=offset)
            self.build(day)
            kinds = [c["trigger_type"] for c in db.get_plan_changes(self.path)]
            self.assertEqual(kinds, ["score_streak"], day)

    def test_it_looks_the_same_every_time(self):
        self.build()
        first = [(r["date"], r["workout_type"], r["distance_miles"],
                  r["duration_seconds"], r["avg_hr"])
                 for r in db.get_run_logs(db_path=self.path)]
        self.build()
        second = [(r["date"], r["workout_type"], r["distance_miles"],
                   r["duration_seconds"], r["avg_hr"])
                  for r in db.get_run_logs(db_path=self.path)]
        self.assertEqual(first, second)

    def test_it_has_no_strava_connection_and_no_real_names(self):
        self.build()
        strava = db.get_strava(self.path) or {}
        for field in ("client_secret", "access_token", "refresh_token"):
            self.assertFalse(strava.get(field), field)
        notes = " ".join(r["notes"] or "" for r in
                         db.get_run_logs(db_path=self.path))
        self.assertNotIn("Strava", notes)

    def test_it_refuses_to_erase_the_real_database(self):
        with self.assertRaises(demo_data.NotADemoPath):
            demo_data.build_demo_db(db.DB_PATH, TODAY)
        with self.assertRaises(demo_data.NotADemoPath):
            demo_data.build_demo_db(os.path.join(self.folder, "mine.db"), TODAY)
        self.assertFalse(os.path.exists(os.path.join(self.folder, "mine.db")))


class DemoAppCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.path = demo_path(self.folder)
        demo_data.build_demo_db(self.path, TODAY)
        self.app = create_app(self.path, demo=True)
        self.app.config["TODAY"] = TODAY
        self.client = self.app.test_client()
        with self.client.session_transaction(base_url=BASE) as session:
            session["csrf"] = TOKEN

    def tearDown(self):
        shutil.rmtree(self.folder, ignore_errors=True)

    def get(self, url):
        return self.client.get(url, base_url=BASE)

    def post(self, url, data=None):
        return self.client.post(url, data=dict(data or {}, csrf_token=TOKEN),
                                base_url=BASE, follow_redirects=True)


class DemoAppTests(DemoAppCase):
    def test_every_tab_loads_on_any_host_name(self):
        for url, label, _step in NAV:
            if url == "/backup":
                continue
            response = self.get(url)
            self.assertEqual(response.status_code, 200, url)
            self.assertIn("the data is not real", response.get_data(as_text=True))

    def test_the_banner_and_footer_say_it_is_a_demo(self):
        page = self.get("/").get_data(as_text=True)
        self.assertIn("Reset sample data", page)
        self.assertIn("Demo: the data is not real", page)
        self.assertIn("Run Planner demo · the data is not real", page)
        self.assertNotIn("runs only on this computer", page)

    def test_the_calendar_page_does_not_offer_a_feed_that_cannot_work(self):
        page = self.get("/calendar").get_data(as_text=True)
        self.assertNotIn("Subscribe on this Mac", page)
        self.assertIn("Not available in the demo", page)

    def test_the_backup_tab_is_gone(self):
        page = self.get("/").get_data(as_text=True)
        self.assertNotIn('href="/backup"', page)

    def test_backup_strava_and_import_pages_are_switched_off(self):
        for url in ("/backup", "/backup/download-current", "/strava",
                    "/strava/connect", "/log/import", "/log/import-file"):
            response = self.get(url)
            self.assertEqual(response.status_code, 403, url)
            self.assertIn("Not part of the demo", response.get_data(as_text=True))
        for url in ("/backup/now", "/backup/restore-upload", "/strava/sync",
                    "/strava/keys"):
            self.assertEqual(self.post(url).status_code, 403, url)

    def test_the_log_page_has_no_strava_or_import_links(self):
        page = self.get("/log").get_data(as_text=True)
        self.assertNotIn("Connect Strava", page)
        self.assertNotIn("Import from Strava", page)
        self.assertIn("Add a run by hand", page)

    def test_the_score_feature_is_on_show(self):
        dashboard = self.get("/").get_data(as_text=True)
        self.assertIn("Week score so far", dashboard)
        self.assertIn("Last week&#39;s score", dashboard)
        changes = self.get("/plan-changes").get_data(as_text=True)
        self.assertIn("Paces updated: you&#39;re beating your plan", changes)
        self.assertIn("Revert this change", changes)
        log = self.get("/log").get_data(as_text=True)
        self.assertIn("100 = exactly what the plan asked for", log)

    def test_visitors_can_still_log_a_run(self):
        before = len(db.get_run_logs(db_path=self.path))
        page = self.post("/log", {
            "date": "2026-12-12", "type": "easy", "distance": "3.1",
            "time": "35:00", "hr": "145", "notes": "tried the demo"}
        ).get_data(as_text=True)
        self.assertIn("Saved", page)
        self.assertEqual(len(db.get_run_logs(db_path=self.path)), before + 1)

    def test_reset_puts_the_sample_data_back(self):
        before = len(db.get_run_logs(db_path=self.path))
        self.post("/log", {"date": "2026-12-12", "type": "easy",
                           "distance": "3.1", "time": "35:00"})
        self.assertEqual(len(db.get_run_logs(db_path=self.path)), before + 1)
        page = self.post("/demo/reset").get_data(as_text=True)
        self.assertIn("back to how it started", page)
        self.assertEqual(len(db.get_run_logs(db_path=self.path)), before)

    def test_it_never_touches_the_real_database(self):
        self.assertNotEqual(Path(self.app.config["DB_PATH"]).resolve(),
                            Path(db.DB_PATH).resolve())


class NormalAppIsUnchangedTests(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        db.init_db(self.path)
        db.save_profile("SLC Half", "2027-04-24", 7200, "2026-11-16",
                        db_path=self.path)
        self.app = create_app(self.path)
        self.app.config["TODAY"] = TODAY
        self.client = self.app.test_client()

    def tearDown(self):
        os.remove(self.path)

    def test_no_banner_and_the_backup_page_works(self):
        page = self.client.get("/").get_data(as_text=True)
        self.assertNotIn("the data is not real", page)
        self.assertIn("runs only on this computer", page)
        self.assertEqual(self.client.get("/backup").status_code, 200)
        self.assertEqual(self.client.get("/strava").status_code, 200)
        calendar_page = self.client.get("/calendar").get_data(as_text=True)
        self.assertIn("Subscribe on this Mac", calendar_page)

    def test_other_host_names_are_still_refused(self):
        response = self.client.get("/", headers={"Host": "evil.example.com"})
        self.assertEqual(response.status_code, 400)

    def test_there_is_no_reset_page(self):
        response = self.client.post("/demo/reset")
        self.assertIn(response.status_code, (400, 404))


class HostingFilesTests(unittest.TestCase):
    def test_public_static_is_a_copy_of_the_apps_static_files(self):
        source = HERE / "webapp" / "static"
        target = HERE / "public" / "static"
        names = sorted(p.name for p in source.iterdir()
                       if p.is_file() and not p.name.startswith("."))
        self.assertEqual(sorted(p.name for p in target.iterdir()), names,
                         "run: python3 build_public.py")
        for name in names:
            self.assertTrue(filecmp.cmp(source / name, target / name,
                                        shallow=False),
                            f"{name} is out of date: run python3 build_public.py")

    def test_app_py_builds_a_demo_app_on_its_own_temporary_database(self):
        import app as entry
        self.assertTrue(entry.app.config["DEMO"])
        path = Path(entry.app.config["DB_PATH"]).resolve()
        self.assertNotEqual(path, Path(db.DB_PATH).resolve())
        self.assertIn("demo", path.name)
        self.assertTrue(path.exists())
        shutil.rmtree(path.parent, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
