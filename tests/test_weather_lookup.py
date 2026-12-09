"""Tests for weather_lookup.py and for the temperatures the Strava sync fills in.
A pretend weather service (a function) replaces the internet."""

import unittest
import urllib.parse
from datetime import date, datetime

import db
import strava_sync as ss
import weather_lookup as wl
from tests.test_strava import (DbCase, FakeStrava, NOW, activity)
from tests import test_strava
from tests.test_web_log import TODAY, TOKEN, WebCase

SLC = [40.7661, -111.8906]


class FakeWeather:
    """Stands in for weather_lookup.fetch: temperature = 40 + 2 x hour of day,
    for every day from Nov 1 to Nov 20, 2026. Records every address asked."""

    def __init__(self, fail=None):
        self.urls = []
        self.fail = fail

    def __call__(self, url):
        self.urls.append(url)
        if self.fail:
            raise self.fail
        times, temps = [], []
        for day in range(1, 21):
            for hour in range(24):
                times.append(f"2026-11-{day:02d}T{hour:02d}:00")
                temps.append(40 + 2 * hour)
        return {"hourly": {"time": times, "temperature_2m": temps}}

    def query(self, index=0):
        return urllib.parse.parse_qs(urllib.parse.urlparse(self.urls[index]).query)


class LookupTests(unittest.TestCase):
    def test_blends_between_the_two_hours(self):
        w = FakeWeather()
        t = wl.temperature_at(40.77, -111.89, datetime(2026, 11, 17, 7, 15),
                              today=date(2026, 11, 18), fetch=w)
        self.assertEqual(t, 54.5)                   # 54 at 7:00, 56 at 8:00

    def test_uses_the_midpoint_of_the_run(self):
        t = wl.run_temperature(40.77, -111.89, "2026-11-17T07:00:00Z", 3600,
                               today=date(2026, 11, 18), fetch=FakeWeather())
        self.assertEqual(t, 55.0)                   # 7:30

    def test_recent_runs_use_forecast_service_with_past_days(self):
        w = FakeWeather()
        wl.temperature_at(40.7661, -111.8906, datetime(2026, 11, 16, 7, 0),
                          today=date(2026, 11, 18), fetch=w)
        self.assertTrue(w.urls[0].startswith(wl.FORECAST_URL))
        q = w.query()
        self.assertEqual(q["past_days"], ["3"])
        self.assertEqual(q["temperature_unit"], ["fahrenheit"])
        self.assertEqual(q["timezone"], ["auto"])

    def test_older_runs_use_the_archive_for_their_day(self):
        w = FakeWeather()
        wl.temperature_at(40.77, -111.89, datetime(2026, 11, 3, 7, 0),
                          today=date(2026, 11, 18), fetch=w)
        self.assertTrue(w.urls[0].startswith(wl.ARCHIVE_URL))
        q = w.query()
        self.assertEqual((q["start_date"], q["end_date"]),
                         (["2026-11-03"], ["2026-11-03"]))

    def test_location_is_rounded_before_it_is_sent(self):
        w = FakeWeather()
        wl.temperature_at(40.76612, -111.89063, datetime(2026, 11, 17, 7, 0),
                          today=date(2026, 11, 18), fetch=w)
        q = w.query()
        self.assertEqual((q["latitude"], q["longitude"]),
                         (["40.77"], ["-111.89"]))
        self.assertNotIn("40.7661", w.urls[0])

    def test_problems_are_reported_not_guessed(self):
        with self.assertRaises(wl.WeatherProblem) as future:
            wl.temperature_at(40, -111, datetime(2026, 11, 25, 7, 0),
                              today=date(2026, 11, 18), fetch=FakeWeather())
        self.assertTrue(future.exception.quiet)
        with self.assertRaises(wl.WeatherProblem):
            wl.temperature_at(40, -111, datetime(2026, 11, 17, 7, 0),
                              today=date(2026, 11, 18), fetch=lambda url: {})
        # no reading for that hour (service returned another day)
        with self.assertRaises(wl.WeatherProblem):
            wl.temperature_at(40, -111, datetime(2026, 10, 1, 7, 0),
                              today=date(2026, 11, 18), fetch=FakeWeather())
        with self.assertRaises(wl.WeatherProblem):
            wl.temperature_at(40, -111, datetime(2026, 11, 17, 7, 0),
                              today=date(2026, 11, 18),
                              fetch=FakeWeather(fail=wl.WeatherProblem("down")))

    def test_null_readings_are_skipped(self):
        reply = {"hourly": {"time": ["2026-11-17T07:00", "2026-11-17T08:00"],
                            "temperature_2m": [50.0, None]}}
        t = wl.temperature_at(40, -111, datetime(2026, 11, 17, 7, 30),
                              today=date(2026, 11, 18), fetch=lambda u: reply)
        self.assertEqual(t, 50.0)

    def test_no_start_time_means_no_temperature(self):
        with self.assertRaises(wl.WeatherProblem):
            wl.run_temperature(40, -111, None, 1800, today=date(2026, 11, 18),
                               fetch=FakeWeather())


