"""'I'm sick / traveling': days off and easing back."""

import unittest
from datetime import date

import db
import fitness
import plan_store
import timeoff
from tests.test_web_log import WebCase, TODAY


def period(kind, start, end):
    return {"kind": kind, "start_date": start, "end_date": end}


class RuleTests(unittest.TestCase):
    def test_ease_lengths(self):
        self.assertEqual(timeoff.ease_days("sick", 3), 3)
        self.assertEqual(timeoff.ease_days("sick", 20), 7)
        self.assertEqual(timeoff.ease_days("travel", 6), 3)
        self.assertEqual(timeoff.ease_days("travel", 1), 0)
        self.assertEqual(timeoff.ease_days("break", 8), 4)

    def test_validation(self):
        t = date(2026, 11, 18)
        self.assertEqual(timeoff.validate("sick", "2026-11-18", "2026-11-20", t)[0], "sick")
        for args in (("nope", "2026-11-18", "2026-11-19"),
                     ("sick", "x", "2026-11-19"),
                     ("sick", "2026-11-20", "2026-11-19"),
                     ("sick", "2026-11-01", "2027-01-05"),
                     ("sick", "2026-10-01", "2026-10-03"),
                     ("sick", "2028-01-01", "2028-01-02")):
            with self.assertRaises(ValueError, msg=args):
                timeoff.validate(*args, today=t)

    def test_description_and_note(self):
        p = period("sick", "2026-11-18", "2026-11-20")
        self.assertEqual(timeoff.describe(p),
                         "Sick or injured: Nov 18 – 20".replace("20", "Nov 20")
                         + " · easing back Nov 21 – Nov 23")
        self.assertIn("through Nov 20", timeoff.current_note([p], date(2026, 11, 19)))
        self.assertIn("Easing back", timeoff.current_note([p], date(2026, 11, 22)))
        self.assertEqual(timeoff.current_note([p], date(2026, 12, 1)), "")


