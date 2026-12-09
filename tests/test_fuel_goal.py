"""
Tests for the adjustable fueling goal: the rules in fueling.py, the saved
setting in db.py, the goal box on the Fueling page, and the places that
follow the goal (race-day plan and the fueling chart).

Run from the project folder with:   python -m unittest tests.test_fuel_goal -v
"""

import os
import re
import tempfile
import unittest
from datetime import date

import matplotlib
matplotlib.use("Agg")
from matplotlib.figure import Figure

import chart_draw
import chart_spec
import charts
import db
import fitness
import fueling as fu
import plan_store
import raceday
from tests.test_fueling import log, MARATHON
from tests.test_web_fueling import FuelingCase


class ValidateGoalTests(unittest.TestCase):
    def test_good_goals(self):
        self.assertEqual(fu.validate_goal("60"), (60, "gradual"))
        self.assertEqual(fu.validate_goal(" 75 ", "exact"), (75, "exact"))
        self.assertEqual(fu.validate_goal("70 g/h"), (70, "gradual"))
        self.assertEqual(fu.validate_goal("80.0", "gradual"), (80, "gradual"))
        self.assertEqual(fu.validate_goal(str(fu.GOAL_MIN))[0], fu.GOAL_MIN)
        self.assertEqual(fu.validate_goal(str(fu.GOAL_MAX))[0], fu.GOAL_MAX)

    def test_a_missing_mode_means_gradual(self):
        self.assertEqual(fu.validate_goal("60", "")[1], "gradual")
        self.assertEqual(fu.validate_goal("60", None)[1], "gradual")

    def test_bad_goals_are_explained(self):
        for text, words in [("", "Enter your fueling goal"),
                            ("   ", "Enter your fueling goal"),
                            ("lots", "number of grams"),
                            ("nan", "number of grams"),
                            ("inf", "number of grams"),
                            ("60.5", "whole number"),
                            (str(fu.GOAL_MIN - 1), "outside that range"),
                            (str(fu.GOAL_MAX + 1), "outside that range"),
                            ("-60", "outside that range"),
                            ("0", "outside that range")]:
            with self.subTest(text=text):
                with self.assertRaises(ValueError) as caught:
                    fu.validate_goal(text)
                self.assertIn(words, str(caught.exception))

    def test_bad_mode(self):
        with self.assertRaises(ValueError) as caught:
            fu.validate_goal("60", "whenever")
        self.assertIn("Choose how", str(caught.exception))

    def test_resolve_settings_fills_in_defaults(self):
        self.assertEqual(fu.resolve_settings({"goal": None, "mode": None}),
                         (60, "gradual"))
        self.assertEqual(fu.resolve_settings(None), (60, "gradual"))
        self.assertEqual(fu.resolve_settings({"goal": 75, "mode": "exact"}),
                         (75, "exact"))
        # Something unusable saved by hand falls back rather than breaking.
        self.assertEqual(fu.resolve_settings({"goal": 5000, "mode": "?"}),
                         (60, "gradual"))
        self.assertEqual(fu.resolve_settings({"goal": "x", "mode": "exact"}),
                         (60, "exact"))

    def test_the_default_goal_is_the_old_fixed_top_of_the_range(self):
        self.assertEqual(fu.DEFAULT_GOAL, 60)
        self.assertEqual(fu.MAX_CARBS_PER_HOUR, 60)

    def test_example_wording(self):
        self.assertEqual(
            fu.goal_example(60),
            "At 60 g/h, a 2-hour run takes about 120 g of carbs, roughly 5 "
            "gels of 25 g.")
        self.assertIn("roughly 4 gels of 30 g", fu.goal_example(60, 30))