class ConvertPlaceTests(unittest.TestCase):
    def test_place_and_start_time_are_kept(self):
        run, _ = ss.convert(activity(1, start_latlng=SLC), TODAY)
        self.assertEqual(run["latlng"], (40.7661, -111.8906))
        self.assertEqual(run["start_local"], "2026-11-17T07:00:00")

    def test_no_gps_means_no_place(self):
        for value in (None, [], [0, 0], "x", [95, 0]):
            run, _ = ss.convert(activity(1, start_latlng=value), TODAY)
            self.assertIsNone(run["latlng"], value)
        run, _ = ss.convert(activity(1), TODAY)
        self.assertIsNone(run["latlng"])


class SyncWeatherTests(DbCase):
    def setUp(self):
        super().setUp()
        self.connect()
        self.weather = FakeWeather()

    def run_sync(self, strava, weather=None):
        return ss.sync(self.path, today=TODAY, now=NOW, fetch=strava,
                       weather_fetch=weather or self.weather)

    def test_a_new_run_gets_its_temperature_automatically(self):
        result = self.run_sync(FakeStrava([activity(1, start_latlng=SLC)]))
        run = self.logs()[0]
        self.assertEqual(run["temp_f"], 54.8)       # 7:00 start, 50 min: 7:25
        self.assertEqual(run["temp_source"], "weather")
        self.assertEqual(run["weather_status"], "ok")
        self.assertEqual((run["start_lat"], run["start_lng"]), tuple(SLC))
        self.assertEqual(result["temps"], 1)
        self.assertIn("temperature added to 1 run", result["message"])

    def test_a_treadmill_run_is_left_alone_and_nothing_is_sent(self):
        self.run_sync(FakeStrava([activity(1, kind="VirtualRun")]))
        run = self.logs()[0]
        self.assertIsNone(run["temp_f"])
        self.assertEqual(run["weather_status"], "indoor")
        self.assertEqual(self.weather.urls, [])

    def test_a_temperature_you_typed_is_never_replaced(self):
        db.add_run_log("2026-11-17", "easy", 5, 3000, strava_id=7,
                       temp_f=90, weather_status="manual", db_path=self.path)
        db.add_run_log("2026-11-17", "easy", 3, 1800, strava_id=8,
                       temp_f=70, db_path=self.path)        # status never set
        self.run_sync(FakeStrava([activity(7, start_latlng=SLC),
                                  activity(8, start_latlng=SLC)]))
        self.assertEqual(sorted(l["temp_f"] for l in self.logs()), [70, 90])
        self.assertEqual(self.weather.urls, [])

    def test_this_weeks_older_imports_are_filled_from_strava_places(self):
        # Imported before places were kept: no place, no status. (Monday is Nov 16.)
        db.add_run_log("2026-11-16", "easy", 5, 3000, strava_id=7,
                       db_path=self.path)
        strava = FakeStrava([activity(7, day="2026-11-16", start_latlng=SLC)])
        result = self.run_sync(strava)
        run = self.logs()[0]
        self.assertEqual((run["temp_f"], run["weather_status"]), (54.8, "ok"))
        self.assertEqual(result["temps"], 1)

    def test_runs_from_before_this_week_are_not_backfilled(self):
        db.add_run_log("2026-11-13", "easy", 5, 3000, strava_id=7,
                       db_path=self.path)
        self.run_sync(FakeStrava([activity(7, day="2026-11-13",
                                           start_latlng=SLC)]))
        run = self.logs()[0]
        self.assertIsNone(run["temp_f"])
        self.assertIsNone(run["weather_status"])
        self.assertEqual(self.weather.urls, [])

    def test_a_legacy_run_without_gps_becomes_indoor(self):
        db.add_run_log("2026-11-17", "easy", 5, 3000, strava_id=7,
                       db_path=self.path)
        self.run_sync(FakeStrava([activity(7)]))
        self.assertEqual(self.logs()[0]["weather_status"], "indoor")

    def test_manually_logged_runs_are_not_looked_up(self):
        db.add_run_log("2026-11-17", "easy", 5, 3000, db_path=self.path)
        self.run_sync(FakeStrava([]))
        self.assertEqual(self.weather.urls, [])

    def test_a_failed_lookup_is_marked_then_retried_next_sync(self):
        down = FakeWeather(fail=wl.WeatherProblem("down"))
        result = self.run_sync(FakeStrava([activity(1, start_latlng=SLC)]),
                               weather=down)
        run = self.logs()[0]
        self.assertIsNone(run["temp_f"])
        self.assertEqual(run["weather_status"], "failed")
        self.assertEqual(result["no_temp"], 1)
        self.assertIn("couldn't get the temperature", result["message"])
        result = self.run_sync(FakeStrava([activity(1, start_latlng=SLC)]))
        run = self.logs()[0]
        self.assertEqual((run["temp_f"], run["weather_status"]), (54.8, "ok"))

    def test_when_the_service_is_down_it_is_asked_only_once(self):
        down = FakeWeather(fail=wl.WeatherProblem("down"))
        self.run_sync(FakeStrava([activity(1, start_latlng=SLC),
                                  activity(2, day="2026-11-16",
                                           start_latlng=SLC)]), weather=down)
        self.assertEqual(len(down.urls), 1)
        self.assertEqual([l["weather_status"] for l in self.logs()],
                         ["failed", "failed"])

    def test_an_old_failed_run_is_not_retried_forever(self):
        db.add_run_log("2026-11-01", "easy", 5, 3000, strava_id=7,
                       start_lat=40.7, start_lng=-111.8,
                       start_local="2026-11-01T07:00:00",
                       weather_status="failed", db_path=self.path)
        self.run_sync(FakeStrava([]))
        self.assertEqual(self.weather.urls, [])


