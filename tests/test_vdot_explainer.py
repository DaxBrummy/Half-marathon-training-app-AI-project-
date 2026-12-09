"""Tests for the "What is VDOT?" page: vdot_explainer.py (the numbers and
rules), the step-by-step working in fitness.vdot_steps, the /vdot page, and
the "?" links that lead to it."""

import os
import re
import tempfile
import unittest
from datetime import date

import db
import fitness
import pace_progress
import proposals
import results
import run_estimate
import vdot_explainer as ve
import weather_adjust
from tests.test_web_log import WebCase, TODAY


class StepsTests(unittest.TestCase):
    """fitness.vdot_steps shows the working; it must agree with the real
    calculation for every result, or the page would be explaining something
    the app does not do."""

    def test_matches_the_real_calculation(self):
        for label, seconds in (("5K", 1500), ("10K", 3000), ("10K", 2700),
                               ("Half Marathon", 6600), ("Marathon", 13500),
                               ("Mile", 330)):
            miles = fitness.DISTANCES[label]
            steps = fitness.vdot_steps(seconds, miles)
            self.assertAlmostEqual(
                steps["vdot"], fitness.vdot_from_performance(seconds, miles),
                places=9, msg=label)

    def test_the_four_numbers_multiply_back(self):
        st = fitness.vdot_steps(3000, fitness.DISTANCES["10K"])
        self.assertAlmostEqual(st["vo2"] / st["fraction"], st["vdot"])
        self.assertAlmostEqual(st["velocity"], st["meters"] / st["minutes"])
        self.assertAlmostEqual(st["minutes"], 50.0)

    def test_known_example(self):
        st = fitness.vdot_steps(3000, fitness.DISTANCES["10K"])
        self.assertAlmostEqual(st["velocity"], 200.0, places=1)
        self.assertAlmostEqual(st["vo2"], 36.0, places=1)
        self.assertAlmostEqual(st["fraction"], 0.900, places=3)
        self.assertAlmostEqual(st["vdot"], 40.0, places=1)

    def test_helpers_are_the_ones_the_calculation_uses(self):
        self.assertIs(fitness.oxygen_cost, fitness._oxygen_cost)
        self.assertIs(fitness.fraction_of_max, fitness._fraction_of_max)

    def test_riegel_exponents_are_the_ones_predict_time_uses(self):
        miles = fitness.DISTANCES["10K"]
        half = fitness.HALF_MARATHON_MILES
        self.assertAlmostEqual(
            fitness.predict_time(3000, miles, half),
            fitness.riegel_predict(3000, miles, half,
                                   fitness.RIEGEL_EXPONENT))
        marathon = fitness.DISTANCES["Marathon"]
        fifty_k = fitness.DISTANCES["50K"]
        expected = (fitness.riegel_predict(3000, miles, marathon)
                    * (fifty_k / marathon) ** fitness.ULTRA_EXPONENT)
        self.assertAlmostEqual(fitness.predict_time(3000, miles, fifty_k),
                               expected)


class DescribeTests(unittest.TestCase):
    def row(self, label, miles, seconds, **extra):
        return dict(distance_label=label, distance_miles=miles,
                    time_seconds=seconds, **extra)

    def test_standard_distances(self):
        self.assertEqual(ve.describe_result(self.row("10K", 6.2, 3000)),
                         "a 10K in 50:00")
        self.assertEqual(ve.describe_result(
            self.row("Half Marathon", 13.1, 6600)),
            "a Half Marathon in 1:50:00")

    def test_labels_that_do_not_take_an_a(self):
        self.assertEqual(ve.describe_result(self.row("10 Miles", 10, 4800)),
                         "10 Miles in 1:20:00")

    def test_a_race_logged_as_a_run(self):
        row = self.row(results.RACE_RUN_LABEL, 6.2, 2880)
        self.assertEqual(ve.describe_result(row), "a 6.2-mile race in 48:00")

    def test_a_weather_adjusted_result_says_so(self):
        row = self.row("10K", 6.2, 3000, actual_seconds=3150, temp_f=88.0)
        text = ve.describe_result(row)
        self.assertIn("52:30", text)
        self.assertIn("88 F", text)
        self.assertIn("50:00", text)