class RulesWithAGoalTests(unittest.TestCase):
    def test_a_lower_goal_lowers_the_start_and_the_ceiling(self):
        self.assertEqual(fu.start_rate(120, 40), 40)
        self.assertEqual(fu.duration_ceiling(90, 40), 40)
        self.assertEqual(fu.duration_ceiling(200, 40), 40)

    def test_a_higher_goal_only_opens_up_on_longer_runs(self):
        self.assertEqual(fu.start_rate(120, 80), 50)            # still start at 50
        self.assertEqual(fu.duration_ceiling(90, 80), 50)       # short run: 50
        self.assertEqual(fu.duration_ceiling(104, 80), 50)
        self.assertEqual(fu.duration_ceiling(105, 80), 80)
        self.assertEqual(fu.duration_ceiling(300, 80), 80)

    def test_water_only_runs_stay_water_only(self):
        self.assertEqual(fu.start_rate(60, 90), 0)
        rec = fu.recommend(60, [], 90, "exact")
        self.assertTrue(rec["water_only"])

    def test_defaults_do_not_change_anything(self):
        for minutes in (60, 80, 95, 130, 200):
            for logs in ([], [log("2026-12-05", 50)],
                         [log("2026-12-12", 58), log("2026-12-05", 57)],
                         [log("2026-12-05", 50, "severe")],
                         [log("2026-12-05", 40, "mild")]):
                with self.subTest(minutes=minutes, logs=len(logs)):
                    self.assertEqual(fu.recommend(minutes, logs),
                                     fu.recommend(minutes, logs, 60,
                                                  "gradual"))
                    self.assertEqual(fu.adapt(logs), fu.adapt(logs, 60))

    def test_steps_stop_at_a_higher_goal_not_at_60(self):
        logs = [log("2026-12-12", 60), log("2026-12-05", 60)]
        rate, basis, _ = fu.adapt(logs, 80)
        self.assertEqual((rate, basis), (65, "raise"))
        logs = [log("2026-12-12", 78), log("2026-12-05", 77)]
        self.assertEqual(fu.adapt(logs, 80)[0], 80)

    def test_holds_at_a_higher_goal(self):
        logs = [log("2026-12-12", 80), log("2026-12-05", 80)]
        rate, basis, why = fu.adapt(logs, 80)
        self.assertEqual((rate, basis), (80, "hold_max"))
        self.assertIn("your fueling goal of 80 g/h", why)

    def test_a_lower_goal_stops_the_climb_early(self):
        logs = [log("2026-12-12", 40), log("2026-12-05", 40)]
        self.assertEqual(fu.adapt(logs, 45)[0], 45)
        logs = [log("2026-12-12", 45), log("2026-12-05", 45)]
        rate, basis, why = fu.adapt(logs, 45)
        self.assertEqual((rate, basis), (45, "hold_max"))
        self.assertIn("your fueling goal of 45 g/h", why)

    def test_lowering_the_goal_below_what_you_have_been_taking(self):
        # Two clean runs at 55 g/h, then the goal is set to 45.
        logs = [log("2026-12-12", 55), log("2026-12-05", 55)]
        rec = fu.recommend(150, logs, 45)
        self.assertEqual(rec["target_carbs_per_hour"], 45)
        self.assertEqual(rec["basis"], "hold_max")
        # One clean run at 55: "confirm" wants 55, the cap brings it to 45.
        rec = fu.recommend(150, [log("2026-12-12", 55)], 45)
        self.assertEqual(rec["target_carbs_per_hour"], 45)
        self.assertIn("Capped at 45 g/h, your fueling goal", rec["reason"])

    def test_cap_for_a_shorter_run_is_explained_as_a_run_length_cap(self):
        logs = [log("2026-12-12", 58), log("2026-12-05", 57)]
        rec = fu.recommend(95, logs, 80)
        self.assertEqual(rec["target_carbs_per_hour"], 50)
        self.assertIn("for a run this length", rec["reason"])

    def test_a_lower_goal_is_the_starting_plan(self):
        rec = fu.recommend(150, [], 40)
        self.assertEqual(rec["target_carbs_per_hour"], 40)
        self.assertEqual(rec["basis"], "start")
        self.assertEqual(rec["goal"], 40)
        self.assertEqual(rec["mode"], "gradual")

    def test_stomach_trouble_still_backs_off_in_gradual_mode(self):
        rec = fu.recommend(150, [log("2026-12-05", 60, "severe")], 80)
        self.assertEqual(rec["target_carbs_per_hour"], 45)
        self.assertEqual(rec["basis"], "severe")

    def test_a_higher_goal_means_more_gels_once_you_are_there(self):
        low = fu.recommend(150, [log("2026-12-12", 60),
                                 log("2026-12-05", 60)], 60)
        high = fu.recommend(150, [log("2026-12-12", 80),
                                  log("2026-12-05", 80)], 90)
        self.assertGreater(high["target_carbs_per_hour"],
                           low["target_carbs_per_hour"])
        self.assertGreaterEqual(high["gels"], low["gels"])
        self.assertGreater(high["achieved_carbs_per_hour"],
                           low["achieved_carbs_per_hour"] - 1)


