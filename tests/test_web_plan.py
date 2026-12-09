"""
Tests for the Plan and Race Day web pages.

Every form POST needs the session's CSRF token, so `post()` below adds it.
"""

import os
import tempfile
import unittest
from datetime import date

import db
import fitness
import plan_store
from webapp import create_app

TODAY = date(2026, 11, 18)          # a Wednesday in week 1 of the plan
TOKEN = "test-token"


class PlanWebCase(unittest.TestCase):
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
        data = dict(data or {}, csrf_token=TOKEN)
        return self.client.post(url, data=data, follow_redirects=follow)

    def text(self, response):
        return response.get_data(as_text=True)

    def make_plan(self):
        db.add_best_time("Marathon", fitness.DISTANCES["Marathon"], 18000,
                         "2026-10-18", db_path=self.path)
        # Built on the plan's first day, so every day of week 1 exists.
        plan_store.generate_and_apply(today=date(2026, 11, 16),
                                      db_path=self.path)

    def workout(self, day):
        return db.get_workouts(day, day, self.path)[0]


class CsrfTests(PlanWebCase):
    def test_posts_without_a_valid_token_are_refused(self):
        self.make_plan()
        for data in ({}, {"csrf_token": "wrong"}, {"csrf_token": "é"}):
            page = self.client.post("/plan/generate", data=data)
            self.assertEqual(page.status_code, 400)
            self.assertIn("expired", self.text(page))

    def test_a_fresh_client_with_no_session_is_refused(self):
        other = self.app.test_client()
        page = other.post("/plan/generate", data={"csrf_token": TOKEN})
        self.assertEqual(page.status_code, 400)

    def test_forms_contain_the_token(self):
        self.make_plan()
        page = self.client.get("/plan/rebuild")
        self.assertIn(f'value="{TOKEN}"', self.text(page))


class BuildPlanTests(PlanWebCase):
    def test_no_plan_shows_the_generate_button(self):
        page = self.text(self.client.get("/plan"))
        self.assertIn("You don't have a plan yet", page)
        self.assertIn("Generate my plan", page)

    def test_generating_without_a_result_explains_why(self):
        page = self.text(self.post("/plan/generate"))
        self.assertIn("Add at least one race result", page)

    def test_generating_builds_the_plan(self):
        db.add_best_time("Marathon", fitness.DISTANCES["Marathon"], 18000,
                         "2026-10-18", db_path=self.path)
        page = self.text(self.post("/plan/generate"))
        self.assertIn("23-week plan is ready", page)
        self.assertEqual(len(db.get_plan_weeks(self.path)), 23)
        self.assertIn("Nov 16 \u2013 22", page)

    def test_rebuild_needs_confirmation_and_keeps_edits(self):
        self.make_plan()
        monday = self.workout("2026-11-30")
        db.update_workout(monday["id"], distance_miles=1.5, db_path=self.path)
        self.assertIn("Rebuild future plan",
                      self.text(self.client.get("/plan/rebuild")))
        self.post("/plan/rebuild")
        self.assertEqual(self.workout("2026-11-30")["distance_miles"], 1.5)


class WeekViewTests(PlanWebCase):
    def test_current_week_is_shown_with_today_marked(self):
        self.make_plan()
        page = self.text(self.client.get("/plan"))
        self.assertIn("Nov 16 \u2013 22", page)
        self.assertIn("is-today", page)
        self.assertIn("Easy run", page)
        self.assertIn("Weekly setup", page)

    def test_other_weeks_and_navigation(self):
        self.make_plan()
        page = self.text(self.client.get("/plan?week=3"))
        self.assertIn("Nov 30 \u2013 Dec 6", page)
        self.assertIn('href="/plan?week=2"', page)       # previous
        self.assertIn('href="/plan?week=4"', page)       # next
        self.assertIn('href="/plan?week=1"', page)       # "This week"

    def test_first_and_last_weeks_disable_one_button(self):
        self.make_plan()
        first = self.text(self.client.get("/plan?week=1"))
        self.assertIn('class="button disabled">◀ Prev', first)
        last = self.text(self.client.get("/plan?week=23"))
        self.assertIn('class="button disabled">Next', last)

    def test_a_week_that_does_not_exist_falls_back_to_this_week(self):
        self.make_plan()
        for url in ("/plan?week=999", "/plan?week=abc", "/plan?week=-1"):
            page = self.client.get(url)
            self.assertEqual(page.status_code, 200)
            self.assertIn("Nov 16 \u2013 22", self.text(page))

    def test_done_missed_and_edited_days_are_shown(self):
        self.make_plan()
        monday = self.workout("2026-11-16")
        db.add_run_log("2026-11-16", "easy", 2.5, 1700,
                       workout_id=monday["id"], db_path=self.path)
        db.update_workout(self.workout("2026-11-18")["id"],
                          distance_miles=3.0, db_path=self.path)
        page = self.text(self.client.get("/plan?week=1"))
        self.assertIn("✓ Done", page)
        self.assertIn("2.50 mi @", page)
        self.assertIn("Easy run *", page)

    def test_long_runs_show_their_fueling_line(self):
        self.make_plan()
        # A long run of 75+ minutes: week 7 or later. Find one.
        long_run = next(w for w in db.get_workouts(db_path=self.path)
                        if w["workout_type"] == "long"
                        and w["distance_miles"] >= 8)
        weeks = db.get_plan_weeks(self.path)
        number = max(w["week_number"] for w in weeks
                     if w["start_date"] <= long_run["date"])
        page = self.text(self.client.get(f"/plan?week={number}"))
        self.assertIn("Fueling:", page)


