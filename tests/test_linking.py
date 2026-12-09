"""Tests for counting a logged run as the day's planned workout
(plan_store.link_logs_to_workouts) and showing it under "What you did"."""

import unittest
from datetime import date

import db
import fitness
import plan_store
from tests.test_web_log import WebCase

MON, TUE, WED, SAT, SUN = ("2026-11-16", "2026-11-17", "2026-11-18",
                           "2026-11-21", "2026-11-22")


class LinkCase(WebCase):
    """A real plan starting Mon Nov 16 (Mon easy, Tue cross, Wed easy,
    Thu strength, Fri easy, Sat long, Sun rest)."""

    def setUp(self):
        super().setUp()
        db.add_best_time("Marathon", fitness.DISTANCES["Marathon"], 18000,
                         "2026-10-18", db_path=self.path)
        plan_store.generate_and_apply(today=date(2026, 11, 16),
                                      db_path=self.path)

    def planned(self, iso):
        return db.get_workouts(iso, iso, self.path)[0]

    def log(self, iso, kind, miles, minutes=None):
        return db.add_run_log(iso, kind, miles, int((minutes or miles * 10) * 60),
                              db_path=self.path)

    def link_of(self, log_id):
        return {l["id"]: l["workout_id"] for l in self.logs()}[log_id]


class LinkingTests(LinkCase):
    def test_a_different_kind_of_run_counts_for_the_day(self):
        monday = self.planned(MON)
        log_id = self.log(MON, "tempo", 2.53, 22.8)
        plan_store.link_logs_to_workouts(self.path)
        self.assertEqual(self.link_of(log_id), monday["id"])

    def test_editing_the_plan_afterwards_links_it(self):
        """The case that went wrong: the run was logged, THEN the planned
        workout was changed to a matching type."""
        monday = self.planned(MON)
        log_id = self.log(MON, "tempo", 2.53, 22.8)
        plan_store.link_logs_to_workouts(self.path)
        plan_store.edit_workout(monday["id"], {"workout_type": "tempo",
                                               "distance_miles": 2.5,
                                               "target_pace_secs": 677,
                                               "description": "Tempo"},
                                db_path=self.path)
        self.assertEqual(self.link_of(log_id), monday["id"])

    def test_two_runs_the_closest_one_counts(self):
        monday = self.planned(MON)            # an easy run in the plan
        near = self.log(MON, "easy", monday["distance_miles"] + 0.1)
        far = self.log(MON, "long", 8.0)
        plan_store.link_logs_to_workouts(self.path)
        self.assertEqual(self.link_of(near), monday["id"])
        self.assertIsNone(self.link_of(far))

    def test_a_closer_second_run_takes_over(self):
        monday = self.planned(MON)
        first = self.log(MON, "easy", 6.0)
        plan_store.link_logs_to_workouts(self.path)
        self.assertEqual(self.link_of(first), monday["id"])
        closer = self.log(MON, "easy", monday["distance_miles"])
        plan_store.link_logs_to_workouts(self.path)
        self.assertEqual(self.link_of(closer), monday["id"])
        self.assertIsNone(self.link_of(first))

    def test_same_kind_beats_nearer_miles(self):
        monday = self.planned(MON)
        wrong_kind = self.log(MON, "tempo", monday["distance_miles"])
        right_kind = self.log(MON, "easy", monday["distance_miles"] + 1)
        plan_store.link_logs_to_workouts(self.path)
        self.assertEqual(self.link_of(right_kind), monday["id"])
        self.assertIsNone(self.link_of(wrong_kind))

    def test_deleting_the_counted_run_promotes_the_other(self):
        monday = self.planned(MON)
        a = self.log(MON, "easy", monday["distance_miles"])
        b = self.log(MON, "easy", 7.0)
        plan_store.link_logs_to_workouts(self.path)
        self.assertEqual(self.link_of(a), monday["id"])
        db.delete_run_log(a, self.path)
        plan_store.link_logs_to_workouts(self.path)
        self.assertEqual(self.link_of(b), monday["id"])

    def test_a_rest_day_takes_nothing_but_a_strength_day_takes_any_workout(self):
        rest = self.log(SUN, "easy", 3.0)
        strength_day = self.planned("2026-11-19")
        self.assertEqual(strength_day["workout_type"], "strength")
        run = self.log("2026-11-19", "easy", 3.0)
        plan_store.link_logs_to_workouts(self.path)
        self.assertIsNone(self.link_of(rest))
        self.assertEqual(self.link_of(run), strength_day["id"])

    def test_a_cross_training_day_is_done_by_any_recorded_workout(self):
        cross_day = self.planned(TUE)
        ride = db.add_run_log(TUE, "cross", 0, 3600, db_path=self.path)
        plan_store.link_logs_to_workouts(self.path)
        self.assertEqual(self.link_of(ride), cross_day["id"])

    def test_the_same_kind_of_workout_is_preferred(self):
        strength_day = self.planned("2026-11-19")
        run = self.log("2026-11-19", "easy", 3.0)
        lift = db.add_run_log("2026-11-19", "strength", 0, 1800,
                              db_path=self.path)
        plan_store.link_logs_to_workouts(self.path)
        self.assertEqual(self.link_of(lift), strength_day["id"])
        self.assertIsNone(self.link_of(run))

    def test_a_strength_log_counts_for_the_strength_day(self):
        strength_day = self.planned("2026-11-19")
        log_id = db.add_run_log("2026-11-19", "strength", 0, 1800,
                                db_path=self.path)
        plan_store.link_logs_to_workouts(self.path)
        self.assertEqual(self.link_of(log_id), strength_day["id"])

    def test_a_run_on_another_day_never_links(self):
        log_id = self.log("2026-11-12", "easy", 3.0)  # no workout that day
        plan_store.link_logs_to_workouts(self.path)
        self.assertIsNone(self.link_of(log_id))

    def test_repeat_calls_change_nothing(self):
        self.log(MON, "tempo", 2.5)
        self.assertEqual(plan_store.link_logs_to_workouts(self.path), 1)
        self.assertEqual(plan_store.link_logs_to_workouts(self.path), 0)