class HittingTheTargetTests(unittest.TestCase):
    """A goal above 50 g/h needs a gel a little more often, and the plan says
    so when gels alone still fall short."""

    def gaps(self, rec):
        times = rec["gel_minutes"]
        return [b - a for a, b in zip(times, times[1:])]

    def test_up_to_50_the_usual_spacing_is_kept(self):
        for goal in (35, 45, 50):
            rec = fu.recommend(200, [], goal, "exact")
            with self.subTest(goal=goal):
                self.assertTrue(all(g >= 20 for g in self.gaps(rec)),
                                self.gaps(rec))
                self.assertEqual(rec["tips"].count(
                    next((t for t in rec["tips"] if "short of" in t), "")), 0)

    def test_above_50_gels_can_be_closer_together(self):
        usual = fu.recommend(150, [log("2026-12-05", 45, first_fuel_minute=40),
                                   log("2026-11-28", 45)], 50, "exact")
        high = fu.recommend(150, [], 80, "exact")
        self.assertGreater(high["gels"], usual["gels"])
        self.assertGreater(high["achieved_carbs_per_hour"],
                           usual["achieved_carbs_per_hour"])
        self.assertTrue(all(g >= 15 for g in self.gaps(high)))
        self.assertTrue(all(g <= 45 for g in self.gaps(high)))

    def test_default_plans_are_unchanged(self):
        self.assertEqual(fu.recommend(120, [])["gel_minutes"], [40, 70, 105])
        self.assertEqual(fu.recommend(90, [])["gel_minutes"], [40, 75])
        self.assertEqual(fu.recommend(120, [], 60, "gradual")["gel_minutes"],
                         [40, 70, 105])

    def test_the_first_gel_comes_early_only_for_targets_above_50(self):
        self.assertEqual(fu.recommend(150, [], 50, "exact")["gel_minutes"][0],
                         40)
        self.assertEqual(fu.recommend(150, [], 55, "exact")["gel_minutes"][0],
                         20)
        # Someone who already fuels sooner than that keeps their own time.
        early = [log("2026-12-05", 55, first_fuel_minute=10)]
        self.assertEqual(fu.recommend(150, early, 55, "exact")["gel_minutes"][0],
                         10)

    def test_a_shortfall_is_explained_with_ways_to_close_it(self):
        rec = fu.recommend(150, [], 90, "exact")
        tip = rec["tips"][0]
        self.assertIn("short of the 90 g/h target", tip)
        self.assertIn(f"about {rec['achieved_carbs_per_hour']:.0f} g/h", tip)
        self.assertIn("gels with about 40 g of carbs each", tip)
        self.assertIn("sports drink for the other 30 g/h", tip)
        self.assertIn(tip, fu.detail_text(rec))

    def test_unrealistic_suggestions_are_left_out(self):
        # A plan that is far short of its target: no gel size or drink amount
        # that is reasonable would close the gap, so the tip says so instead.
        plan = {"achieved_carbs_per_hour": 20, "gels": 1, "gel_carbs": 25}
        tip = fu._shortfall_tip(plan, 100, 1.25, 20)
        self.assertNotIn("gels with about", tip)
        self.assertNotIn("sports drink for the other", tip)
        self.assertIn("more than gels can deliver on a run this length", tip)
        # ...and a modest gap keeps both suggestions.
        plan = {"achieved_carbs_per_hour": 50, "gels": 4, "gel_carbs": 25}
        tip = fu._shortfall_tip(plan, 70, 2.0, 20)
        self.assertIn("gels with about 35 g of carbs each", tip)
        self.assertIn("sports drink for the other 20 g/h", tip)

    def test_the_drink_you_logged_counts_toward_the_goal(self):
        no_drink = fu.recommend(150, [log("2026-12-05", 40)], 80, "exact")
        drink = fu.recommend(150, [log("2026-12-05", 40,
                                       drink_carbs_g=100)], 80, "exact")
        self.assertLess(drink["gels"], no_drink["gels"])
        self.assertGreater(drink["achieved_carbs_per_hour"],
                           no_drink["achieved_carbs_per_hour"] - 1)

    def test_no_shortfall_note_when_the_plan_reaches_the_goal(self):
        rec = fu.recommend(240, [log("2026-12-05", 55)], 55, "exact")
        self.assertFalse(any("short of" in t for t in rec["tips"]),
                         (rec["achieved_carbs_per_hour"], rec["tips"]))

    def test_every_goal_and_length_still_makes_a_sane_schedule(self):
        for goal in range(30, 101, 5):
            for minutes in range(75, 301, 15):
                for mode in ("gradual", "exact"):
                    rec = fu.recommend(minutes, [], goal, mode)
                    times = rec["gel_minutes"]
                    with self.subTest(goal=goal, minutes=minutes, mode=mode):
                        self.assertEqual(times, sorted(set(times)))
                        if times:
                            self.assertLessEqual(times[-1], minutes - 15)
                        self.assertLessEqual(rec["target_carbs_per_hour"],
                                             goal)
                        for a, b in zip(times, times[1:]):
                            self.assertGreaterEqual(b - a, 15)
                            self.assertLessEqual(b - a, 50)