class EditTests(PlanWebCase):
    def test_edit_form_is_prefilled(self):
        self.make_plan()
        w = self.workout("2026-11-18")
        page = self.text(self.client.get(f"/plan/edit/{w['id']}"))
        self.assertIn("Edit Wednesday, Nov 18", page)
        self.assertIn('value="2.5"', page)
        self.assertIn("<option selected>Easy run</option>", page)

    def test_a_valid_edit_is_saved_and_marked(self):
        self.make_plan()
        w = self.workout("2026-11-18")
        page = self.text(self.post(f"/plan/edit/{w['id']}", {
            "type": "Easy run", "distance": "4", "pace": "10:30",
            "description": "Relaxed"}))
        saved = self.workout("2026-11-18")
        self.assertEqual(saved["distance_miles"], 4.0)
        self.assertEqual(saved["target_pace_secs"], 630)
        self.assertEqual(saved["is_edited"], 1)
        self.assertIn("Saved Wednesday, Nov 18", page)
        self.assertIn("Nov 16 \u2013 22", page)   # back on the plan

    def test_bad_input_shows_the_reason_and_saves_nothing(self):
        self.make_plan()
        w = self.workout("2026-11-18")
        for distance, expected in (("abc", "must be a number"),
                                   ("0", "greater than zero"),
                                   ("99", "typo")):
            page = self.text(self.post(f"/plan/edit/{w['id']}", {
                "type": "Easy run", "distance": distance, "pace": "",
                "description": ""}))
            self.assertIn(expected, page)
            self.assertIn(f'value="{distance}"', page)   # what you typed stays
        self.assertEqual(self.workout("2026-11-18")["distance_miles"], 2.5)
        bad_pace = self.text(self.post(f"/plan/edit/{w['id']}", {
            "type": "Easy run", "distance": "3", "pace": "fast",
            "description": ""}))
        self.assertIn("M:SS", bad_pace)

    def test_changing_to_strength_clears_distance(self):
        self.make_plan()
        w = self.workout("2026-11-18")
        self.post(f"/plan/edit/{w['id']}", {
            "type": "Strength", "distance": "9", "pace": "",
            "description": ""})
        saved = self.workout("2026-11-18")
        self.assertEqual(saved["workout_type"], "strength")
        self.assertIsNone(saved["distance_miles"])

    def test_html_in_a_description_is_escaped(self):
        self.make_plan()
        w = self.workout("2026-11-18")
        self.post(f"/plan/edit/{w['id']}", {
            "type": "Easy run", "distance": "3", "pace": "",
            "description": "<b>bold</b>"})
        page = self.text(self.client.get("/plan?week=1"))
        self.assertNotIn("<b>bold</b>", page)
        self.assertIn("&lt;b&gt;bold&lt;/b&gt;", page)

    def test_unknown_workout_redirects_with_a_message(self):
        self.make_plan()
        page = self.text(self.client.get("/plan/edit/99999", follow_redirects=True))
        self.assertIn("no longer exists", page)


class SwapAndRestTests(PlanWebCase):
    def test_swap_trades_two_days(self):
        self.make_plan()
        a, b = self.workout("2026-11-16"), self.workout("2026-11-17")
        form = self.text(self.client.get(f"/plan/swap/{a['id']}"))
        self.assertIn("Cross-training", form)
        self.assertNotIn(f'value="{a["id"]}"', form)
        self.post(f"/plan/swap/{a['id']}", {"other": b["id"]})
        self.assertEqual(self.workout("2026-11-16")["workout_type"], "cross")
        self.assertEqual(self.workout("2026-11-17")["workout_type"], "easy")

    def test_swap_needs_a_choice_and_only_this_week(self):
        self.make_plan()
        a = self.workout("2026-11-16")
        later = self.workout("2026-11-25")
        page = self.text(self.post(f"/plan/swap/{a['id']}", {"other": ""}))
        self.assertIn("Pick a day", page)
        page = self.text(self.post(f"/plan/swap/{a['id']}",
                                   {"other": later["id"]}))
        self.assertIn("Pick a day", page)               # not in this week
        self.assertEqual(self.workout("2026-11-16")["workout_type"], "easy")

    def test_rest_day_needs_confirmation(self):
        self.make_plan()
        w = self.workout("2026-11-18")
        self.assertIn("Turn this day into a rest day",
                      self.text(self.client.get(f"/plan/rest/{w['id']}")))
        self.assertEqual(self.workout("2026-11-18")["workout_type"], "easy")
        self.post(f"/plan/rest/{w['id']}")
        saved = self.workout("2026-11-18")
        self.assertEqual(saved["workout_type"], "rest")
        self.assertIsNone(saved["distance_miles"])

    def test_completed_days_cannot_become_rest(self):
        self.make_plan()
        w = self.workout("2026-11-16")
        db.add_run_log("2026-11-16", "easy", 2.5, 1700, workout_id=w["id"],
                       db_path=self.path)
        page = self.text(self.post(f"/plan/rest/{w['id']}"))
        self.assertIn("already completed", page)
        self.assertEqual(self.workout("2026-11-16")["workout_type"], "easy")


