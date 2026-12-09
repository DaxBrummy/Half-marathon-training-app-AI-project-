"""Switching goals asks first, and every plan change can be undone."""

import unittest
from datetime import date

import db
import fitness
import plan_store
from tests.test_web_log import WebCase, TODAY


def winter(case):
    return case.post("/goals/add", {
        "kind": "race", "name": "Winter Half", "distance": "Half Marathon",
        "date": "2027-02-20", "time": "2:05:00"})


class SwitchConfirmTests(WebCase):
    def setUp(self):
        super().setUp()
        db.add_best_time("Marathon", fitness.DISTANCES["Marathon"], 5 * 3600,
                         "2026-10-01", db_path=self.path)
        self.post("/plan/generate")
        self.old = plan_store.plan_goal_id(self.path)

    def test_adding_a_sooner_race_goes_to_the_question(self):
        page = self.text(winter(self))
        self.assertIn("Switch your training plan?", page)
        self.assertIn("Winter Half", page)
        self.assertIn("Keep my current plan", page)
        self.assertEqual(plan_store.plan_goal_id(self.path), self.old)

    def test_keeping_the_plan_leaves_a_reminder_not_a_switch(self):
        winter(self)
        for url in ("/", "/plan", "/goals", "/log"):
            page = self.text(self.client.get(url))
            self.assertIn("Review the switch", page, url)
        self.assertEqual(plan_store.plan_goal_id(self.path), self.old)

    def test_visiting_pages_never_switches_by_itself(self):
        winter(self)
        for _ in range(3):
            self.client.get("/")
        self.assertEqual(plan_store.plan_goal_id(self.path), self.old)

    def test_rebuild_while_a_switch_is_pending_asks_instead(self):
        winter(self)
        page = self.text(self.post("/plan/rebuild"))
        self.assertIn("Switch your training plan?", page)
        self.assertEqual(plan_store.plan_goal_id(self.path), self.old)

    def test_confirming_switches_and_keeps_history(self):
        db.add_run_log("2026-11-17", "easy", 3.0, 1800, db_path=self.path)
        winter(self)
        page = self.text(self.post("/plan/switch"))
        self.assertIn("Your plan now follows", page)
        self.assertNotEqual(plan_store.plan_goal_id(self.path), self.old)
        self.assertEqual(len(db.get_run_logs(db_path=self.path)), 1)

    def test_switch_page_when_nothing_to_switch(self):
        page = self.text(self.client.get("/plan/switch", follow_redirects=True))
        self.assertIn("already follows", page)

    def test_finished_race_moves_on_by_itself(self):
        db.add_goal("Stay fit", "maintain", target_weekly_miles=20,
                    db_path=self.path)
        self.app.config["TODAY"] = date(2027, 4, 26)    # SLC half is over
        self.client.get("/")
        self.assertNotEqual(plan_store.plan_goal_id(self.path), self.old)

    def test_deleted_goal_moves_on_by_itself(self):
        second = winter(self) and db.get_goals(self.path)[-1]["id"]
        self.post("/plan/switch")
        self.post(f"/goals/{self.old}/delete")           # old plan's goal
        self.assertEqual(plan_store.plan_goal_id(self.path), second)


