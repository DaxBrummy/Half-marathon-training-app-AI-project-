"""Tests for the Goals page and how goals change the other pages."""

import unittest
from datetime import date

import db
import fitness
import goals
import plan_store
from tests.test_web_log import WebCase, TODAY


class GoalsPageTests(WebCase):
    def add(self, **overrides):
        data = {"kind": "race", "name": "Fall Marathon",
                "distance": "Marathon", "custom_miles": "",
                "date": "2027-03-06", "time": "3:59:00", "weekly": ""}
        data.update(overrides)
        return self.post("/goals/add", data)

    def test_page_lists_the_profile_race_as_goal_one(self):
        page = self.text(self.client.get("/goals"))
        self.assertIn("SLC Half", page)
        self.assertIn("Plan follows this", page)
        self.assertIn("Half Marathon", page)
        self.assertIn("2:00:00", page)

    def test_nav_has_goals(self):
        self.assertIn('href="/goals"', self.text(self.client.get("/")))

    def test_add_a_race(self):
        page = self.text(self.add())
        self.assertIn("Added", page)
        self.assertIn("Fall Marathon", page)
        goal = [g for g in db.get_goals(self.path)
                if g["name"] == "Fall Marathon"][0]
        self.assertEqual((goal["distance_label"], goal["race_date"],
                          goal["goal_time_seconds"]),
                         ("Marathon", "2027-03-06", 14340))
        # sooner than the half marathon on 2027-04-24 but both are long, so
        # the marathon is now the priority
        self.assertIn("Becomes your priority", self.text(
            self.client.get("/goals")))   # the half is now "later"

    def test_bad_entries_are_explained_and_nothing_is_saved(self):
        for data, words in (({"name": ""}, "Give the goal a name"),
                            ({"date": "soon"}, "race date"),
                            ({"time": "abc"}, "Enter time"),
                            ({"distance": "Custom", "custom_miles": "x"},
                             "distance in miles")):
            response = self.add(**data)
            self.assertEqual(response.status_code, 400)
            self.assertIn(words, self.text(response))
        self.assertEqual(len(db.get_goals(self.path)), 1)

    def test_maintain_goal(self):
        page = self.text(self.post("/goals/add", {
            "kind": "maintain", "name": "Stay fit", "weekly": "22"}))
        self.assertIn("Stay fit", page)
        self.assertIn("22 mi/week", page)
        self.assertIn("Used when no race is coming up", page)

    def test_edit(self):
        self.client.get("/goals")
        goal = db.get_goals(self.path)[0]
        page = self.text(self.client.get(f"/goals/{goal['id']}/edit"))
        self.assertIn('value="SLC Half"', page)
        self.assertIn('value="2027-04-24"', page)
        response = self.post(f"/goals/{goal['id']}/edit", {
            "name": "SLC Half 2", "distance": "Half Marathon",
            "date": "2027-04-24", "time": "1:55:00", "downhill": "1"})
        self.assertIn("Saved", self.text(response))
        self.assertEqual(db.get_goal(goal["id"], self.path)[
            "goal_time_seconds"], 6900)

    def test_edit_keeps_the_kind(self):
        self.client.get("/goals")
        goal = db.get_goals(self.path)[0]
        self.post(f"/goals/{goal['id']}/edit", {
            "kind": "maintain", "name": "x", "distance": "Half Marathon",
            "date": "2027-04-24"})
        self.assertEqual(db.get_goal(goal["id"], self.path)["kind"], "race")

    def test_archive_restore_delete(self):
        self.client.get("/goals")
        goal = db.get_goals(self.path)[0]
        self.post(f"/goals/{goal['id']}/archive")
        self.assertEqual(db.get_goal(goal["id"], self.path)["status"],
                         "archived")
        self.assertIn("Archived", self.text(self.client.get("/goals")))
        self.post(f"/goals/{goal['id']}/restore")
        self.assertEqual(db.get_goal(goal["id"], self.path)["status"],
                         "active")
        page = self.text(self.client.get(f"/goals/{goal['id']}/delete"))
        self.assertIn("Delete this goal?", page)
        self.post(f"/goals/{goal['id']}/delete")
        self.assertIsNone(db.get_goal(goal["id"], self.path))

    def test_missing_goal(self):
        page = self.text(self.client.get("/goals/99/edit",
                                         follow_redirects=True))
        self.assertIn("no longer exists", page)

    def test_posts_need_the_csrf_token(self):
        response = self.client.post("/goals/add", data={"name": "x"})
        self.assertEqual(response.status_code, 400)

    def test_maintenance_hint_uses_recent_runs(self):
        for week in range(1, 5):
            db.add_run_log(f"2026-11-{16 - 7 * (week - 1) - 2:02d}"
                           if week < 3 else f"2026-10-{30 - 7 * (week - 3):02d}",
                           "easy", 20.0, 12000, db_path=self.path)
        page = self.text(self.client.get("/goals?kind=maintain"))
        self.assertIn("keeps you where you are", page)