class ExactModeTests(unittest.TestCase):
    def test_every_fueled_run_is_planned_at_the_goal(self):
        for minutes in (76, 90, 104, 105, 150, 240):
            with self.subTest(minutes=minutes):
                rec = fu.recommend(minutes, [], 80, "exact")
                self.assertEqual(rec["target_carbs_per_hour"], 80)
                self.assertEqual(rec["basis"], "goal")
                self.assertIn("fueling goal of 80 g/h", rec["reason"])
                self.assertEqual(rec["mode"], "exact")
                self.assertFalse(rec["water_only"])

    def test_fueling_logs_do_not_change_the_target_but_still_shape_the_plan(self):
        logs = [log("2026-12-12", 35, carbs_per_gel_g=40,
                    first_fuel_minute=30)]
        rec = fu.recommend(150, logs, 45, "exact")
        self.assertEqual(rec["target_carbs_per_hour"], 45)
        self.assertEqual(rec["gel_carbs"], 40)
        self.assertEqual(rec["gel_minutes"][0], 30)        # your own first-fuel time
        # Above 50 g/h there is no time to waste: the first gel is by minute 20.
        rec = fu.recommend(150, logs, 70, "exact")
        self.assertEqual(rec["gel_carbs"], 40)
        self.assertEqual(rec["gel_minutes"][0], 20)

    def test_a_clean_last_run_has_no_warning(self):
        rec = fu.recommend(150, [log("2026-12-05", 50)], 70, "exact")
        self.assertNotIn("Heads-up", rec["reason"])
        self.assertTrue(any("fueling goal" in t for t in rec["tips"]))

    def test_trouble_last_time_adds_a_heads_up_and_the_trouble_tips(self):
        rec = fu.recommend(150, [log("2026-12-05", 60, "severe")], 70, "exact")
        self.assertEqual(rec["target_carbs_per_hour"], 70)
        self.assertEqual(rec["basis"], "goal")
        self.assertIn("Heads-up", rec["reason"])
        self.assertIn("severe stomach trouble", rec["reason"])
        self.assertIn("Dec 05", rec["reason"])
        self.assertTrue(any("doctor" in t for t in rec["tips"]))
        rec = fu.recommend(150, [log("2026-12-05", 60, "mild")], 70, "exact")
        self.assertIn("some stomach discomfort", rec["reason"])
        self.assertTrue(any("two halves" in t for t in rec["tips"]))

    def test_the_text_for_the_screens_works(self):
        rec = fu.recommend(120, [], 80, "exact")
        self.assertIn("carbs/h; ", fu.summary_line(rec))
        text = fu.detail_text(rec)
        self.assertIn("Target: about 80 g of carbs per hour", text)
        self.assertIn("not medical advice", text)

    def test_a_very_high_goal_on_a_short_run_is_delivered_as_far_as_it_can(self):
        # Gels are never closer than 15-20 minutes, so the plan gets as close
        # as that allows; the target itself stays the goal.
        rec = fu.recommend(80, [], 100, "exact")
        gaps = [b - a for a, b in zip(rec["gel_minutes"],
                                      rec["gel_minutes"][1:])]
        self.assertTrue(all(g >= 15 for g in gaps), gaps)
        self.assertEqual(rec["target_carbs_per_hour"], 100)
        self.assertLess(rec["achieved_carbs_per_hour"], 100)