class WeeklySetupTests(PlanWebCase):
    def test_form_shows_a_preview(self):
        self.make_plan()
        page = self.text(self.client.get("/plan/setup/3"))
        self.assertIn("Weekly setup · Nov 30 \u2013 Dec 6", page)
        self.assertIn("Preview of this week", page)
        self.assertIn("Long run", page)

    def test_apply_moves_the_long_run(self):
        self.make_plan()
        self.post("/plan/setup/3", {"day": "Sunday", "days": "Automatic",
                                    "action": "apply"})
        # Week 3 is Nov 30 - Dec 6; Sunday is Dec 6.
        self.assertEqual(self.workout("2026-12-06")["workout_type"], "long")
        self.assertNotEqual(self.workout("2026-12-05")["workout_type"], "long")
        self.assertEqual(db.get_week_setups(self.path)[3]["long_day"], 6)

    def test_preview_does_not_save(self):
        self.make_plan()
        page = self.text(self.post("/plan/setup/3", {
            "day": "Sunday", "days": "5 days", "action": "preview"}))
        self.assertIn("Preview of this week", page)
        self.assertEqual(self.workout("2026-12-05")["workout_type"], "long")
        self.assertEqual(db.get_week_setups(self.path), {})

    def test_rules_are_enforced_with_a_message(self):
        self.make_plan()
        # Race week can't be changed.
        last = max(w["week_number"] for w in db.get_plan_weeks(self.path))
        page = self.text(self.post(f"/plan/setup/{last}", {
            "day": "Sunday", "days": "Automatic", "action": "apply"}))
        self.assertIn("alert", page)
        bad = self.text(self.post("/plan/setup/3", {
            "day": "Funday", "days": "Automatic", "action": "apply"}))
        self.assertIn("Choose a long run day", bad)
        self.assertEqual(db.get_week_setups(self.path), {})

    def test_unknown_week(self):
        self.make_plan()
        page = self.text(self.client.get("/plan/setup/99", follow_redirects=True))
        self.assertIn("in the plan", page)
        self.assertIn("flash error", page)


class RaceDayTests(PlanWebCase):
    def test_default_plan(self):
        page = self.text(self.client.get("/race-day"))
        self.assertIn("7:40 AM", page)
        self.assertIn("9:00 AM", page)
        self.assertIn("9:09/mi", page)
        self.assertIn("because it will be cold", page)
        self.assertIn("Pack the night before", page)
        self.assertIn("not medical advice", page)

    def test_start_time_and_temperature_options(self):
        page = self.text(self.client.get("/race-day?start=8:30 AM&temp=55"))
        self.assertIn("10:30 AM", page)
        self.assertNotIn("because it will be cold", page)
        self.assertIn('value="8:30 AM"', page)

    def test_bad_values_fall_back_to_defaults_with_a_message(self):
        page = self.text(self.client.get("/race-day?start=soon&temp=brr"))
        self.assertIn("Start time should look like", page)
        self.assertIn("7:40 AM", page)

    def test_the_plan_follows_the_fueling_logs(self):
        db.add_run_log("2026-11-10", "long", 10.0, 6000, db_path=self.path)
        run = db.get_run_logs(db_path=self.path)[0]
        db.add_fueling_log(run["id"], carbs_per_hour_g=50, gels_taken=5,
                           first_fuel_minute=40, fluids_oz=20,
                           used_electrolytes=1, gi_rating="severe",
                           carbs_per_gel_g=25, db_path=self.path)
        page = self.text(self.client.get("/race-day"))
        self.assertIn("1 fueled run", page)

    def test_countdown_reminder_is_shown(self):
        self.app.config["TODAY"] = date(2027, 4, 19)
        self.assertIn("Race week",
                      self.text(self.client.get("/race-day")))


if __name__ == "__main__":
    unittest.main()
