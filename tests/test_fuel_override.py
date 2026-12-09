"""
Tests for the per-run fueling amount: choosing an amount by hand for one
upcoming run, how the rules use it, how it is saved (by date), and the
buttons on the Fueling page.

Run from the project folder with:   python -m unittest tests.test_fuel_override -v
"""

import html
import os
import re
import tempfile
import unittest
from datetime import date

import db
import fitness
import fueling as fu
import plan_store
import raceday
from tests.test_fueling import log, MARATHON
from tests.test_web_fueling import FuelingCase


class ValidateOverrideTests(unittest.TestCase):
    def test_good_amounts(self):
        self.assertEqual(fu.validate_override("45"), 45)
        self.assertEqual(fu.validate_override(" 70 g/h "), 70)
        self.assertEqual(fu.validate_override("60.0"), 60)
        self.assertEqual(fu.validate_override(str(fu.OVERRIDE_MIN)), 20)
        self.assertEqual(fu.validate_override(str(fu.OVERRIDE_MAX)), 100)

    def test_a_single_run_can_go_lower_than_the_goal_allows(self):
        with self.assertRaises(ValueError):
            fu.validate_goal(str(fu.OVERRIDE_MIN))
        self.assertEqual(fu.validate_override(str(fu.OVERRIDE_MIN)),
                         fu.OVERRIDE_MIN)

    def test_bad_amounts_are_explained(self):
        for text, words in [("", "Enter your amount"),
                            ("  ", "Enter your amount"),
                            ("lots", "amount should be a number"),
                            ("nan", "amount should be a number"),
                            ("inf", "amount should be a number"),
                            ("45.5", "whole number"),
                            ("19", "between 20 and 100"),
                            ("101", "outside that range"),
                            ("-5", "outside that range"),
                            ("0", "outside that range")]:
            with self.subTest(text=text):
                with self.assertRaises(ValueError) as caught:
                    fu.validate_override(text)
                self.assertIn(words, str(caught.exception))


