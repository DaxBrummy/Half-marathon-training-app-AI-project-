"""Calendar files, the Monday reminder, and suggestions on the dashboard."""

import unittest
from datetime import date, datetime

import db
import fitness
import ics
import plan_store
from tests.test_web_log import WebCase, TODAY            # TODAY = Wed 2026-11-18
from tests.test_web_plan_changes import ChangeCase

NOW = datetime(2026, 11, 14, 12, 0, 0)
RUN = {"date": "2026-11-18", "workout_type": "easy", "distance_miles": 2.5,
       "target_pace_secs": 764,
       "description": "Easy run, conversational pace (12:12-13:19/mi)."}


class FormatTests(unittest.TestCase):
    def test_event_fields(self):
        text = ics.calendar_text([RUN], "06:30", NOW)
        self.assertTrue(text.startswith("BEGIN:VCALENDAR\r\n"))
        self.assertTrue(text.endswith("END:VCALENDAR\r\n"))
        self.assertIn("UID:runplanner-2026-11-18@run-planner.local", text)
        self.assertIn("DTSTART:20261118T063000", text)
        self.assertIn("SUMMARY:Easy run: 2.5 mi", text)
        self.assertIn("TRIGGER:-PT30M", text)
        self.assertNotIn("\n\n", text.replace("\r\n", "\n").replace("\n", "\n"))

    def test_rest_days_are_left_out_and_races_stand_out(self):
        rest = dict(RUN, workout_type="rest", distance_miles=None,
                    date="2026-11-19")
        race = dict(RUN, workout_type="race", distance_miles=13.1,
                    target_pace_secs=550, date="2026-11-20")
        text = ics.calendar_text([RUN, rest, race], "07:00", NOW)
        self.assertEqual(text.count("BEGIN:VEVENT"), 2)
        self.assertIn("SUMMARY:RACE: 13.1 mi", text)

    def test_duration_from_distance_and_pace(self):
        self.assertEqual(ics.duration_minutes(RUN), 30)            # 31.8 -> 30
        long_run = dict(RUN, distance_miles=10.0, target_pace_secs=780)
        self.assertEqual(ics.duration_minutes(long_run), 130)
        cross = dict(RUN, workout_type="cross", distance_miles=None,
                     target_pace_secs=None)
        self.assertEqual(ics.duration_minutes(cross), 45)

    def test_escaping_and_folding(self):
        self.assertEqual(ics.escape("a,b;c\nd"), "a\\,b\;c\\nd")
        long_text = ics.fold("DESCRIPTION:" + "x" * 200)
        for piece in long_text.split("\r\n"):
            self.assertLessEqual(len(piece.encode()), 75)
        self.assertEqual(long_text.replace("\r\n ", ""),
                         "DESCRIPTION:" + "x" * 200)
        accented = ics.fold("SUMMARY:" + "é" * 80)
        for piece in accented.split("\r\n"):
            self.assertLessEqual(len(piece.encode()), 75)
        self.assertEqual(accented.replace("\r\n ", ""), "SUMMARY:" + "é" * 80)

    def test_same_uid_when_regenerated_and_sequence_grows(self):
        later = datetime(2026, 11, 15, 12, 0, 0)
        a = ics.calendar_text([RUN], "07:00", NOW)
        b = ics.calendar_text([dict(RUN, distance_miles=3.0)], "07:00", later)
        uid = lambda t: [l for l in t.split("\r\n") if l.startswith("UID:")]
        seq = lambda t: int([l for l in t.split("\r\n")
                             if l.startswith("SEQUENCE:")][0][9:])
        self.assertEqual(uid(a), uid(b))
        self.assertGreater(seq(b), seq(a))

    def test_start_time_parsing(self):
        self.assertEqual(ics.parse_start_time("6:05"), (6, 5))
        for bad in ("", "25:00", "7", "ab:cd", "07:61"):
            with self.assertRaises(ValueError, msg=bad):
                ics.parse_start_time(bad)