class PlanFollowsGoalTests(WebCase):
    def setUp(self):
        super().setUp()
        db.add_best_time("Marathon", fitness.DISTANCES["Marathon"], 5 * 3600,
                         "2026-10-01", db_path=self.path)

    def test_adding_a_sooner_race_switches_the_plan(self):
        self.post("/plan/generate")
        old = plan_store.plan_goal_id(self.path)
        page = self.text(self.post("/goals/add", {
            "kind": "race", "name": "Winter Half", "distance":
            "Half Marathon", "date": "2027-02-20", "time": "2:05:00"}))
        self.assertIn("Switch your training plan?", page)
        self.assertEqual(plan_store.plan_goal_id(self.path), old)   # waits
        page = self.text(self.post("/plan/switch"))
        self.assertIn("Your plan now follows", page)
        self.assertNotEqual(plan_store.plan_goal_id(self.path), old)
        plan = self.text(self.client.get("/plan"))
        self.assertIn("Winter Half", plan)
        self.assertIn("Training for Winter Half", plan)

    def test_dashboard_and_header_follow_the_new_goal(self):
        self.post("/goals/add", {
            "kind": "race", "name": "Winter Marathon",
            "distance": "Marathon", "date": "2027-03-27", "time": ""})
        page = self.text(self.client.get("/"))
        self.assertIn("Winter Marathon", page)
        self.assertIn("Predicted marathon", page)
        self.assertNotIn("Gap to goal", page)            # no goal time

    def test_each_page_renders_for_a_marathon_and_a_maintenance_goal(self):
        self.post("/goals/add", {
            "kind": "race", "name": "Marathon", "distance": "Marathon",
            "date": "2027-04-04", "time": "4:15:00"})
        self.post("/plan/generate")
        for url in ("/", "/plan", "/goals", "/best-times", "/charts",
                    "/race-day", "/fueling", "/log", "/plan-changes"):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)
        race = self.text(self.client.get("/race-day"))
        self.assertIn("4:15:00", race)
        self.assertNotIn("4,200 ft", race)                 # Salt Lake tip
        for name in ("mileage", "pace", "predicted", "fueling"):
            image = self.client.get(f"/charts/{name}.png")
            self.assertEqual(image.status_code, 200, name)
            self.assertTrue(image.data.startswith(b"\x89PNG"))

    def test_maintenance_after_the_race(self):
        self.post("/plan/generate")
        self.post("/goals/add", {"kind": "maintain", "name": "Stay fit",
                                 "weekly": "20"})
        self.app.config["TODAY"] = date(2027, 4, 26)
        page = self.text(self.client.get("/plan"))
        self.assertIn("Maintaining fitness", page)
        self.assertEqual(db.get_plan_weeks(self.path)[0]["phase"], "maintain")
        for url in ("/", "/plan", "/charts", "/race-day", "/best-times"):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        self.assertIn("Race Day plans appear when you have a race goal",
                      self.text(self.client.get("/race-day")))

    def test_no_goals_at_all(self):
        self.client.get("/goals")
        for goal in db.get_goals(self.path):
            self.post(f"/goals/{goal['id']}/delete")
        for url in ("/", "/plan", "/goals", "/best-times", "/charts",
                    "/race-day", "/fueling", "/plan-changes"):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        self.assertIn("Add a goal", self.text(self.client.get("/plan")))

    def test_mismatch_notice_without_best_times(self):
        self.post("/plan/generate")
        for r in db.get_best_times(self.path):
            db.delete_best_time(r["id"], self.path)
        page = self.text(self.post("/goals/add", {
            "kind": "race", "name": "Winter Half", "distance":
            "Half Marathon", "date": "2027-02-20", "time": ""}))
        self.assertIn("Switch your training plan?", page)
        page = self.text(self.post("/plan/switch"))
        self.assertIn("Add at least one race result", page)
        # the plan is untouched and the banner still offers the switch
        self.assertIn("Review the switch", page)

    def test_short_notice_note_on_the_plan_page(self):
        self.post("/goals/add", {
            "kind": "race", "name": "Turkey 10K", "distance": "10K",
            "date": "2026-12-20", "time": ""})
        db.update_goal(db.get_goals(self.path)[0]["id"], db_path=self.path,
                       status="archived")
        self.post("/plan/generate")
        self.assertIn("short-notice plan", self.text(self.client.get("/plan")))


if __name__ == "__main__":
    unittest.main()