class RulesWithAnOverrideTests(unittest.TestCase):
    def test_the_run_uses_your_amount(self):
        for mode in ("gradual", "exact"):
            for minutes in (80, 120, 200):
                with self.subTest(mode=mode, minutes=minutes):
                    rec = fu.recommend(minutes, [], 60, mode, 35)
                    self.assertEqual(rec["target_carbs_per_hour"], 35)
                    self.assertEqual(rec["basis"], "manual")
                    self.assertEqual(rec["override"], 35)
                    self.assertFalse(rec["water_only"])

    def test_it_beats_the_ceiling_for_a_short_run(self):
        # A 95-minute run is normally held to 50 g/h; you asked for more.
        self.assertEqual(fu.recommend(95, [], 60, "gradual")
                         ["target_carbs_per_hour"], 50)
        self.assertEqual(fu.recommend(95, [], 60, "gradual", 65)
                         ["target_carbs_per_hour"], 65)

    def test_it_remembers_what_the_plan_would_have_used(self):
        logs = [log("2026-12-12", 40), log("2026-12-05", 40)]
        plain = fu.recommend(150, logs, 60, "gradual")
        rec = fu.recommend(150, logs, 60, "gradual", 30)
        self.assertEqual(rec["natural_carbs_per_hour"],
                         plain["target_carbs_per_hour"])
        self.assertIn(f"Without that, the plan would use "
                      f"{plain['target_carbs_per_hour']} g/h", rec["reason"])
        self.assertIn("You set this run to 30 g/h by hand", rec["reason"])
        exact = fu.recommend(150, logs, 75, "exact", 30)
        self.assertEqual(exact["natural_carbs_per_hour"], 75)

    def test_an_amount_equal_to_the_plans_says_so(self):
        rec = fu.recommend(150, [], 60, "gradual", 50)
        self.assertIn("which is also what the plan would use", rec["reason"])
        self.assertNotIn("Without that", rec["reason"])

    def test_no_override_changes_nothing(self):
        for logs in ([], [log("2026-12-05", 50)],
                     [log("2026-12-05", 50, "severe")]):
            for mode in ("gradual", "exact"):
                with self.subTest(logs=len(logs), mode=mode):
                    plain = fu.recommend(150, logs, 70, mode)
                    self.assertEqual(plain, fu.recommend(150, logs, 70, mode,
                                                         None))
                    self.assertIsNone(plain["override"])
                    self.assertEqual(plain["natural_carbs_per_hour"],
                                     plain["target_carbs_per_hour"])

    def test_water_only_runs_ignore_an_amount(self):
        rec = fu.recommend(60, [], 60, "gradual", 70)
        self.assertTrue(rec["water_only"])
        self.assertIsNone(rec["override"])
        self.assertEqual(fu.summary_line(rec), "Water only (under 75 minutes)")

    def test_the_gel_schedule_follows_the_amount(self):
        low = fu.recommend(150, [], 60, "gradual", 30)
        high = fu.recommend(150, [], 60, "gradual", 70)
        self.assertLess(low["gels"], high["gels"])
        self.assertLess(low["achieved_carbs_per_hour"],
                        high["achieved_carbs_per_hour"])
        self.assertEqual(low["gel_minutes"][0], 40)       # the usual first gel
        self.assertEqual(high["gel_minutes"][0], 20)      # above 50: sooner

    def test_stomach_trouble_last_time_adds_a_heads_up(self):
        rec = fu.recommend(150, [log("2026-12-05", 55, "severe")], 60,
                           "gradual", 65)
        self.assertEqual(rec["target_carbs_per_hour"], 65)       # still yours
        self.assertIn("Heads-up", rec["reason"])
        self.assertIn("severe stomach trouble", rec["reason"])
        self.assertTrue(any("doctor" in t for t in rec["tips"]))
        clean = fu.recommend(150, [log("2026-12-05", 55)], 60, "gradual", 58)
        self.assertNotIn("Heads-up", clean["reason"])
        self.assertTrue(any("You chose this amount yourself" in t
                            for t in clean["tips"]))

    def test_an_amount_far_above_your_logs_gets_a_tip(self):
        logs = [log("2026-12-12", 40), log("2026-12-05", 40)]
        far = fu.recommend(150, logs, 60, "gradual", 60)
        self.assertTrue(any("highest run that felt fine was 40 g/h" in t
                            for t in far["tips"]), far["tips"])
        near = fu.recommend(150, logs, 60, "gradual", 48)
        self.assertFalse(any("well above" in t for t in near["tips"]))

    def test_the_tip_for_someone_with_no_logs(self):
        high = fu.recommend(150, [], 60, "gradual", 70)
        self.assertTrue(any("haven't logged a run that felt fine" in t
                            for t in high["tips"]))
        ok = fu.recommend(150, [], 60, "gradual", 55)
        self.assertFalse(any("haven't logged" in t for t in ok["tips"]))

    def test_trouble_runs_do_not_count_as_practice(self):
        logs = [log("2026-12-12", 70, "mild"), log("2026-12-05", 45)]
        rec = fu.recommend(150, logs, 80, "gradual", 70)
        self.assertTrue(any("highest run that felt fine was 45 g/h" in t
                            for t in rec["tips"]), rec["tips"])

    def test_a_shortfall_is_still_explained(self):
        rec = fu.recommend(120, [], 60, "gradual", 90)
        self.assertTrue(any("short of the 90 g/h target" in t
                            for t in rec["tips"]))

    def test_the_summary_line_mentions_your_target(self):
        line = fu.summary_line(fu.recommend(150, [], 60, "gradual", 70))
        self.assertIn("(your 70 g/h target)", line)
        self.assertNotIn("your", fu.summary_line(fu.recommend(150, [])))
        text = fu.detail_text(fu.recommend(150, [], 60, "gradual", 70))
        self.assertIn("You set this run to 70 g/h by hand", text)
        self.assertIn("Target: about 70 g of carbs per hour", text)

    def test_every_amount_and_length_still_makes_a_sane_schedule(self):
        for amount in range(20, 101, 10):
            for minutes in range(75, 241, 15):
                rec = fu.recommend(minutes, [], 60, "gradual", amount)
                times = rec["gel_minutes"]
                with self.subTest(amount=amount, minutes=minutes):
                    self.assertEqual(rec["target_carbs_per_hour"], amount)
                    self.assertEqual(times, sorted(set(times)))
                    if times:
                        self.assertLessEqual(times[-1], minutes - 15)
                    for a, b in zip(times, times[1:]):
                        self.assertGreaterEqual(b - a, 15)
                        self.assertLessEqual(b - a, 50)

    def test_adapt_is_not_changed_by_an_override(self):
        logs = [log("2026-12-12", 45), log("2026-12-05", 45)]
        self.assertEqual(fu.adapt(logs, 60), (50, "raise", fu.adapt(
            logs, 60)[2]))

    def test_race_day_uses_the_amount(self):
        plain = raceday.race_day_plan(7200, [])
        mine = raceday.race_day_plan(7200, [], fuel_override=30)
        self.assertEqual(mine["rec"]["target_carbs_per_hour"], 30)
        self.assertLess(len(mine["gels"]), len(plain["gels"]))
        self.assertIn("You set this run to 30 g/h by hand", mine["based_on"])
        self.assertIn("No fueling logs yet", plain["based_on"])

    def test_race_day_says_where_a_goal_comes_from_even_without_logs(self):
        plan = raceday.race_day_plan(7200, [], fuel_goal=75,
                                     fuel_mode="exact")
        self.assertIn("Using your fueling goal of 75 g/h", plan["based_on"])


