"""Tests for temperature adjustment (weather_adjust.py) and where it reaches:
tempo-run fitness, race results, the easy-pace check, suggestions, the log
and Best Times pages, and Apple Health imports."""

import unittest
from datetime import date

import activity_import as ai
import db
import fitness
import results
import run_estimate
import weather_adjust as wa
from tests.test_run_estimate import TODAY, log, race, tempo_seconds
from tests.test_web_log import WebCase

MARATHON = fitness.DISTANCES["Marathon"]


class SlowdownTests(unittest.TestCase):
    def test_no_adjustment_from_50_to_75(self):
        for temp in (None, 50, 55, 65, 70, 75):
            self.assertEqual(wa.slowdown(temp), 0.0)
            self.assertEqual(wa.adjust_seconds(3600, temp), 3600)

    def test_cold_below_50_gives_a_small_adjustment_that_grows(self):
        self.assertGreater(wa.slowdown(49), 0.0)
        self.assertLess(wa.slowdown(49.5), 0.001)         # no jump at 50
        self.assertAlmostEqual(wa.slowdown(30), 0.005)
        self.assertAlmostEqual(wa.slowdown(20), 0.015)
        self.assertEqual(wa.slowdown(-15), 0.03)          # capped
        values = [wa.slowdown(t) for t in range(50, -1, -5)]
        self.assertEqual(values, sorted(values))
        self.assertLess(wa.slowdown(20), wa.slowdown(80))

    def test_a_cold_run_counts_as_a_faster_pace(self):
        self.assertAlmostEqual(wa.adjust_pace(600, 20), 600 / 1.015)

    def test_heat_over_75_slows_you_more_and_more(self):
        values = [wa.slowdown(t) for t in range(75, 100, 5)]
        self.assertEqual(values, sorted(values))
        self.assertAlmostEqual(wa.slowdown(80), 0.08)
        self.assertAlmostEqual(wa.slowdown(85), 0.115)
        # between table points it is a straight line
        self.assertAlmostEqual(wa.slowdown(77.5), 0.04)

    def test_no_sudden_jump_just_above_75(self):
        self.assertLess(wa.slowdown(75.5), 0.01)
        self.assertGreater(wa.slowdown(76), 0.0)

    def test_heat_is_capped(self):
        self.assertEqual(wa.slowdown(95), 0.20)
        self.assertEqual(wa.slowdown(115), 0.20)

    def test_adjusted_time_is_never_longer(self):
        for temp in range(-20, 121, 5):
            self.assertLessEqual(wa.adjust_seconds(3000, temp), 3000)
            self.assertLessEqual(wa.adjust_pace(600, temp), 600)

    def test_a_hot_run_counts_as_a_faster_pace(self):
        self.assertAlmostEqual(wa.adjust_pace(594, 80), 594 / 1.08)

    def test_parse_temperature(self):
        self.assertEqual(wa.parse_temperature("88"), 88.0)
        self.assertEqual(wa.parse_temperature(" 88 F "), 88.0)
        self.assertEqual(wa.parse_temperature("88°F"), 88.0)
        self.assertEqual(wa.parse_temperature("-5"), -5.0)
        self.assertIsNone(wa.parse_temperature(""))
        self.assertIsNone(wa.parse_temperature(None))
        for bad in ("hot", "88 C hot", "300", "-90"):
            with self.assertRaises(ValueError):
                wa.parse_temperature(bad)

    def test_wording(self):
        self.assertEqual(wa.effect_text(50), "")
        self.assertEqual(wa.effect_text(75), "")          # nothing at 75
        self.assertEqual(wa.effect_text(75.5), "")        # under 1%
        self.assertEqual(wa.effect_text(80),
                         "about 8% slower than ideal conditions at 80 F")
        self.assertEqual(wa.temp_text(88.5), "88.5 F")
        self.assertEqual(wa.temp_text(None), "")
        self.assertEqual(wa.weather_word(90), "hot")
        self.assertEqual(wa.weather_word(20), "cold")
        self.assertEqual(wa.weather_word(75), "")
        self.assertEqual(wa.weather_word(50), "")
        self.assertEqual(wa.weather_word(49), "cold")

    def test_heat_raises_heart_rate_from_65_up(self):
        self.assertTrue(wa.is_hot(65))
        self.assertFalse(wa.is_hot(64))
        self.assertFalse(wa.is_hot(None))


def hot_log(vdot, temp, ident=1, day="2026-11-10", miles=4):
    """A tempo run that is slower only because of the heat."""
    seconds = tempo_seconds(vdot, miles) * (1 + wa.slowdown(temp))
    row = log(day, "tempo", miles, seconds, ident)
    row["temp_f"] = temp
    return row