class SavedGoalTests(unittest.TestCase):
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

    def tearDown(self):
        os.remove(self.path)

    def targets(self):
        return [i["rec"]["target_carbs_per_hour"]
                for i in fu.upcoming_recommendations(self.TODAY, self.path,
                                                     limit=50)]

    def test_nothing_saved_means_the_defaults(self):
        self.assertEqual(db.get_fuel_goal(self.path),
                         {"goal": None, "mode": None})
        self.assertEqual(fu.current_settings(self.path), (60, "gradual"))

    def test_save_and_read_back(self):
        db.save_fuel_goal(75, "exact", self.path)
        self.assertEqual(db.get_fuel_goal(self.path),
                         {"goal": 75, "mode": "exact"})
        self.assertEqual(fu.current_settings(self.path), (75, "exact"))
        db.save_fuel_goal(55, "gradual", self.path)
        self.assertEqual(fu.current_settings(self.path), (55, "gradual"))

    def test_saving_does_not_touch_the_rest_of_the_profile(self):
        before = db.get_profile(self.path)
        db.save_fuel_goal(70, "exact", self.path)
        after = db.get_profile(self.path)
        for key, value in before.items():
            if key not in ("fuel_goal", "fuel_mode"):
                self.assertEqual(after[key], value, key)

    def test_the_goal_works_before_a_profile_exists(self):
        fd, empty = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            db.init_db(empty)
            self.assertEqual(db.get_fuel_goal(empty),
                             {"goal": None, "mode": None})
            db.save_fuel_goal(65, "gradual", empty)
            self.assertEqual(db.get_fuel_goal(empty)["goal"], 65)
        finally:
            os.remove(empty)

    def test_an_old_database_without_the_columns_is_upgraded(self):
        import sqlite3
        fd, old = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            db.init_db(old)
            conn = sqlite3.connect(old)
            conn.execute("ALTER TABLE profile DROP COLUMN fuel_goal")
            conn.execute("ALTER TABLE profile DROP COLUMN fuel_mode")
            conn.commit()
            conn.close()
            db.init_db(old)                      # runs the upgrade again
            db.save_fuel_goal(70, "exact", old)
            self.assertEqual(db.get_fuel_goal(old)["goal"], 70)
        finally:
            os.remove(old)

    def test_upcoming_plans_follow_the_goal(self):
        self.assertEqual(set(self.targets()), {50})          # the standard start
        db.save_fuel_goal(40, "gradual", self.path)
        self.assertEqual(set(self.targets()), {40})
        db.save_fuel_goal(75, "exact", self.path)
        self.assertEqual(set(self.targets()), {75})

    def test_changing_the_goal_back_restores_the_old_plan(self):
        before = self.targets()
        db.save_fuel_goal(75, "exact", self.path)
        db.save_fuel_goal(60, "gradual", self.path)
        self.assertEqual(self.targets(), before)

    def test_the_calendar_line_follows_the_goal(self):
        workout = fu.upcoming_recommendations(
            self.TODAY, self.path)[0]["workout"]
        db.save_fuel_goal(80, "exact", self.path)
        line = fu.plan_line(workout, self.TODAY, self.path)
        self.assertTrue(line.startswith("Fueling: "))
        self.assertIn(" gels (25 g) at minutes ", line)
        self.assertGreater(
            len(fu.recommendation_for_workout(workout, self.path)["gel_minutes"]),
            len(fu.recommend(fu.estimate_minutes(workout), [])["gel_minutes"]))

    def test_race_day_follows_the_goal(self):
        plain = raceday.race_day_plan(7200, [])
        self.assertEqual(plain["rec"]["target_carbs_per_hour"], 50)
        goal = raceday.race_day_plan(7200, [], fuel_goal=75,
                                     fuel_mode="exact")
        self.assertEqual(goal["rec"]["target_carbs_per_hour"], 75)
        self.assertGreater(len(goal["gels"]), len(plain["gels"]))