class SavedAmountTests(unittest.TestCase):
    TODAY = date(2026, 11, 18)

    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        db.init_db(self.path)
        db.save_profile("SLC Half", "2027-04-24", 7200, "2026-11-16",
                        db_path=self.path)
        db.add_best_time("Marathon", MARATHON, 18000, "2026-10-18",
                         db_path=self.path)
        plan_store.generate_and_apply(today=self.TODAY, db_path=self.path)
        self.found = fu.upcoming_recommendations(self.TODAY, self.path,
                                                 limit=50)
        self.first = self.found[0]["workout"]
        self.second = self.found[1]["workout"]

    def tearDown(self):
        os.remove(self.path)

    def test_nothing_saved_by_default(self):
        self.assertEqual(db.get_fuel_overrides(self.path), {})

    def test_save_replace_and_delete(self):
        db.set_fuel_override("2027-02-27", 70, self.path)
        db.set_fuel_override("2027-03-06", 40, self.path)
        self.assertEqual(db.get_fuel_overrides(self.path),
                         {"2027-02-27": 70, "2027-03-06": 40})
        db.set_fuel_override("2027-02-27", 55, self.path)
        self.assertEqual(db.get_fuel_overrides(self.path)["2027-02-27"], 55)
        db.delete_fuel_override("2027-02-27", self.path)
        self.assertEqual(db.get_fuel_overrides(self.path),
                         {"2027-03-06": 40})
        db.delete_fuel_override("2030-01-01", self.path)      # harmless

    def test_old_amounts_can_be_cleared(self):
        for day in ("2026-10-01", "2026-11-17", "2026-11-18", "2026-12-20"):
            db.set_fuel_override(day, 40, self.path)
        db.delete_old_fuel_overrides("2026-11-18", self.path)
        self.assertEqual(sorted(db.get_fuel_overrides(self.path)),
                         ["2026-11-18", "2026-12-20"])

    def test_an_old_database_gets_the_table(self):
        fd, old = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            db.init_db(old)
            with db.connect(old) as conn:
                conn.execute("DROP TABLE fuel_overrides")
            db.init_db(old)
            db.set_fuel_override("2027-02-27", 70, old)
            self.assertEqual(db.get_fuel_overrides(old), {"2027-02-27": 70})
        finally:
            os.remove(old)

    def test_only_that_run_changes(self):
        others = [i["rec"]["target_carbs_per_hour"] for i in self.found[1:]]
        db.set_fuel_override(self.first["date"], 35, self.path)
        after = fu.upcoming_recommendations(self.TODAY, self.path, limit=50)
        self.assertEqual(after[0]["rec"]["target_carbs_per_hour"], 35)
        self.assertEqual(after[0]["rec"]["basis"], "manual")
        self.assertEqual([i["rec"]["target_carbs_per_hour"]
                          for i in after[1:]], others)
        self.assertTrue(all(i["rec"]["override"] is None for i in after[1:]))

    def test_the_plan_line_and_the_single_run_plan_follow_it(self):
        db.set_fuel_override(self.second["date"], 70, self.path)
        rec = fu.recommendation_for_workout(self.second, self.path)
        self.assertEqual(rec["target_carbs_per_hour"], 70)
        line = fu.plan_line(self.second, self.TODAY, self.path)
        self.assertIn("(your 70 g/h target)", line)
        self.assertNotIn("your", fu.plan_line(self.first, self.TODAY,
                                              self.path))

    def test_it_survives_the_plan_being_rebuilt(self):
        db.set_fuel_override(self.first["date"], 70, self.path)
        plan_store.generate_and_apply(today=self.TODAY, db_path=self.path)
        self.assertEqual(db.get_fuel_overrides(self.path),
                         {self.first["date"]: 70})
        again = fu.upcoming_recommendations(self.TODAY, self.path)[0]
        self.assertEqual(again["rec"]["target_carbs_per_hour"], 70)

    def test_switching_to_another_goal_clears_the_amounts(self):
        db.set_fuel_override(self.first["date"], 70, self.path)
        db.archive_plan(self.path)
        self.assertEqual(db.get_fuel_overrides(self.path), {})

    def test_which_runs_can_be_given_an_amount(self):
        self.assertEqual(fu.workout_for_override(
            self.first["date"], self.TODAY, self.path)["id"],
            self.first["id"])
        # Before today, with no run that day, or a run too short to need fuel:
        self.assertIsNone(fu.workout_for_override("2026-11-17", self.TODAY,
                                                  self.path))
        self.assertIsNone(fu.workout_for_override("2031-01-01", self.TODAY,
                                                  self.path))
        self.assertIsNone(fu.workout_for_override("nonsense", self.TODAY,
                                                  self.path))
        short = db.get_workouts("2026-11-21", "2026-11-21", self.path)[0]
        self.assertEqual(short["workout_type"], "long")
        self.assertIsNone(fu.workout_for_override(short["date"], self.TODAY,
                                                  self.path))
        easy = [w for w in db.get_workouts(db_path=self.path)
                if w["workout_type"] == "easy" and w["distance_miles"] < 4][0]
        self.assertIsNone(fu.workout_for_override(easy["date"], self.TODAY,
                                                  self.path))

    def test_a_run_that_is_already_done_cannot_be_given_an_amount(self):
        db.add_run_log(self.first["date"], "long", 7.0, 5400,
                       workout_id=self.first["id"], db_path=self.path)
        self.assertIsNone(fu.workout_for_override(
            self.first["date"], self.TODAY, self.path))

    def test_amounts_without_a_run_are_listed_as_stale(self):
        db.set_fuel_override(self.first["date"], 70, self.path)     # fine
        db.set_fuel_override("2031-01-01", 60, self.path)           # no run
        db.set_fuel_override("2026-11-10", 55, self.path)           # past
        self.assertEqual(fu.stale_overrides(self.TODAY, self.path),
                         [("2031-01-01", 60)])

    def test_a_finished_run_is_not_listed_as_stale(self):
        db.set_fuel_override(self.first["date"], 70, self.path)
        db.add_run_log(self.first["date"], "long", 7.0, 5400,
                       workout_id=self.first["id"], db_path=self.path)
        self.assertEqual(fu.stale_overrides(self.TODAY, self.path), [])