class FitnessTests(unittest.TestCase):
    def test_hot_tempo_run_gives_the_same_fitness_as_a_cool_one(self):
        cool = run_estimate.qualifying_runs([log("2026-11-10", "tempo", 4,
                                                 tempo_seconds(48, 4))])
        hot = run_estimate.qualifying_runs([hot_log(48, 85)])
        self.assertAlmostEqual(hot[0]["vdot"], cool[0]["vdot"], places=6)
        self.assertGreater(hot[0]["pace"], cool[0]["pace"])    # shown as run
        self.assertAlmostEqual(hot[0]["adj_pace"], cool[0]["pace"])

    def test_without_a_temperature_a_hot_run_does_look_less_fit(self):
        row = hot_log(48, 85)
        row.pop("temp_f")
        self.assertLess(run_estimate.qualifying_runs([row])[0]["vdot"], 47)

    def test_hot_runs_do_not_drag_fitness_down_between_races(self):
        base = fitness.vdot_from_performance(2820, fitness.DISTANCES["10K"])
        runs = [hot_log(base, 88, i, d) for i, d in
                enumerate(["2026-11-10", "2026-11-03", "2026-10-27"])]
        adjusted = run_estimate.estimate(runs, TODAY, [race("2026-10-01")])
        self.assertAlmostEqual(adjusted["vdot"], round(base * 2) / 2)
        for r in runs:
            r.pop("temp_f")
        plain = run_estimate.estimate(runs, TODAY, [race("2026-10-01")])
        self.assertLess(plain["vdot"], adjusted["vdot"])

    def test_a_good_hot_run_counts_as_better_than_it_looks(self):
        """Running your usual tempo pace in the heat means you are fitter."""
        usual = log("2026-11-10", "tempo", 4, tempo_seconds(48, 4))
        usual["temp_f"] = 85
        self.assertGreater(run_estimate.qualifying_runs([usual])[0]["vdot"], 50)

    def test_easy_check_uses_ideal_weather_pace(self):
        paces = fitness.training_paces(45)
        # runs slowed by 8% in 80 F weather: too slow if taken at face value
        slow = paces["easy_slow"] * 1.08 + 31
        rows = []
        for i in range(4):
            row = log(f"2026-11-{10 + i:02d}", "easy", 4, slow * 4, i)
            rows.append(row)
        self.assertEqual(run_estimate.easy_check(rows, TODAY, 45)["verdict"],
                         "slow")
        for row in rows:
            row["temp_f"] = 80
        self.assertEqual(run_estimate.easy_check(rows, TODAY, 45)["verdict"],
                         "in_range")

    def test_adjusted_result_row_reports_weather_adjusted_runs(self):
        base = fitness.vdot_from_performance(2820, fitness.DISTANCES["10K"])
        runs = [hot_log(base + 2, 90, i, d) for i, d in
                enumerate(["2026-11-10", "2026-11-03", "2026-10-27"])]
        rows = run_estimate.adjusted_results([race("2026-10-01")], runs, TODAY)
        self.assertEqual(rows[-1]["weather_adjusted_runs"], 3)


class ResultsTests(WebCase):
    def test_hot_race_counts_as_its_ideal_weather_time(self):
        db.add_best_time("Marathon", MARATHON, 18000, "2026-10-18",
                         temp_f=85, db_path=self.path)
        row = results.real_results(self.path)[0]
        self.assertEqual(row["actual_seconds"], 18000)
        self.assertAlmostEqual(row["time_seconds"], 18000 / 1.115, delta=1)
        self.assertIn("counts as", results.time_phrase(row))
        self.assertIn("85 F", results.time_phrase(row))
        # and so the fitness score is higher than from the plain time
        hot_vdot = fitness.best_fitness_source([row])[0]
        plain = fitness.vdot_from_performance(18000, MARATHON)
        self.assertGreater(hot_vdot, plain)

    def test_comfortable_or_missing_temperature_changes_nothing(self):
        db.add_best_time("5K", 3.1069, 1500, "2026-10-01", temp_f=50,
                         db_path=self.path)
        db.add_best_time("10K", 6.2137, 3200, "2026-10-02", db_path=self.path)
        for row in results.real_results(self.path):
            self.assertNotIn("actual_seconds", row)
            self.assertEqual(results.time_phrase(row),
                             fitness.format_time(row["time_seconds"]))

    def test_logged_race_runs_are_adjusted_too(self):
        db.add_run_log("2026-11-01", "race", 6.2137, 3000, temp_f=80,
                       db_path=self.path)
        row = results.real_results(self.path)[0]
        self.assertEqual(row["actual_seconds"], 3000)
        self.assertAlmostEqual(row["time_seconds"], 3000 / 1.08, delta=1)