class CalendarPageTests(WebCase):
    def setUp(self):
        super().setUp()
        db.add_best_time("Marathon", fitness.DISTANCES["Marathon"], 5 * 3600,
                         "2026-10-01", db_path=self.path)
        self.post("/plan/generate")

    def test_page_lists_this_and_later_weeks(self):
        page = self.text(self.client.get("/calendar"))
        self.assertIn("Nov 16 – 22", page)
        self.assertIn("this week", page)
        self.assertIn("Nov 23 – 29", page)
        self.assertIn("webcal://", page)

    def test_week_download_is_a_calendar_file_from_today_on(self):
        response = self.client.get("/calendar/week.ics?start=2026-11-16")
        self.assertEqual(response.mimetype, "text/calendar")
        self.assertIn("attachment", response.headers["Content-Disposition"])
        text = response.get_data(as_text=True)
        self.assertIn("runplanner-2026-11-18@", text)       # Wed (today)
        self.assertNotIn("runplanner-2026-11-16@", text)    # Mon is past
        self.assertIn("runplanner-2026-11-19@", text)       # Thu strength
        self.assertNotIn("runplanner-2026-11-22@", text)    # Sun rest day
        self.assertIn("runplanner-2026-11-21@", text)       # Sat long run

    def test_any_day_in_a_week_picks_that_week(self):
        a = self.client.get("/calendar/week.ics?start=2026-11-24")
        self.assertEqual(a.status_code, 200)
        self.assertIn("runplanner-2026-11-28@", a.get_data(as_text=True))

    def test_bad_or_empty_weeks_go_back_to_the_page(self):
        for url in ("/calendar/week.ics", "/calendar/week.ics?start=nope",
                    "/calendar/week.ics?start=2031-01-05"):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 302, url)

    def test_feed_has_all_future_runs_inline(self):
        response = self.client.get("/calendar/feed.ics")
        self.assertEqual(response.mimetype, "text/calendar")
        self.assertNotIn("Content-Disposition", response.headers)
        text = response.get_data(as_text=True)
        self.assertGreater(text.count("BEGIN:VEVENT"), 30)
        self.assertNotIn("runplanner-2026-11-17@", text)

    def test_start_time_setting_is_used(self):
        self.post("/calendar/settings", {"time": "18:15", "reminder": "1"})
        text = self.client.get("/calendar/week.ics?start=2026-11-16"
                               ).get_data(as_text=True)
        self.assertIn("DTSTART:20261118T181500", text)

    def test_bad_start_time_is_refused(self):
        page = self.text(self.post("/calendar/settings", {"time": "7pm"}))
        self.assertIn("Enter the start time", page)
        self.assertEqual(db.get_calendar_settings(self.path)["time"], "07:00")


class ReminderTests(WebCase):
    def setUp(self):
        super().setUp()
        db.add_best_time("Marathon", fitness.DISTANCES["Marathon"], 5 * 3600,
                         "2026-10-01", db_path=self.path)
        self.post("/plan/generate")

    def test_reminder_shows_then_clears_after_download(self):
        page = self.text(self.client.get("/"))
        self.assertIn("New week</strong> (Nov 16 – 22)", page)
        self.client.get("/calendar/week.ics?start=2026-11-16")
        self.assertNotIn("New week:", self.text(self.client.get("/")))

    def test_skip_clears_it_until_next_week(self):
        self.post("/calendar/skip")
        self.assertNotIn("New week:", self.text(self.client.get("/")))
        self.app.config["TODAY"] = date(2026, 11, 23)
        self.assertIn("(Nov 23 – 29)", self.text(self.client.get("/")))

    def test_adding_next_week_early_covers_monday(self):
        self.client.get("/calendar/week.ics?start=2026-11-23")
        self.app.config["TODAY"] = date(2026, 11, 23)
        self.assertNotIn("New week:", self.text(self.client.get("/")))

    def test_can_be_turned_off(self):
        self.post("/calendar/settings", {"time": "07:00"})   # box unticked
        self.assertNotIn("New week:", self.text(self.client.get("/")))
        self.assertFalse(db.get_calendar_settings(self.path)["reminder"])

    def test_no_plan_no_reminder_and_fresh_install_defaults(self):
        for w in db.get_plan_weeks(self.path):
            db.delete_plan_week(w["id"], self.path)
        self.assertNotIn("New week:", self.text(self.client.get("/")))

    def test_post_routes_need_csrf(self):
        for url in ("/calendar/skip", "/calendar/settings"):
            self.assertEqual(self.client.post(url, data={}).status_code, 400)


class ChangesOnDashboardTests(ChangeCase):
    def test_nothing_shown_when_nothing_changed(self):
        page = self.text(self.client.get("/"))
        self.assertNotIn("Your plan has changed", page)

    def test_change_notice_links_to_the_plan_changes_page(self):
        self.faster_10k()
        page = self.text(self.client.get("/"))
        self.assertIn("Your plan has changed", page)
        self.assertIn("See what changed", page)
        self.assertIn('href="/plan-changes"', page)


if __name__ == "__main__":
    unittest.main()