class UndoTests(WebCase):
    def setUp(self):
        super().setUp()
        db.add_best_time("Marathon", fitness.DISTANCES["Marathon"], 5 * 3600,
                         "2026-10-01", db_path=self.path)
        self.post("/plan/generate")
        self.old = plan_store.plan_goal_id(self.path)

    def shape(self):
        return ([(w["id"], w["week_number"], w["phase"], w["target_miles"])
                 for w in db.get_plan_weeks(self.path, include_archived=True)],
                [(w["id"], w["date"], w["workout_type"], w["distance_miles"])
                 for w in db.get_workouts(db_path=self.path)])

    def test_first_plan_has_nothing_to_undo(self):
        self.assertIsNone(plan_store.undo_info(TODAY, self.path))
        self.assertNotIn("Undo", self.text(self.client.get("/plan")))

    def test_undo_restores_the_old_plan_exactly(self):
        before = self.shape()
        winter(self)
        self.post("/plan/switch")
        self.assertNotEqual(self.shape(), before)
        page = self.text(self.client.get("/plan"))
        self.assertIn("switched to", page)
        self.assertIn("/plan/undo", page)
        self.assertIn("Undo the plan change?",
                      self.text(self.client.get("/plan/undo")))
        self.post("/plan/undo")
        self.assertEqual(self.shape(), before)
        self.assertEqual(plan_store.plan_goal_id(self.path), self.old)
        self.assertIsNone(plan_store.undo_info(TODAY, self.path))

    def test_undo_after_a_switch_asks_about_switching_again(self):
        winter(self)
        self.post("/plan/switch")
        self.post("/plan/undo")
        self.assertIn("Review the switch",
                      self.text(self.client.get("/plan")))

    def test_logged_runs_survive_and_stay_linked(self):
        db.add_run_log("2026-11-18", "easy", 2.5, 1800, db_path=self.path)
        plan_store.generate_and_apply(date(2026, 11, 19), self.path)
        linked = db.get_run_logs(db_path=self.path)[0]["workout_id"]
        self.assertIsNotNone(linked)
        winter(self)
        self.post("/plan/switch")
        self.post("/plan/undo")
        logs = db.get_run_logs(db_path=self.path)
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["workout_id"], linked)

    def test_rebuild_can_be_undone(self):
        before = self.shape()
        self.post("/plan/rebuild")
        self.assertIn("rebuilt", self.text(self.client.get("/plan")))
        self.post("/plan/undo")
        self.assertEqual(self.shape(), before)

    def test_dismiss_removes_the_bar(self):
        self.post("/plan/rebuild")
        self.post("/plan/undo/dismiss")
        self.assertNotIn("/plan/undo", self.text(self.client.get("/plan")))
        self.assertIsNone(plan_store.undo_info(TODAY, self.path))

    def test_undo_expires_after_two_weeks(self):
        self.post("/plan/rebuild")
        self.assertIsNotNone(plan_store.undo_info(TODAY, self.path))
        later = date(2026, 12, 5)
        self.assertIsNone(plan_store.undo_info(later, self.path))
        self.assertIsNone(db.get_plan_snapshot(self.path))
        self.assertIn("nothing to undo", self.text(
            self.client.get("/plan/undo", follow_redirects=True)).lower())

    def test_only_the_latest_change_is_kept(self):
        self.post("/plan/rebuild")
        winter(self)
        self.post("/plan/switch")
        self.assertIn("switched to",
                      plan_store.undo_info(TODAY, self.path)["summary"])

    def test_routine_upkeep_does_not_replace_the_undo(self):
        winter(self)
        self.post("/plan/switch")
        plan_store.maintain_upkeep(TODAY, self.path)
        self.assertIn("switched to",
                      plan_store.undo_info(TODAY, self.path)["summary"])

    def test_undo_needs_a_valid_form(self):
        self.post("/plan/rebuild")
        response = self.client.post("/plan/undo", data={})
        self.assertEqual(response.status_code, 400)


class FreshInstallTests(unittest.TestCase):
    """A brand-new database has no profile row; switching must still work."""

    def test_switch_and_undo_work_without_an_old_profile(self):
        import os, tempfile
        from webapp import create_app
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            db.init_db(path)
            db.add_best_time("Marathon", fitness.DISTANCES["Marathon"],
                             5 * 3600, "2026-10-01", db_path=path)
            first = db.add_goal("Spring Half", "race", "Half Marathon",
                                13.109, "2027-04-24", 7200, None, 0,
                                db_path=path)
            plan_store.generate_and_apply(TODAY, path)
            self.assertEqual(plan_store.plan_goal_id(path), first)
            self.assertIsNotNone(db.get_profile(path)["plan_vdot"])
            second = db.add_goal("Winter Half", "race", "Half Marathon",
                                 13.109, "2027-02-20", 7200, None, 0,
                                 db_path=path)
            mismatch = plan_store.plan_mismatch(TODAY, path)
            self.assertTrue(plan_store.switch_needs_confirmation(mismatch,
                                                                 TODAY))
            self.assertIsNone(plan_store.follow_goals(TODAY, path))
            plan_store.generate_and_apply(TODAY, path, confirmed=True)
            self.assertEqual(plan_store.plan_goal_id(path), second)
            # the empty profile row is not turned into a goal
            self.assertEqual(len(db.get_goals(path)), 2)
            app = create_app(path)
            app.config["TODAY"] = TODAY
            self.assertEqual(app.test_client().get("/").status_code, 200)
        finally:
            os.remove(path)


if __name__ == "__main__":
    unittest.main()