class OverridePageTests(FuelingCase):
    def text(self, response):
        # Messages come back with apostrophes as &#39; ; compare the real text.
        return html.unescape(response.get_data(as_text=True))

    def set_up_plan(self):
        db.add_best_time("Marathon", fitness.DISTANCES["Marathon"], 18000,
                         "2026-10-18", db_path=self.path)
        plan_store.generate_and_apply(db_path=self.path,
                                      today=date(2026, 11, 16))
        self.app.config["TODAY"] = date(2027, 3, 1)
        today = date(2027, 3, 1)
        self.found = fu.upcoming_recommendations(today, self.path)
        self.first = self.found[0]["workout"]["date"]
        self.second = self.found[1]["workout"]["date"]

    def page(self, url="/fueling"):
        return self.text(self.client.get(url))

    def test_every_run_has_its_own_box(self):
        self.set_up_plan()
        page = self.page()
        for item in self.found:
            iso = item["workout"]["date"]
            self.assertIn(f'name="date" value="{iso}"', page)
            self.assertIn(f'id="ov-{iso}"', page)
        self.assertIn("Use a different amount for this run only", page)
        self.assertEqual(page.count('class="override-form"'), len(self.found))
        self.assertNotIn("Back to the plan's amount", page)
        self.assertIn("Optional. The plan uses 50 g/h", page)

    def test_the_boxes_are_labelled(self):
        self.set_up_plan()
        page = self.page()
        self.assertIn(f'<label for="ov-{self.first}">', page)
        self.assertIn(f'aria-describedby="ov-help-{self.first}"', page)

    def test_saving_an_amount(self):
        self.set_up_plan()
        response = self.post("/fueling/override",
                             {"date": self.first, "amount": "70"},
                             follow=False)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith(
            f"/fueling?open={self.first}#plan"))
        self.assertEqual(db.get_fuel_overrides(self.path), {self.first: 70})
        page = self.page(response.headers["Location"])
        self.assertIn(f"Saved: the run on {self.first} uses 70 g/h", page)
        self.assertIn("You set this run to 70 g/h by hand", page)
        self.assertIn("(your 70 g/h target)", page)
        self.assertIn("Back to the plan's amount", page)
        self.assertRegex(page, rf'id="ov-{self.first}" name="amount" '
                               r'value="70"')

    def test_the_saved_run_is_the_one_left_open(self):
        self.set_up_plan()
        self.post("/fueling/override", {"date": self.second, "amount": "70"})
        page = self.page(f"/fueling?open={self.second}")
        self.assertRegex(page, rf'id="plan-{self.second}" open')
        self.assertNotRegex(page, rf'id="plan-{self.first}" open')
        # Without a choice the first run is the one open, as before.
        self.assertRegex(self.page(), rf'id="plan-{self.first}" open')

    def test_only_that_run_changes(self):
        self.set_up_plan()
        before = self.page()
        self.post("/fueling/override", {"date": self.second, "amount": "70"})
        after = self.page()
        self.assertEqual(after.count("You set this run to"), 1)
        self.assertEqual(after.count("Back to the plan's amount"), 1)
        self.assertNotEqual(before, after)

    def test_changing_an_amount_replaces_it(self):
        self.set_up_plan()
        self.post("/fueling/override", {"date": self.first, "amount": "70"})
        self.post("/fueling/override", {"date": self.first, "amount": "45"})
        self.assertEqual(db.get_fuel_overrides(self.path), {self.first: 45})

    def test_going_back_to_the_plans_amount(self):
        self.set_up_plan()
        self.post("/fueling/override", {"date": self.first, "amount": "70"})
        page = self.text(self.post("/fueling/override",
                                   {"date": self.first, "reset": "1",
                                    "amount": "garbage is ignored"}))
        self.assertEqual(db.get_fuel_overrides(self.path), {})
        self.assertIn("back to the plan's own amount", page)
        self.assertNotIn("You set this run to", page)

    def test_bad_amounts_are_refused_and_what_was_typed_is_kept(self):
        self.set_up_plan()
        self.post("/fueling/override", {"date": self.first, "amount": "70"})
        for text, words in [("abc", "amount should be a number"),
                            ("5", "outside that range"),
                            ("500", "outside that range"),
                            ("", "Enter your amount"),
                            ("45.5", "whole number")]:
            with self.subTest(text=text):
                page = self.text(self.post("/fueling/override",
                                           {"date": self.first,
                                            "amount": text}))
                self.assertIn(words, page)
                self.assertIn('role="alert"', page)
                self.assertRegex(page, rf'id="ov-{self.first}" name="amount" '
                                       rf'value="{re.escape(text)}"')
                self.assertRegex(page, rf'id="plan-{self.first}" open')
                self.assertEqual(db.get_fuel_overrides(self.path),
                                 {self.first: 70})

    def test_a_run_that_is_not_in_the_plan_is_refused(self):
        self.set_up_plan()
        for date_text in ("2031-01-01", "2026-11-17", "nonsense", ""):
            with self.subTest(date=date_text):
                page = self.text(self.post("/fueling/override",
                                           {"date": date_text,
                                            "amount": "70"}))
                self.assertIn("isn't in your fueling plan any more", page)
                self.assertEqual(db.get_fuel_overrides(self.path), {})

    def test_a_run_that_is_too_short_to_need_fuel_is_refused(self):
        self.set_up_plan()
        short = next(w for w in db.get_workouts(db_path=self.path)
                     if w["workout_type"] == "easy"
                     and w["distance_miles"] < 4
                     and w["date"] >= "2027-03-01")
        page = self.text(self.post("/fueling/override",
                                   {"date": short["date"], "amount": "70"}))
        self.assertIn("isn't in your fueling plan any more", page)
        self.assertEqual(db.get_fuel_overrides(self.path), {})

    def test_csrf_is_required(self):
        self.set_up_plan()
        response = self.client.post("/fueling/override",
                                    data={"date": self.first,
                                          "amount": "70"})
        self.assertIn(response.status_code, (400, 403))
        self.assertEqual(db.get_fuel_overrides(self.path), {})

    def test_only_post_saves(self):
        self.assertEqual(self.client.get("/fueling/override").status_code,
                         405)

    def test_old_amounts_are_cleaned_up_when_you_save_a_new_one(self):
        self.set_up_plan()
        db.set_fuel_override("2026-10-01", 40, self.path)
        self.post("/fueling/override", {"date": self.first, "amount": "70"})
        self.assertEqual(db.get_fuel_overrides(self.path), {self.first: 70})

    def test_stale_amounts_are_listed_and_can_be_removed(self):
        self.set_up_plan()
        db.set_fuel_override("2031-01-01", 60, self.path)
        page = self.page()
        self.assertIn("no longer match a long run", page)
        self.assertIn("2031-01-01: 60 g/h", page)
        page = self.text(self.post("/fueling/override/2031-01-01/remove"))
        self.assertIn("The saved amount for 2031-01-01 was removed", page)
        self.assertNotIn("no longer match a long run", page)
        self.assertEqual(db.get_fuel_overrides(self.path), {})
        self.assertEqual(self.client.post(
            "/fueling/override/2031-01-01/remove",
            data={}).status_code, 400)

    def test_no_stale_list_when_all_is_well(self):
        self.set_up_plan()
        self.post("/fueling/override", {"date": self.first, "amount": "70"})
        self.assertNotIn("no longer match a long run", self.page())

    def test_the_plan_page_shows_the_amount(self):
        self.set_up_plan()
        self.post("/fueling/override", {"date": self.first, "amount": "70"})
        week = max(w["week_number"] for w in db.get_plan_weeks(self.path)
                   if w["start_date"] <= self.first)
        page = self.page(f"/plan?week={week}")
        self.assertIn("(your 70 g/h target)", page)

    def test_the_race_day_page_follows_an_amount_on_race_day(self):
        self.set_up_plan()
        race_day = "2027-04-24"
        self.assertEqual(db.get_profile(self.path)["race_date"], race_day)
        default = self.page("/race-day")
        db.set_fuel_override(race_day, 35, self.path)
        page = self.page("/race-day")
        self.assertNotEqual(default, page)
        self.assertIn("You set this run to 35 g/h by hand", page)
        self.assertIn("You chose this amount yourself", page)

    def test_the_form_posts_to_a_normal_url_without_javascript(self):
        self.set_up_plan()
        self.assertIn('action="/fueling/override"', self.page())


if __name__ == "__main__":
    unittest.main()