class PageTests(WebCase):
    def test_temperature_is_saved_with_a_run(self):
        self.post("/log", self.run_form(temp="88"))
        self.assertEqual(self.logs()[0]["temp_f"], 88.0)

    def test_blank_temperature_is_saved_as_none(self):
        self.post("/log", self.run_form())
        self.assertIsNone(self.logs()[0]["temp_f"])

    def test_bad_temperature_is_refused_with_a_message(self):
        page = self.text(self.post("/log", self.run_form(temp="very hot")))
        self.assertIn("Temperature should be a number", page)
        self.assertEqual(self.logs(), [])

    def test_history_explains_the_adjustment(self):
        self.post("/log", self.run_form(temp="88", distance="4",
                                        time="40:00"))
        page = self.text(self.client.get("/log"))
        self.assertIn("88 F", page)
        self.assertIn("counts as", page)
        self.assertIn("/mi for fitness", page)

    def test_edit_form_shows_and_changes_the_temperature(self):
        self.post("/log", self.run_form(temp="88"))
        run_id = self.logs()[0]["id"]
        self.assertIn('value="88"', self.text(self.client.get(f"/log/edit/{run_id}")))
        self.post(f"/log/edit/{run_id}", self.run_form(temp="70"))
        self.assertEqual(self.logs()[0]["temp_f"], 70.0)
        self.post(f"/log/edit/{run_id}", self.run_form(temp=""))
        self.assertIsNone(self.logs()[0]["temp_f"])

    def test_dashboard_quick_log_takes_a_temperature(self):
        self.post("/log/quick", {"type": "easy", "distance": "3",
                                 "time": "38:00", "temp": "90"})
        self.assertEqual(self.logs()[0]["temp_f"], 90.0)

    def test_best_times_form_takes_a_temperature(self):
        self.post("/best-times", {"distance": "10K", "time": "50:00",
                                  "date": "2026-11-01", "temp": "85",
                                  "notes": ""})
        row = db.get_best_times(self.path)[0]
        self.assertEqual(row["temp_f"], 85.0)
        page = self.text(self.client.get("/best-times"))
        self.assertIn("counts as", page)
        self.assertIn("in ideal weather", page)

    def test_best_times_rejects_a_bad_temperature(self):
        page = self.text(self.post("/best-times", {
            "distance": "10K", "time": "50:00", "date": "2026-11-01",
            "temp": "999", "notes": ""}))
        self.assertIn("Temperature should be between", page)
        self.assertEqual(db.get_best_times(self.path), [])

    def test_tempo_card_shows_the_adjusted_pace(self):
        db.add_best_time("10K", 6.2137, 2820, "2026-10-01", db_path=self.path)
        for day in ("2026-11-10", "2026-11-12", "2026-11-14"):
            db.add_run_log(day, "tempo", 4, 1800, temp_f=88, db_path=self.path)
        page = self.text(self.client.get("/best-times"))
        self.assertIn("88 F: counts as", page)


APPLE_WEATHER = """<?xml version="1.0" encoding="UTF-8"?>
<HealthData locale="en_US">
 <Workout workoutActivityType="HKWorkoutActivityTypeRunning" duration="48.5"
   durationUnit="min" totalDistance="5.2" totalDistanceUnit="mi"
   startDate="2026-11-03 07:30:12 -0700">
   <MetadataEntry key="HKWeatherTemperature" value="86 degF"/>
 </Workout>
 <Workout workoutActivityType="HKWorkoutActivityTypeRunning" duration="30"
   durationUnit="min" totalDistance="3.1" totalDistanceUnit="mi"
   startDate="2026-11-04 18:00:00 -0700">
   <MetadataEntry key="HKWeatherTemperature" value="30 degC"/>
 </Workout>
 <Workout workoutActivityType="HKWorkoutActivityTypeRunning" duration="30"
   durationUnit="min" totalDistance="3.1" totalDistanceUnit="mi"
   startDate="2026-11-05 18:00:00 -0700"/>
 <Workout workoutActivityType="HKWorkoutActivityTypeRunning" duration="30"
   durationUnit="min" totalDistance="3.1" totalDistanceUnit="mi"
   startDate="2026-11-06 18:00:00 -0700">
   <MetadataEntry key="HKWeatherTemperature" value="9999 degF"/>
 </Workout>
</HealthData>
"""


class ImportTests(unittest.TestCase):
    def test_apple_health_weather_is_read(self):
        runs = ai.parse_upload("export.xml", APPLE_WEATHER.encode(),
                               today=date(2026, 11, 18))["runs"]
        by_day = {r["date"]: r["temp"] for r in runs}
        self.assertEqual(by_day["2026-11-03"], 86)
        self.assertEqual(by_day["2026-11-04"], 86.0)        # 30 C
        self.assertIsNone(by_day["2026-11-05"])             # none recorded
        self.assertIsNone(by_day["2026-11-06"])             # not believable

    def test_csv_runs_have_no_temperature(self):
        text = ("Date,Distance,Time\n2026-11-03,5,45:00\n")
        runs = ai.parse_upload("runs.csv", text.encode(),
                               today=date(2026, 11, 18))["runs"]
        self.assertIsNone(runs[0]["temp"])


class ImportPageTests(WebCase):
    def test_imported_temperature_is_shown_and_saved_after_review(self):
        import io
        response = self.client.post("/log/import-file", data={
            "csrf_token": "test-token", "zone": "America/Denver",
            "unit": "miles", "days": "365",
            "file": (io.BytesIO(APPLE_WEATHER.encode()), "export.xml")},
            content_type="multipart/form-data")
        url = response.headers["Location"]
        review = self.text(self.client.get(url))
        self.assertIn("Temp", review)
        self.assertIn("86", review)
        self.client.post(url, data={"csrf_token": "test-token"})
        temps = sorted(r["temp_f"] for r in self.logs()
                       if r["temp_f"] is not None)
        self.assertEqual(temps, [86.0, 86.0])


if __name__ == "__main__":
    unittest.main()