class WebWeatherTests(WebCase):
    # Borrow the Strava page helpers (not its tests).
    keys = test_strava.StravaPageTests.keys
    use = test_strava.StravaPageTests.use
    connected = test_strava.StravaPageTests.connected

    def test_log_page_asks_only_when_the_lookup_failed(self):
        self.app.config["WEATHER_FETCH"] = FakeWeather(
            fail=wl.WeatherProblem("down"))
        self.connected([activity(1, start_latlng=SLC)])
        page = self.text(self.client.get("/log"))
        self.assertIn("Add temp", page)
        self.assertIn("lookup didn't work", page)

    def test_no_question_when_the_temperature_was_found(self):
        self.app.config["WEATHER_FETCH"] = FakeWeather()
        _, flashed = self.connected([activity(1, start_latlng=SLC)])
        self.assertIn("temperature added to 1 run", flashed)
        page = self.text(self.client.get("/log"))
        self.assertNotIn("Add temp", page)
        self.assertIn("(from weather data)", page)

    def test_no_question_for_a_treadmill_run(self):
        self.app.config["WEATHER_FETCH"] = FakeWeather()
        self.connected([activity(1)])
        self.assertNotIn("Add temp", self.text(self.client.get("/log")))

    def test_older_imports_not_yet_looked_at_still_ask(self):
        db.add_run_log("2026-11-01", "easy", 5, 3000, strava_id=9,
                       db_path=self.path)
        self.assertIn("Add temp", self.text(self.client.get("/log")))

    def test_editing_the_temperature_makes_it_yours(self):
        self.app.config["WEATHER_FETCH"] = FakeWeather()
        self.connected([activity(1, start_latlng=SLC)])
        run = self.logs()[0]
        self.post(f"/log/edit/{run['id']}", {
            "date": run["date"], "type": "easy", "distance": "5",
            "time": "50:00", "hr": "150", "temp": "80", "notes": ""})
        run = self.logs()[0]
        self.assertEqual((run["temp_f"], run["temp_source"],
                          run["weather_status"]), (80, None, "manual"))
        self.post("/strava/sync")
        self.assertEqual(self.logs()[0]["temp_f"], 80)
        # clearing it is also respected: no refill, no question
        self.post(f"/log/edit/{run['id']}", {
            "date": run["date"], "type": "easy", "distance": "5",
            "time": "50:00", "hr": "150", "temp": "", "notes": ""})
        self.post("/strava/sync")
        self.assertIsNone(self.logs()[0]["temp_f"])
        self.assertNotIn("Add temp", self.text(self.client.get("/log")))

    def test_a_weather_temperature_changes_the_fitness_pace(self):
        self.app.config["WEATHER_FETCH"] = lambda url: {"hourly": {
            "time": [f"2026-11-17T{h:02d}:00" for h in range(24)],
            "temperature_2m": [90.0] * 24}}
        self.connected([activity(1, start_latlng=SLC)])
        page = self.text(self.client.get("/log"))
        self.assertIn("90 F (from weather data): counts as", page)