class PlanTests(WebCase):
    def setUp(self):
        super().setUp()
        db.add_best_time("Marathon", fitness.DISTANCES["Marathon"], 5 * 3600,
                         "2026-10-01", db_path=self.path)
        self.post("/plan/generate")

    def workouts(self):
        return {w["date"]: w for w in db.get_workouts(db_path=self.path)}

    def test_days_off_become_rest_and_easing_follows(self):
        before = self.workouts()
        self.post("/plan/time-off", {"kind": "sick", "start": "2026-11-18",
                                     "end": "2026-11-20"})
        after = self.workouts()
        for day in ("2026-11-18", "2026-11-19", "2026-11-20"):
            self.assertEqual(after[day]["workout_type"], "rest", day)
        # Nov 21 (Sat) was the long run; it is shorter and marked as easing back
        self.assertLess(after["2026-11-21"]["distance_miles"],
                        before["2026-11-21"]["distance_miles"])
        self.assertIn("Easing back", after["2026-11-21"]["description"])
        # well after the easing window nothing changed
        self.assertEqual(after["2026-12-12"]["distance_miles"],
                         before["2026-12-12"]["distance_miles"])

    def test_hard_workouts_become_easy_runs_when_easing(self):
        self.post("/plan/time-off", {"kind": "sick", "start": "2026-11-18",
                                     "end": "2026-11-18"})
        plan = [{"workouts": [{"date": "2026-11-19", "workout_type": "tempo",
                               "distance_miles": 5.0, "target_pace_secs": 500,
                               "description": "Tempo."}],
                 "target_miles": 5.0}]
        timeoff.apply_time_off(plan, [period("sick", "2026-11-18", "2026-11-18")],
                               30.0)
        w = plan[0]["workouts"][0]
        self.assertEqual(w["workout_type"], "easy")
        self.assertEqual(w["distance_miles"], 3.5)
        self.assertTrue(w["description"].startswith("Easing back"))
        self.assertEqual(plan[0]["target_miles"], 3.5)

    def test_races_are_never_removed(self):
        plan = [{"workouts": [{"date": "2026-11-19", "workout_type": "race",
                               "distance_miles": 6.2, "target_pace_secs": 480,
                               "description": "Race."}], "target_miles": 6.2}]
        timeoff.apply_time_off(plan, [period("sick", "2026-11-19", "2026-11-19")],
                               30.0)
        self.assertEqual(plan[0]["workouts"][0]["workout_type"], "race")

    def test_survives_rebuild_and_cancel_restores(self):
        before = self.workouts()
        self.post("/plan/time-off", {"kind": "travel", "start": "2026-11-19",
                                     "end": "2026-11-23"})
        self.assertEqual(self.workouts()["2026-11-20"]["workout_type"], "rest")
        self.post("/plan/rebuild")
        self.assertEqual(self.workouts()["2026-11-20"]["workout_type"], "rest")
        period_id = db.get_time_off(self.path)[0]["id"]
        self.post(f"/plan/time-off/{period_id}/cancel")
        self.assertEqual(self.workouts()["2026-11-20"]["workout_type"],
                         before["2026-11-20"]["workout_type"])
        self.assertEqual(self.workouts()["2026-11-21"]["distance_miles"],
                         before["2026-11-21"]["distance_miles"])

    def test_logged_and_past_days_are_left_alone(self):
        db.add_run_log("2026-11-18", "easy", 2.5, 1700, db_path=self.path)
        plan_store.generate_and_apply(TODAY, self.path)      # link the run
        self.post("/plan/time-off", {"kind": "sick", "start": "2026-11-16",
                                     "end": "2026-11-18"})
        got = self.workouts()
        self.assertEqual(got["2026-11-18"]["workout_type"], "easy")   # done
        self.assertNotIn("2026-11-16", got)       # past days are never added

    def test_can_be_undone_and_shows_on_pages(self):
        self.post("/plan/time-off", {"kind": "sick", "start": "2026-11-18",
                                     "end": "2026-11-19"})
        self.assertIn("changed for time off",
                      self.text(self.client.get("/plan")))
        self.post("/plan/undo")
        self.assertEqual(self.workouts()["2026-11-18"]["workout_type"], "easy")

    def test_weekly_miles_follow_the_changes(self):
        week = lambda: db.get_plan_weeks(self.path)[0]["target_miles"]
        before = week()
        self.post("/plan/time-off", {"kind": "sick", "start": "2026-11-18",
                                     "end": "2026-11-20"})
        self.assertLess(week(), before)

    def test_dashboard_notes_and_plan_changes_not_triggered(self):
        self.post("/plan/time-off", {"kind": "sick", "start": "2026-11-17",
                                     "end": "2026-11-19"})
        page = self.text(self.client.get("/"))
        self.assertIn("Sick or injured through Nov 19", page)
        self.assertIn("Sick or traveling?", page)
        self.assertIn("Rest", page)

    def test_bad_entry_shows_a_message_and_saves_nothing(self):
        response = self.post("/plan/time-off", {
            "kind": "sick", "start": "2026-11-20", "end": "2026-11-19"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("can&#39;t be before", self.text(response))
        self.assertEqual(db.get_time_off(self.path), [])

    def test_pages_and_list(self):
        page = self.text(self.client.get("/plan/time-off"))
        self.assertIn("Sick or injured", page)
        self.assertIn("Nothing marked", page)
        self.post("/plan/time-off", {"kind": "break", "start": "2026-11-25",
                                     "end": "2026-11-27"})
        self.assertIn("Taking a break: Nov 25",
                      self.text(self.client.get("/plan/time-off")))
        self.assertIn("Sick or traveling?", self.text(self.client.get("/plan")))

    def test_without_a_plan_it_is_remembered(self):
        for w in db.get_plan_weeks(self.path):
            db.delete_plan_week(w["id"], self.path)
        page = self.text(self.post("/plan/time-off", {
            "kind": "sick", "start": "2026-11-18", "end": "2026-11-19"}))
        self.assertIn("when you make one", page)
        self.assertEqual(len(db.get_time_off(self.path)), 1)

    def test_needs_csrf(self):
        r = self.client.post("/plan/time-off", data={"kind": "sick"})
        self.assertEqual(r.status_code, 400)


if __name__ == "__main__":
    unittest.main()
