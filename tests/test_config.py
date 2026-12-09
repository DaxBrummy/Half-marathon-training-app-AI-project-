"""
Tests for config.py (race countdown, time formatting, first-launch profile).

Run from the project folder with:   python -m unittest tests.test_config -v
"""

import os
import tempfile
import unittest
from datetime import date

import config
import db


class ConfigTests(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        db.init_db(self.path)

    def tearDown(self):
        os.remove(self.path)

    def test_days_until_future_today_and_past(self):
        today = date(2026, 11, 13)
        self.assertEqual(config.days_until("2027-04-24", today), 162)
        self.assertEqual(config.days_until("2026-11-13", today), 0)
        self.assertEqual(config.days_until("2026-11-10", today), -3)

    def test_format_hms(self):
        self.assertEqual(config.format_hms(7200), "2:00:00")
        self.assertEqual(config.format_hms(8640), "2:24:00")
        self.assertEqual(config.format_hms(1500), "0:25:00")

    def test_default_profile_created_on_first_launch(self):
        profile = config.ensure_default_profile(self.path)
        self.assertEqual(profile["race_date"], "2027-04-24")
        self.assertEqual(profile["goal_time_seconds"], 7200)
        self.assertEqual(profile["plan_start_date"], "2026-11-16")

    def test_existing_profile_is_not_overwritten(self):
        db.save_profile("My Race", "2027-05-01", 7500, "2026-11-23",
                        db_path=self.path)
        profile = config.ensure_default_profile(self.path)
        self.assertEqual(profile["race_name"], "My Race")
        self.assertEqual(profile["goal_time_seconds"], 7500)

    def test_plan_start_is_a_monday_and_23_weeks_before_race_week(self):
        start = date.fromisoformat(config.PLAN_START_DATE)
        race = date.fromisoformat(config.RACE_DATE)
        self.assertEqual(start.weekday(), 0)   # 0 = Monday
        self.assertEqual(race.weekday(), 5)    # 5 = Saturday
        # Race falls in week 23 (days 154-160 counted from the start).
        self.assertEqual((race - start).days // 7 + 1, 23)


if __name__ == "__main__":
    unittest.main()
