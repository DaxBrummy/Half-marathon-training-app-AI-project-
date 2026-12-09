"""
Tests for dashboard.py (what the Dashboard screen shows).

Run from the project folder with:   python -m unittest tests.test_dashboard -v
"""

import os
import tempfile
import unittest
from datetime import date

import dashboard
import db
import fitness
import plan_store

START = "2026-11-16"
RACE = "2027-04-24"
MARATHON = fitness.DISTANCES["Marathon"]
FIRST_MONDAY = date(2026, 11, 16)


class DashboardTestCase(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        db.init_db(self.path)
        db.save_profile("SLC Half", RACE, 7200, START, db_path=self.path)

    def tearDown(self):
        os.remove(self.path)

    def add_result(self):
        db.add_best_time("Marathon", MARATHON, 18000, "2026-10-18",
                         db_path=self.path)

    def make_plan(self):
        self.add_result()
        plan_store.generate_and_apply(today=FIRST_MONDAY, db_path=self.path)

    def build(self, today):
        return dashboard.build_dashboard(today, self.path)

    def workout_on(self, iso):
        return db.get_workouts(iso, iso, self.path)[0]


class WordingTests(unittest.TestCase):
    def test_countdown_text(self):
        self.assertEqual(dashboard.countdown_text(162), "162 days to go")
        self.assertEqual(dashboard.countdown_text(2), "2 days to go")
        self.assertEqual(dashboard.countdown_text(1), "Tomorrow!")
        self.assertEqual(dashboard.countdown_text(0), "Race day!")
        self.assertEqual(dashboard.countdown_text(-3), "Race complete")

    def test_gap_text(self):
        self.assertIn("Best Times",
                      dashboard.gap_text({"has_data": False}))
        self.assertEqual(
            dashboard.gap_text({"has_data": True, "gap_seconds": 1433}),
            "23:53 to find")
        self.assertEqual(
            dashboard.gap_text({"has_data": True, "gap_seconds": -300}),
            "Ahead of goal by 5:00")
        self.assertEqual(
            dashboard.gap_text({"has_data": True, "gap_seconds": 0}),
            "Right on goal")

    def test_workout_headline(self):
        self.assertEqual(dashboard.workout_headline(
            {"workout_type": "easy", "distance_miles": 3.5}),
            "Easy run - 3.5 mi")
        self.assertEqual(dashboard.workout_headline(
            {"workout_type": "rest", "distance_miles": None}), "Rest day")


class NoPlanTests(DashboardTestCase):
    def test_no_plan_yet(self):
        d = self.build(date(2026, 11, 13))
        self.assertEqual(d["state"], "no_plan")
        self.assertIsNone(d["week"])
        self.assertEqual(d["week_days"], [])
        self.assertEqual(d["today_items"], [])
        self.assertIsNone(d["next_workout"])

    def test_race_countdown_works_without_a_plan(self):
        d = self.build(date(2026, 11, 13))
        self.assertEqual(d["race"]["days_left"], 162)
        self.assertEqual(d["race"]["countdown"], "162 days to go")
        self.assertEqual(d["race"]["weeks_left"], 23)

    def test_fitness_and_changes_without_a_plan(self):
        d = self.build(date(2026, 11, 13))
        self.assertFalse(d["fitness"]["has_data"])
        self.assertEqual(d["unseen_changes"], 0)
        self.add_result()
        d = self.build(date(2026, 11, 13))
        self.assertAlmostEqual(d["fitness"]["predicted_half_seconds"], 8633,
                               delta=10)
        self.assertEqual(d["gap_text"], "23:53 to find")
        self.assertEqual(d["goal_seconds"], 7200)


class BeforePlanTests(DashboardTestCase):
    def test_plan_exists_but_has_not_started(self):
        self.make_plan()
        d = self.build(date(2026, 11, 13))             # Friday before week 1
        self.assertEqual(d["state"], "before_plan")
        self.assertEqual(d["week"]["week_number"], 1)
        self.assertEqual(len(d["week_days"]), 7)
        self.assertEqual(d["today_items"], [])         # nothing "today" yet
        self.assertEqual(d["next_workout"]["date"], "2026-11-16")


class ActiveTests(DashboardTestCase):
    def setUp(self):
        super().setUp()
        self.make_plan()

    def test_wednesday_of_week_1(self):
        d = self.build(date(2026, 11, 18))
        self.assertEqual(d["state"], "active")
        self.assertEqual(d["week"]["week_number"], 1)
        self.assertEqual(d["week"]["total_weeks"], 23)
        self.assertEqual(d["week"]["phase"], "recovery")
        self.assertEqual(d["week"]["start"], date(2026, 11, 16))
        self.assertEqual(d["week"]["end"], date(2026, 11, 22))

    def test_week_days_cover_monday_to_sunday(self):
        d = self.build(date(2026, 11, 18))
        self.assertEqual([x["date"].weekday() for x in d["week_days"]],
                         list(range(7)))
        self.assertTrue(all(x["workout"] is not None
                            for x in d["week_days"]))

    def test_statuses_across_the_week(self):
        d = self.build(date(2026, 11, 18))              # Wednesday
        status = {x["date"].strftime("%a"): x["status"]
                  for x in d["week_days"]}
        self.assertEqual(status["Mon"], "missed")
        self.assertEqual(status["Wed"], "today")
        self.assertEqual(status["Sat"], "upcoming")
        self.assertEqual(status["Sun"], "rest")

    def test_today_item_is_todays_workout(self):
        d = self.build(date(2026, 11, 18))
        self.assertEqual(len(d["today_items"]), 1)
        item = d["today_items"][0]
        self.assertEqual(item["workout"]["date"], "2026-11-18")
        self.assertEqual(item["status"], "today")
        self.assertIsNone(item["log"])

    def test_logging_the_workout_marks_it_done(self):
        todays = self.workout_on("2026-11-18")
        db.add_run_log("2026-11-18", todays["workout_type"], 2.5, 1900,
                       workout_id=todays["id"], db_path=self.path)
        d = self.build(date(2026, 11, 18))
        item = d["today_items"][0]
        self.assertEqual(item["status"], "done")
        self.assertEqual(item["log"]["distance_miles"], 2.5)
        self.assertEqual(d["week_stats"]["workouts_done"], 1)
        self.assertAlmostEqual(d["week_stats"]["actual_miles"], 2.5)

    def test_a_run_on_a_rest_day_is_listed_separately(self):
        db.add_run_log("2026-11-22", "easy", 3.0, 1800, db_path=self.path)
        d = self.build(date(2026, 11, 22))
        self.assertEqual(len(d["extra_logs_today"]), 1)
        self.assertEqual(d["today_items"][0]["status"], "rest")

    def test_a_different_kind_of_run_still_counts_for_the_day(self):
        db.add_run_log("2026-11-18", "tempo", 3.0, 1800, db_path=self.path)
        d = self.build(date(2026, 11, 18))
        self.assertEqual(d["today_items"][0]["status"], "done")
        self.assertEqual(d["extra_logs_today"], [])

    def test_week_stats_match_the_week(self):
        d = self.build(date(2026, 11, 18))
        stats = d["week_stats"]
        self.assertEqual(stats["planned_miles"], 12.0)
        self.assertEqual(stats["workouts_missed"], 2)   # Mon run, Tue cross

    def test_rest_day_is_shown_as_todays_item(self):
        d = self.build(date(2026, 11, 22))              # Sunday = rest
        self.assertEqual(d["today_items"][0]["workout"]["workout_type"],
                         "rest")
        self.assertEqual(d["today_items"][0]["status"], "rest")

    def test_next_workout_skips_rest_days(self):
        d = self.build(date(2026, 11, 21))              # Saturday (long run)
        self.assertEqual(d["next_workout"]["date"], "2026-11-23")  # skip Sunday

    def test_next_workout_skips_completed_ones(self):
        tomorrow = self.workout_on("2026-11-19")
        db.add_run_log("2026-11-19", tomorrow["workout_type"], 2.0, 1500,
                       workout_id=tomorrow["id"], db_path=self.path)
        d = self.build(date(2026, 11, 18))
        self.assertEqual(d["next_workout"]["date"], "2026-11-20")

    def test_last_log_is_the_most_recent_run(self):
        self.assertIsNone(self.build(date(2026, 11, 18))["last_log"])
        db.add_run_log("2026-11-16", "easy", 2.5, 1900, db_path=self.path)
        db.add_run_log("2026-11-17", "easy", 3.0, 2300, db_path=self.path)
        self.assertEqual(self.build(date(2026, 11, 18))["last_log"]["date"],
                         "2026-11-17")

    def test_cutback_week_is_flagged(self):
        d = self.build(date(2026, 12, 8))               # week 4
        self.assertEqual(d["week"]["week_number"], 4)
        self.assertTrue(d["week"]["is_cutback"])
        self.assertFalse(self.build(date(2026, 11, 18))["week"]["is_cutback"])

    def test_week_setup_text_follows_weekly_setup(self):
        plan_store.apply_week_setup(1, 6, None, today=date(2026, 11, 16),
                                    db_path=self.path)
        d = self.build(date(2026, 11, 18))
        self.assertIn("Long run: Sun", d["week"]["setup_text"])

    def test_unseen_plan_changes_are_counted(self):
        db.add_plan_change("k1", "new_best_time", "t", "r", "{}", "{}", "",
                           None, self.path)
        seen = db.add_plan_change("k2", "high_hr", "t", "r", "{}", "{}", "",
                                  None, self.path)
        db.mark_plan_changes_seen(self.path)
        db.add_plan_change("k3", "high_hr", "t", "r", "{}", "{}", "",
                           None, self.path)
        self.assertEqual(self.build(date(2026, 11, 18))["unseen_changes"], 1)

    def test_race_week_and_race_day(self):
        d = self.build(date(2027, 4, 24))
        self.assertEqual(d["state"], "active")
        self.assertEqual(d["week"]["week_number"], 23)
        self.assertEqual(d["race"]["countdown"], "Race day!")
        self.assertEqual(d["today_items"][0]["workout"]["workout_type"],
                         "race")


class AfterRaceTests(DashboardTestCase):
    def test_after_the_race(self):
        self.make_plan()
        d = self.build(date(2027, 4, 25))
        self.assertEqual(d["state"], "after_race")
        self.assertEqual(d["race"]["countdown"], "Race complete")
        self.assertEqual(d["week"]["week_number"], 23)
        self.assertEqual(d["today_items"], [])
        self.assertIsNone(d["next_workout"])


if __name__ == "__main__":
    unittest.main()


class CardWordingTests(DashboardTestCase):
    def test_no_plan_card(self):
        card = dashboard.today_card(self.build(date(2026, 11, 13)))
        self.assertEqual(card["headline"], "No training plan yet")
        self.assertIn("Generate my plan", card["detail"])

    def test_before_plan_card(self):
        self.make_plan()
        card = dashboard.today_card(self.build(date(2026, 11, 13)))
        self.assertEqual(card["headline"], "Your plan starts Monday, Nov 16")
        self.assertIn("in 3 days", card["detail"])
        self.assertEqual(card["next"],
                         "Up next: Easy run - 2.5 mi on Mon Nov 16")

    def test_after_race_card(self):
        self.make_plan()
        card = dashboard.today_card(self.build(date(2027, 4, 25)))
        self.assertEqual(card["headline"], "Race complete!")

    def test_todo_card_for_a_run(self):
        self.make_plan()
        card = dashboard.today_card(self.build(date(2026, 11, 18)))
        self.assertEqual(card["headline"], "Easy run - 2.5 mi")
        self.assertEqual((card["status"], card["tag"]), ("To do", "today"))
        self.assertIn("Target pace: 12:44/mi", card["detail"])
        self.assertEqual(card["next"],
                         "Up next: Strength on Thu Nov 19")

    def test_done_card_shows_what_you_ran(self):
        self.make_plan()
        todays = self.workout_on("2026-11-18")
        db.add_run_log("2026-11-18", "easy", 2.5, 1900,
                       workout_id=todays["id"], db_path=self.path)
        card = dashboard.today_card(self.build(date(2026, 11, 18)))
        self.assertEqual((card["status"], card["tag"]), ("✓ Done", "done"))
        self.assertIn("You ran 2.50 mi @ 12:40", card["detail"])

    def test_rest_card(self):
        self.make_plan()
        card = dashboard.today_card(self.build(date(2026, 11, 22)))
        self.assertEqual(card["headline"], "Rest day")
        self.assertEqual(card["tag"], "rest")

    def test_other_workouts_today_are_not_listed_on_the_card(self):
        self.make_plan()
        db.add_run_log("2026-11-18", "easy", 2.5, 1900, db_path=self.path)
        db.add_run_log("2026-11-18", "tempo", 3.0, 1800, db_path=self.path)
        card = dashboard.today_card(self.build(date(2026, 11, 18)))
        self.assertEqual(card["also"], "")
        self.assertIn("You ran 2.50 mi", card["detail"])

    def test_nothing_planned_card(self):
        self.make_plan()
        with db.connect(self.path) as conn:
            conn.execute("DELETE FROM workouts WHERE date = '2026-11-18'")
        card = dashboard.today_card(self.build(date(2026, 11, 18)))
        self.assertEqual(card["headline"], "Nothing planned today")

    def test_outlook_lines(self):
        d = self.build(date(2026, 11, 13))
        self.assertIn("predicted finish time",
                      dashboard.outlook_lines(d)[0][1])
        self.add_result()
        lines = dict(dashboard.outlook_lines(self.build(date(2026, 11, 13))))
        self.assertEqual(lines["Predicted half"], "2:23:53  (10:59/mi)")
        self.assertEqual(lines["Goal"], "2:00:00  (9:09/mi)")
        self.assertEqual(lines["Gap"], "23:53 to find")
        self.assertEqual(lines["Fitness score"], "28.7 (VDOT)")
        self.assertEqual(lines["Based on"], "Marathon 5:00:00")

    def test_week_totals_text(self):
        self.assertEqual(dashboard.week_totals_text(
            self.build(date(2026, 11, 13))), "")
        self.make_plan()
        self.assertEqual(
            dashboard.week_totals_text(self.build(date(2026, 11, 18))),
            "Planned 12.0 mi   |   Logged 0.0 mi   |   Done 0 of 6")

    def test_changes_and_last_run_text(self):
        d = self.build(date(2026, 11, 18))
        self.assertEqual(dashboard.changes_text(d), "")
        self.assertEqual(dashboard.last_run_text(d), "No workouts logged yet.")
        db.add_plan_change("k1", "new_best_time", "t", "r", "{}", "{}", "",
                           None, self.path)
        db.add_run_log("2026-11-17", "easy", 3.0, 2300, db_path=self.path)
        d = self.build(date(2026, 11, 18))
        self.assertEqual(dashboard.changes_text(d),
                         "Your plan changed on its own.")
        self.assertEqual(dashboard.last_run_text(d),
                         "Last logged: Tue Nov 17, 3.00 mi @ 12:47")