class BuildWithoutDataTests(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        db.init_db(self.path)

    def tearDown(self):
        os.remove(self.path)

    def test_no_score_uses_a_made_up_example(self):
        view = ve.build(self.path, date(2026, 11, 28))
        self.assertFalse(view["has_score"])
        self.assertFalse(view["example"]["yours"])
        self.assertEqual(view["example"]["text"], "a 10K in 50:00")
        self.assertEqual(view["example"]["vdot"], "40.0")
        self.assertNotIn("paces", view)
        self.assertNotIn("across", view)

    def test_four_steps_whose_last_line_is_the_answer(self):
        view = ve.build(self.path, date(2026, 11, 28))
        self.assertEqual(len(view["steps"]), 4)
        self.assertTrue(view["steps"][-1]["work"].endswith("= 40.0"))

    def test_example_scores_table_has_no_you_row(self):
        view = ve.build(self.path, date(2026, 11, 28))
        self.assertFalse(any(r["mine"] for r in view["scores"]))
        self.assertEqual([r["score"] for r in view["scores"]],
                         [f"{s:g}" for s in ve.EXAMPLE_SCORES])


class BuildWithDataTests(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        db.init_db(self.path)
        self.today = date(2026, 11, 28)

    def tearDown(self):
        os.remove(self.path)

    def race(self, label="10K", seconds=3000, day="2026-10-20", temp_f=None):
        db.add_best_time(label, fitness.DISTANCES[label], seconds, day,
                         notes=None, db_path=self.path, temp_f=temp_f)

    def tempo(self, day, minutes):
        db.add_run_log(day, "tempo", 3.0, minutes * 60, db_path=self.path)

    def test_your_race_is_the_worked_example(self):
        self.race()
        view = ve.build(self.path, self.today)
        self.assertTrue(view["has_score"])
        self.assertTrue(view["example"]["yours"])
        self.assertEqual(view["example"]["text"], "a 10K in 50:00")
        self.assertEqual(view["example"]["vdot"], view["score"])
        self.assertEqual(view["score"], "40.0")

    def test_the_example_score_is_the_apps_own_score(self):
        self.race("5K", 1380)
        view = ve.build(self.path, self.today)
        expected = fitness.vdot_from_performance(1380, fitness.DISTANCES["5K"])
        self.assertEqual(view["score"], f"{expected:.1f}")
        self.assertEqual(view["example"]["vdot"], view["score"])

    def test_the_best_result_is_the_example_not_the_latest(self):
        self.race("10K", 3000, "2026-09-01")       # 40.0
        self.race("10K", 3300, "2026-10-20")       # slower, but newer
        view = ve.build(self.path, self.today)
        self.assertIn("50:00", view["example"]["text"])

    def test_weather_adjusted_race_uses_the_adjusted_time(self):
        self.race(seconds=3000, temp_f=88.0)
        view = ve.build(self.path, self.today)
        self.assertTrue(view["example"]["adjusted"])
        adjusted = results.real_results(self.path)[0]["time_seconds"]
        self.assertLess(adjusted, 3000)
        self.assertEqual(
            view["example"]["vdot"],
            f"{fitness.vdot_from_performance(adjusted, fitness.DISTANCES['10K']):.1f}")

    def test_tempo_runs_make_the_score_blended_and_are_explained(self):
        self.race()
        for day, minutes in (("2026-11-10", 24), ("2026-11-17", 23.5),
                             ("2026-11-24", 23.6)):
            self.tempo(day, minutes)
        view = ve.build(self.path, self.today)
        self.assertIn("tempo runs", view["based_on"])
        facts = dict(view["right_now"])
        self.assertIn("In use", facts)
        self.assertIn("From your tempo runs alone", facts)
        self.assertIn("3 runs counted", facts["From your tempo runs alone"])
        # the example is still the real race, not the stand-in
        self.assertEqual(view["example"]["text"], "a 10K in 50:00")
        self.assertTrue(view["example"]["yours"])

    def test_no_tempo_runs_says_so(self):
        self.race()
        view = ve.build(self.path, self.today)
        facts = dict(view["right_now"])
        self.assertIn("Tempo runs", facts)
        self.assertIn("race results alone", facts["Tempo runs"])

    def test_your_row_is_in_the_score_table_in_order(self):
        self.race()
        view = ve.build(self.path, self.today)
        scores = [float(r["score"]) for r in view["scores"]]
        self.assertEqual(scores, sorted(scores))
        mine = [r for r in view["scores"] if r["mine"]]
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]["score"], "40.0")
        # 40 is one of the example scores, so it is not listed twice
        self.assertEqual(scores.count(40.0), 1)

    def test_your_distances_table_has_both_predictions(self):
        self.race()
        view = ve.build(self.path, self.today)
        names = [a["name"] for a in view["across"]]
        self.assertEqual(names, list(ve.TABLE_DISTANCES))
        half = next(a for a in view["across"] if a["name"] == "Half Marathon")
        score = fitness.vdot_from_performance(3000, fitness.DISTANCES["10K"])
        self.assertEqual(half["vdot_time"], fitness.format_time(
            fitness.time_from_vdot(score, fitness.HALF_MARATHON_MILES)))
        self.assertEqual(half["predicted"], fitness.format_time(
            fitness.predict_time(3000, fitness.DISTANCES["10K"],
                                 fitness.HALF_MARATHON_MILES)))

    def test_paces_table_matches_training_paces(self):
        self.race()
        view = ve.build(self.path, self.today)
        paces = fitness.training_paces(fitness.vdot_from_performance(
            3000, fitness.DISTANCES["10K"]))
        by_name = {p["name"]: p for p in view["paces"]}
        self.assertEqual(by_name["Tempo"]["pace"],
                         fitness.format_pace(paces["tempo"]))
        self.assertEqual(by_name["Intervals"]["pace"],
                         fitness.format_pace(paces["interval"]))
        easy = by_name["Easy / long run"]
        self.assertEqual(easy["range"],
                         f"{fitness.format_pace(paces['easy_fast'])}–"
                         f"{fitness.format_pace(paces['easy_slow'])}")
        self.assertIn("88%", by_name["Tempo"]["how"])
        self.assertIn("98%", by_name["Intervals"]["how"])
        self.assertIn("70%", easy["how"])

    def test_one_point_is_worth_the_difference_between_neighbours(self):
        self.race()
        view = ve.build(self.path, self.today)
        half = fitness.HALF_MARATHON_MILES
        score = fitness.vdot_from_performance(3000, fitness.DISTANCES["10K"])
        gain = (fitness.time_from_vdot(score, half)
                - fitness.time_from_vdot(score + 1, half))
        self.assertEqual(view["one_point"]["half_seconds"], round(gain))
        self.assertTrue(view["one_point_is_yours"])