class GoalPageTests(FuelingCase):
    def page(self):
        return self.text(self.client.get("/fueling"))

    def set_up_plan(self):
        db.add_best_time("Marathon", fitness.DISTANCES["Marathon"], 18000,
                         "2026-10-18", db_path=self.path)
        plan_store.generate_and_apply(db_path=self.path,
                                      today=date(2026, 11, 16))
        self.app.config["TODAY"] = date(2027, 3, 1)

    def test_the_goal_box_is_on_the_page_with_the_standard_goal(self):
        page = self.page()
        self.assertIn("Your fueling goal", page)
        self.assertRegex(page, r'<input id="goal-input" name="goal" '
                               r'value="60"')
        self.assertIn("Using the standard 60 g/h", page)
        self.assertIn("At 60 g/h, a 2-hour run takes about 120 g", page)
        self.assertIn("Work up to it gradually", page)
        self.assertIn("Use it on every long run", page)
        self.assertRegex(page, r'value="gradual" checked')
        self.assertNotIn("Above 60 g/h takes practice", page)

    def test_the_box_comes_before_the_plan(self):
        page = self.page()
        self.assertLess(page.index('id="goal"'), page.index('id="plan"'))

    def test_the_input_has_a_label(self):
        page = self.page()
        self.assertIn('<label for="goal-input">', page)

    def test_saving_a_goal(self):
        page = self.text(self.post("/fueling/goal",
                                   {"goal": "75", "mode": "gradual"}))
        self.assertIn("Fueling goal saved: 75 g/h", page)
        self.assertEqual(db.get_fuel_goal(self.path),
                         {"goal": 75, "mode": "gradual"})
        self.assertRegex(page, r'name="goal" value="75"')
        self.assertIn("At 75 g/h, a 2-hour run takes about 150 g", page)
        self.assertIn("Above 60 g/h takes practice", page)
        self.assertNotIn("Using the standard 60 g/h", page)

    def test_saving_redirects_back_to_the_goal_box(self):
        response = self.post("/fueling/goal", {"goal": "65"}, follow=False)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith(
            "/fueling#goal"))

    def test_a_missing_mode_is_gradual(self):
        self.post("/fueling/goal", {"goal": "65"})
        self.assertEqual(db.get_fuel_goal(self.path)["mode"], "gradual")

    def test_the_chosen_mode_is_selected_afterwards(self):
        self.post("/fueling/goal", {"goal": "70", "mode": "exact"})
        page = self.page()
        self.assertRegex(page, r'value="exact" checked')
        self.assertNotRegex(page, r'value="gradual" checked')
        self.assertIn("Every run of 75 minutes or more is planned at 70 g/h",
                      page)

    def test_bad_goals_are_refused_and_what_was_typed_is_kept(self):
        self.post("/fueling/goal", {"goal": "70", "mode": "exact"})
        for text, words in [("abc", "number of grams"),
                            ("5", "outside that range"),
                            ("500", "outside that range"),
                            ("", "Enter your fueling goal"),
                            ("65.5", "whole number")]:
            with self.subTest(text=text):
                page = self.text(self.post("/fueling/goal",
                                           {"goal": text, "mode": "gradual"}))
                self.assertIn(words, page)
                self.assertIn('role="alert"', page)
                self.assertIn(f'name="goal" value="{text}"', page)
                self.assertEqual(db.get_fuel_goal(self.path),
                                 {"goal": 70, "mode": "exact"})

    def test_a_bad_mode_is_refused(self):
        page = self.text(self.post("/fueling/goal",
                                   {"goal": "60", "mode": "sometimes"}))
        self.assertIn("Choose how", page)
        self.assertEqual(db.get_fuel_goal(self.path)["goal"], None)

    def test_the_page_still_works_after_a_refused_goal(self):
        run = self.add_run()
        page = self.text(self.post("/fueling/goal", {"goal": "abc"}))
        self.assertIn("Log fueling for a run", page)
        self.assertIn(f'<option value="{run}"', page)

    def test_csrf_is_required(self):
        response = self.client.post("/fueling/goal", data={"goal": "70"})
        self.assertIn(response.status_code, (400, 403))
        self.assertEqual(db.get_fuel_goal(self.path)["goal"], None)

    def test_only_post_saves(self):
        response = self.client.get("/fueling/goal")
        self.assertEqual(response.status_code, 405)

    def test_the_plan_panel_follows_the_goal(self):
        self.set_up_plan()
        page = self.page()
        self.assertIn("Built around your goal of 60 g/h", page)
        self.assertIn("worked up to gradually", page)
        self.assertIn("about 50 g carbs/hour", page)
        self.post("/fueling/goal", {"goal": "40", "mode": "gradual"})
        page = self.page()
        self.assertIn("Built around your goal of 40 g/h", page)
        self.assertIn("about 40 g carbs/hour", page)
        self.post("/fueling/goal", {"goal": "70", "mode": "exact"})
        page = self.page()
        self.assertIn("used on every long run", page)
        self.assertIn("about 70 g carbs/hour", page)
        self.assertIn("Using your fueling goal of 70 g/h", page)

    def test_the_status_line_tracks_your_logs(self):
        self.post("/fueling/goal", {"goal": "70", "mode": "gradual"})
        self.assertIn("With no fueling logs yet, plans start at 50 g/h and "
                      "build toward 70 g/h", self.page())
        run = self.add_run()
        self.post("/fueling", {"run": str(run), "gels": "3", "gel_carbs": "25",
                               "drink": "", "first": "30", "fluids": "30",
                               "electro": "1", "gi": "none", "product": "",
                               "notes": "", "change": ""})
        page = self.page()
        self.assertIn("Your plans are at 50 g/h now, 20 g/h below your "
                      "goal", page)

    def test_the_status_line_when_you_are_at_the_goal(self):
        self.post("/fueling/goal", {"goal": "30", "mode": "gradual"})
        run = self.add_run()
        self.post("/fueling", {"run": str(run), "gels": "3", "gel_carbs": "25",
                               "drink": "", "first": "30", "fluids": "30",
                               "electro": "1", "gi": "none", "product": "",
                               "notes": "", "change": ""})
        self.assertIn("Your plans are at your goal of 30 g/h", self.page())

    def test_the_example_uses_your_gel_size(self):
        run = self.add_run()
        self.post("/fueling", {"run": str(run), "gels": "3",
                               "gel_carbs": "30", "drink": "", "first": "30",
                               "fluids": "30", "electro": "1", "gi": "none",
                               "product": "", "notes": "", "change": ""})
        self.assertIn("roughly 4 gels of 30 g", self.page())

    def test_the_live_example_script_has_the_right_limits(self):
        page = self.page()
        self.assertIn('data-gel="25"', page)
        self.assertRegex(page, r"var low = 30, high = 100;")

    def test_the_goal_box_works_without_javascript(self):
        # The form posts to a normal URL and the example is plain text.
        page = self.page()
        self.assertRegex(page, r'<form method="post" action="/fueling/goal"')
        self.assertIn('id="goal-example"', page)

    def test_the_goal_shows_up_on_the_race_day_page(self):
        db.add_best_time("Marathon", fitness.DISTANCES["Marathon"], 18000,
                         "2026-10-18", db_path=self.path)
        plan_store.generate_and_apply(db_path=self.path,
                                      today=date(2026, 11, 16))
        default = self.text(self.client.get("/race-day"))
        self.post("/fueling/goal", {"goal": "90", "mode": "exact"})
        page = self.text(self.client.get("/race-day"))
        self.assertNotEqual(default, page)
        self.assertIn("90 g", page)