class PagesTests(LinkCase):
    def test_dashboard_shows_the_run_as_done_and_under_what_you_did(self):
        self.log(MON, "tempo", 2.53, 22.8)                 # not linked yet
        self.app.config["TODAY"] = date(2026, 11, 16)
        page = self.text(self.client.get("/"))
        self.assertIn("2.53 mi @ 9:0", page)
        self.assertNotIn("Also logged today", page)
        self.assertIn("Done", page)
        self.assertEqual(self.logs()[0]["workout_id"], self.planned(MON)["id"])

    def test_dashboard_lists_runs_on_a_rest_day_in_what_you_did(self):
        self.log(SUN, "easy", 3.0, 36)
        self.app.config["TODAY"] = date(2026, 11, 22)
        page = self.text(self.client.get("/"))
        self.assertIn("3.00 mi @ 12:00", page)

    def test_dashboard_names_the_counted_run_and_lists_the_other_under_also(self):
        monday = self.planned(MON)
        self.log(MON, "easy", monday["distance_miles"], 30)
        self.log(MON, "easy", 1.0, 11)
        self.app.config["TODAY"] = date(2026, 11, 16)
        page = self.text(self.client.get("/"))
        # the run that counts for the plan is "You did"; the short extra run
        # is still shown, but as an extra, and the day is Done once
        self.assertIn("You did:", page)
        self.assertEqual(page.count("You did:"), 1)
        self.assertIn("Also that day:", page)
        self.assertIn("1.00 mi @ 11:00", page)
        self.assertIn("Done 1 of 6", page)
        # ...and both are in the Training Log
        self.assertIn("1.00", self.text(self.client.get("/log")))

    def test_plan_page_shows_a_run_done_on_a_cross_training_day(self):
        self.log(TUE, "easy", 3.1, 31)
        page = self.text(self.client.get("/plan"))
        self.assertIn("3.10 mi @ 10:00", page)

    def test_logging_on_the_page_counts_it(self):
        monday = self.planned(MON)
        self.post("/log", self.run_form(date=MON, type="tempo", distance="2.5",
                                        time="30:00", hr="", notes=""))
        self.assertEqual(self.logs()[0]["workout_id"], monday["id"])

    def test_editing_a_logged_runs_date_relinks_it(self):
        monday = self.planned(MON)
        self.post("/log", self.run_form(date=MON, type="easy", distance="2.5",
                                        time="30:00", hr="", notes=""))
        log_id = self.logs()[0]["id"]
        self.assertEqual(self.logs()[0]["workout_id"], monday["id"])
        self.post(f"/log/edit/{log_id}",
                  self.run_form(date=WED, type="easy", distance="2.5",
                                time="30:00", hr="", notes=""))
        self.assertEqual(self.logs()[0]["workout_id"], self.planned(WED)["id"])


if __name__ == "__main__":
    unittest.main()