class RulesAreTheRealSettingsTests(unittest.TestCase):
    """The page quotes the app's rules. They must be read from the modules
    that apply them, so the page cannot drift out of date."""

    def test_rules_come_from_the_modules(self):
        r = ve._how_the_app_picks()
        self.assertEqual(r["ideal_low"], weather_adjust.IDEAL_LOW_F)
        self.assertEqual(r["ideal_high"], weather_adjust.IDEAL_HIGH_F)
        self.assertEqual(r["window_weeks"], run_estimate.WINDOW_DAYS // 7)
        self.assertEqual(r["max_runs"], run_estimate.MAX_RUNS_USED)
        self.assertEqual(r["min_tempo_minutes"], run_estimate.MIN_SECONDS // 60)
        self.assertEqual(r["fair_runs"], run_estimate.FAIR_RUNS)
        self.assertEqual(r["min_runs_no_race"], run_estimate.MIN_RUNS_NO_RACE)
        self.assertEqual(r["plan_change_min"],
                         f"{proposals.FITNESS_CHANGE_MIN:g}")
        self.assertEqual(r["tempo_change_min"],
                         f"{proposals.TEMPO_CHANGE_MIN:g}")
        self.assertEqual(r["riegel"], f"{fitness.RIEGEL_EXPONENT:g}")
        self.assertEqual(r["ultra"], f"{fitness.ULTRA_EXPONENT:g}")
        self.assertEqual(r["weekly_gain"],
                         f"{pace_progress.MAX_WEEKLY_GAIN * 100:g}")

    def test_a_changed_setting_changes_the_page_text(self):
        old = weather_adjust.IDEAL_LOW_F
        try:
            weather_adjust.IDEAL_LOW_F = 50          # your own Mac's value
            self.assertEqual(ve._how_the_app_picks()["ideal_low"], 50)
        finally:
            weather_adjust.IDEAL_LOW_F = old

    def test_blend_numbers_are_what_the_estimate_really_uses(self):
        """Run the estimate with 3 tempo runs and with 2 and compare the
        weight it reports with what the page says."""
        r = ve._how_the_app_picks()
        real = [{"id": None, "distance_label": "10K",
                 "distance_miles": fitness.DISTANCES["10K"],
                 "time_seconds": 3000, "date": "2026-11-01", "notes": ""}]

        def log(day):
            return {"date": day, "workout_type": "tempo",
                    "distance_miles": 3.0, "duration_seconds": 1440,
                    "temp_f": None}

        today = date(2026, 11, 28)
        three = run_estimate.estimate(
            [log("2026-11-05"), log("2026-11-12"), log("2026-11-19")],
            today, real)
        two = run_estimate.estimate(
            [log("2026-11-12"), log("2026-11-19")], today, real)
        self.assertEqual(f"{round(three['weight'] * 100)}", r["blend_many"])
        self.assertEqual(f"{round(two['weight'] * 100)}", r["blend_few"])

    def test_old_race_blend_numbers(self):
        r = ve._how_the_app_picks()
        real = [{"id": None, "distance_label": "10K",
                 "distance_miles": fitness.DISTANCES["10K"],
                 "time_seconds": 3000, "date": "2026-02-01", "notes": ""}]
        logs = [{"date": d, "workout_type": "tempo", "distance_miles": 3.0,
                 "duration_seconds": 1440, "temp_f": None}
                for d in ("2026-11-05", "2026-11-12", "2026-11-19")]
        est = run_estimate.estimate(logs, date(2026, 11, 28), real)
        self.assertEqual(f"{round(est['weight'] * 100)}", r["blend_many_old"])


class VdotPageTests(WebCase):
    def add_result(self, label="10K", time="50:00", day="2026-11-01"):
        self.post("/best-times", {"distance": label, "time": time,
                                  "date": day, "temp": "", "notes": ""})

    def test_page_loads_without_any_results(self):
        response = self.client.get("/vdot")
        self.assertEqual(response.status_code, 200)
        page = self.text(response)
        self.assertIn("What is VDOT?", page)
        self.assertIn("You don't have a score yet", page)
        self.assertIn("made-up result", page)

    def test_page_loads_with_a_result(self):
        self.add_result()
        page = self.text(self.client.get("/vdot"))
        self.assertIn("Your fitness score right now", page)
        self.assertIn("your result: a 10K in 50:00", page)
        self.assertIn("Where your training paces come from", page)
        self.assertIn("What your score means at each distance", page)
        self.assertNotIn("You don't have a score yet", page)

    def test_page_shows_every_step_and_section(self):
        self.add_result()
        page = self.text(self.client.get("/vdot"))
        for text in ("Work out your speed", "How much oxygen that speed costs",
                     "How much of your maximum you used", "Divide",
                     "How the app picks your score", "What it is used for",
                     "What it can't tell you", "What different scores look like"):
            self.assertIn(text, page)
        for anchor in ("what", "calc", "picks", "uses", "limits", "table",
                       "tempo", "weather", "paces", "share"):
            self.assertIn(f'id="{anchor}"', page, anchor)

    def test_table_of_contents_links_point_at_real_sections(self):
        self.add_result()
        page = self.text(self.client.get("/vdot"))
        for target in re.findall(r'<a href="#(\w+)">', page):
            self.assertIn(f'id="{target}"', page, target)

    def test_the_page_is_numbers_from_the_calculation(self):
        self.add_result()
        page = self.text(self.client.get("/vdot"))
        self.assertIn("= 40.0", page)
        self.assertIn("VDOT of <strong>40.0</strong>", page)

    def test_best_times_tab_stays_highlighted(self):
        page = self.text(self.client.get("/vdot"))
        active = re.findall(r'<a href="([^"]+)" class="active"', page)
        self.assertEqual(active, ["/best-times"])

    def test_other_pages_still_highlight_their_own_tab(self):
        page = self.text(self.client.get("/best-times"))
        self.assertEqual(
            re.findall(r'<a href="([^"]+)" class="active"', page),
            ["/best-times"])
        page = self.text(self.client.get("/charts"))
        self.assertEqual(
            re.findall(r'<a href="([^"]+)" class="active"', page),
            ["/charts"])

    def test_page_reads_your_weather_limits(self):
        old = weather_adjust.IDEAL_LOW_F
        try:
            weather_adjust.IDEAL_LOW_F = 50
            page = self.text(self.client.get("/vdot"))
        finally:
            weather_adjust.IDEAL_LOW_F = old
        self.assertIn("colder than 50 F", page)

    def test_it_is_a_get_only_page(self):
        response = self.client.post("/vdot", data={"csrf_token": "test-token"})
        self.assertEqual(response.status_code, 405)


class HelpLinkTests(WebCase):
    def add_result(self):
        self.post("/best-times", {"distance": "10K", "time": "50:00",
                                  "date": "2026-11-01", "temp": "",
                                  "notes": ""})

    def help_hrefs(self, page):
        return re.findall(r'<a class="help-link" href="([^"]+)"', page)

    def test_best_times_has_question_mark_links(self):
        self.add_result()
        hrefs = self.help_hrefs(self.text(self.client.get("/best-times")))
        self.assertIn("/vdot", hrefs)               # next to "Fitness score (VDOT)"
        self.assertIn("/vdot#paces", hrefs)         # on the Training paces card

    def test_best_times_tempo_links_appear_with_tempo_runs(self):
        self.add_result()
        for day in ("2026-11-10", "2026-11-14", "2026-11-17"):
            db.add_run_log(day, "tempo", 3.0, 24 * 60, db_path=self.path)
        page = self.text(self.client.get("/best-times"))
        hrefs = self.help_hrefs(page)
        self.assertIn("/vdot#picks", hrefs)
        self.assertGreaterEqual(hrefs.count("/vdot#tempo"), 2)

    def test_empty_best_times_links_to_the_explainer(self):
        page = self.text(self.client.get("/best-times"))
        self.assertIn('href="/vdot"', page)

    def test_dashboard_fitness_tile_has_a_link(self):
        self.add_result()
        page = self.text(self.client.get("/"))
        tile = re.search(r'Fitness score\s*<a class="help-link" href="([^"]+)"',
                         page)
        self.assertIsNotNone(tile)
        self.assertEqual(tile.group(1), "/vdot")

    def test_only_the_fitness_tile_has_one(self):
        self.add_result()
        page = self.text(self.client.get("/"))
        self.assertEqual(len(self.help_hrefs(page)), 1)

    def test_every_link_target_opens(self):
        self.add_result()
        for url in ("/best-times", "/"):
            for href in self.help_hrefs(self.text(self.client.get(url))):
                self.assertEqual(
                    self.client.get(href.split("#")[0]).status_code, 200)

    def test_links_are_labelled_for_screen_readers(self):
        self.add_result()
        page = self.text(self.client.get("/best-times"))
        for match in re.findall(r'<a class="help-link"[^>]*>', page):
            self.assertIn("aria-label=", match)
            self.assertIn("title=", match)


if __name__ == "__main__":
    unittest.main()