class ChartGoalTests(FuelingCase):
    POINTS = [(date(2026, 12, 5), 48.0, "none"),
              (date(2026, 12, 12), 52.0, "mild")]

    def test_the_chart_data_carries_the_goal(self):
        self.assertEqual(charts.load_all(self.path, date(2026, 11, 18))
                         ["fuel_goal"], 60)
        db.save_fuel_goal(75, "gradual", self.path)
        self.assertEqual(charts.load_all(self.path, date(2026, 11, 18))
                         ["fuel_goal"], 75)

    def test_the_reference_line_is_the_goal(self):
        spec = chart_spec.fueling_spec(self.POINTS, 75)
        self.assertEqual(spec["refs"], [{"y": 75, "dash": True,
                                         "label": "Fueling goal (75 g/h)"}])

    def test_the_axis_leaves_room_above_a_high_goal(self):
        spec = chart_spec.fueling_spec(self.POINTS, 100)
        self.assertGreaterEqual(spec["ymax"], 110)
        self.assertEqual(chart_spec.fueling_spec(self.POINTS, 60)["ymax"], 70)

    def test_build_all_passes_the_goal_on(self):
        data = charts.load_all(self.path, date(2026, 11, 18))
        data["fuel_goal"] = 85
        data["fueling"] = self.POINTS
        specs = chart_spec.build_all(data, "half-marathon")
        fueling = [s for s in specs if s["id"] == "fueling"][0]
        self.assertEqual(fueling["refs"][0]["label"], "Fueling goal (85 g/h)")

    def test_the_picture_fallback_draws_with_the_goal(self):
        fig = Figure()
        chart_draw.draw_fueling(fig, self.POINTS, 75)
        labels = [t.get_text() for t in fig.axes[0].get_legend().get_texts()]
        self.assertIn("Fueling goal (75 g/h)", labels)
        self.assertGreaterEqual(fig.axes[0].get_ylim()[1], 85)

    def test_the_charts_page_shows_the_saved_goal(self):
        run = self.add_run()
        db.add_fueling_log(run, carbs_per_hour_g=48, gels_taken=3,
                           first_fuel_minute=30, fluids_oz=20,
                           used_electrolytes=1, gi_rating="none",
                           carbs_per_gel_g=25, db_path=self.path)
        db.save_fuel_goal(72, "gradual", self.path)
        page = self.text(self.client.get("/charts"))
        self.assertIn("Fueling goal (72 g/h)", page)
        self.assertNotIn("Starting target", page)
        png = self.client.get("/charts/fueling.png")
        self.assertEqual(png.status_code, 200)


if __name__ == "__main__":
    unittest.main()
