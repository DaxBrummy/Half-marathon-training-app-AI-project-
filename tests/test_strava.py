"""Tests for the Strava sync (strava_sync.py) and its page. A pretend Strava
(a function) replaces the internet, so nothing here goes online."""

import time
import unittest
import urllib.parse
from datetime import date

import db
import strava_sync as ss
from tests.test_web_log import TODAY, WebCase

NOW = 1795000000          # any fixed "current time" in seconds
M = 1609.344              # meters in a mile


def activity(id, kind="Run", miles=5.0, minutes=50, name="Morning Run",
             day="2026-11-17", workout_type=None, hr=150.0, **extra):
    a = {"id": id, "name": name, "sport_type": kind, "type": kind,
         "distance": miles * M, "moving_time": minutes * 60,
         "elapsed_time": minutes * 60 + 30,
         "start_date": f"{day}T14:00:00Z",
         "start_date_local": f"{day}T07:00:00Z", "average_heartrate": hr}
    if workout_type is not None:
        a["workout_type"] = workout_type
    a.update(extra)
    return a


class FakeStrava:
    """Stands in for strava_sync.fetch. Records every call."""

    def __init__(self, activities=(), fail=None):
        self.activities = list(activities)
        self.fail = fail
        self.calls = []

    def __call__(self, url, data=None, token=None):
        self.calls.append((url, data, token))
        if self.fail:
            raise self.fail
        if url == ss.TOKEN_URL:
            return {"access_token": "new-access", "refresh_token": "new-refresh",
                    "expires_at": NOW + 21600,
                    "athlete": {"firstname": "Dax", "lastname": "B"}}
        if url == ss.DEAUTH_URL:
            return {}
        if url.startswith(ss.ACTIVITIES_URL):
            query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            page, size = int(query["page"][0]), int(query["per_page"][0])
            return self.activities[(page - 1) * size:page * size]
        raise AssertionError(f"unexpected call {url}")


class DbCase(unittest.TestCase):
    def setUp(self):
        import os
        import tempfile
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        db.init_db(self.path)
        self.addCleanup(os.remove, self.path)

    def connect(self, **extra):
        fields = dict(client_id="123", client_secret="s" * 20,
                      access_token="tok", refresh_token="ref",
                      expires_at=NOW + 3600, athlete_name="Dax B")
        fields.update(extra)
        db.save_strava(self.path, **fields)

    def sync(self, strava, **kw):
        return ss.sync(self.path, today=TODAY, now=NOW, fetch=strava, **kw)

    def logs(self):
        return db.get_run_logs(db_path=self.path)


class ConvertTests(unittest.TestCase):
    def test_a_run_becomes_a_log_entry(self):
        run, why = ss.convert(activity(1, miles=5, minutes=50), TODAY)
        self.assertEqual(why, "")
        self.assertEqual((run["date"], run["miles"], run["seconds"], run["hr"]),
                         ("2026-11-17", 5.0, 3000, 150))
        self.assertEqual(run["type"], "easy")

    def test_only_runs_are_kept(self):
        for kind in ("Ride", "Walk", "Hike", "WeightTraining", "Swim",
                     "Yoga", "Workout", "EBikeRide"):
            run, why = ss.convert(activity(1, kind=kind), TODAY)
            self.assertIsNone(run, kind)
            self.assertEqual(why, "not_run")

    def test_trail_and_virtual_runs_count(self):
        for kind in ("TrailRun", "VirtualRun"):
            self.assertIsNotNone(ss.convert(activity(1, kind=kind), TODAY)[0])

    def test_old_style_type_field_is_used_when_sport_type_is_missing(self):
        a = activity(1)
        del a["sport_type"]
        self.assertIsNotNone(ss.convert(a, TODAY)[0])
        a["type"] = "Ride"
        self.assertEqual(ss.convert(a, TODAY)[1], "not_run")

    def test_strava_race_and_long_run_markers_set_the_type(self):
        self.assertEqual(ss.convert(activity(1, workout_type=1), TODAY)[0]["type"], "race")
        self.assertEqual(ss.convert(activity(1, workout_type=2), TODAY)[0]["type"], "long")

    def test_title_can_make_it_a_tempo_or_race(self):
        self.assertEqual(ss.convert(activity(1, name="Tempo 5K"), TODAY)[0]["type"], "tempo")
        self.assertEqual(ss.convert(activity(1, name="Turkey Trot race"), TODAY)[0]["type"], "race")

    def test_the_local_start_day_is_used(self):
        a = activity(1, day="2026-11-17")
        a["start_date"] = "2026-11-18T03:00:00Z"        # already the 18th in UTC
        self.assertEqual(ss.convert(a, TODAY)[0]["date"], "2026-11-17")

    def test_odd_numbers_are_skipped(self):
        self.assertEqual(ss.convert(activity(1, miles=0.02), TODAY)[1], "unusable")
        self.assertEqual(ss.convert(activity(1, minutes=1, miles=5), TODAY)[1], "unusable")
        broken = activity(1)
        del broken["distance"]
        self.assertEqual(ss.convert(broken, TODAY)[1], "unusable")

    def test_no_heart_rate_is_fine(self):
        a = activity(1)
        del a["average_heartrate"]
        self.assertIsNone(ss.convert(a, TODAY)[0]["hr"])

    def test_no_temperature_is_set(self):
        self.assertIsNone(ss.convert(activity(1, average_temp=30), TODAY)[0]["temp"])


class SyncTests(DbCase):
    def test_runs_and_other_activities_are_all_added(self):
        self.connect()
        strava = FakeStrava([
            activity(1, name="Easy", day="2026-11-16"),
            activity(2, kind="Ride", day="2026-11-16"),
            activity(3, kind="WeightTraining", day="2026-11-17"),
            activity(4, miles=7, minutes=70, day="2026-11-17")])
        result = self.sync(strava)
        self.assertEqual(len(result["added"]), 2)
        self.assertEqual(len(result["others"]), 2)
        rows = self.logs()
        self.assertEqual(len(rows), 4)
        self.assertEqual({r["strava_id"] for r in rows}, {1, 2, 3, 4})
        self.assertIn("Added 2 runs", result["message"])
        self.assertIn("and 2 cross-training or strength workouts",
                      result["message"])
        by_id = {r["strava_id"]: r for r in rows}
        self.assertEqual(by_id[2]["workout_type"], "cross")
        self.assertEqual(by_id[3]["workout_type"], "strength")
        self.assertEqual(by_id[1]["notes"], "Easy")

    def test_running_again_adds_nothing_twice(self):
        self.connect()
        strava = FakeStrava([activity(1), activity(2, kind="Ride")])
        self.sync(strava)
        again = self.sync(strava)
        self.assertEqual(again["added"], [])
        self.assertEqual(again["others"], [])
        self.assertEqual(len(self.logs()), 2)
        self.assertIn("No new workouts", again["message"])

    def test_a_deleted_run_does_not_come_back(self):
        self.connect()
        strava = FakeStrava([activity(1)])
        self.sync(strava)
        db.delete_run_log(self.logs()[0]["id"], db_path=self.path)
        self.sync(strava)
        self.assertEqual(self.logs(), [])

    def test_a_run_you_already_logged_is_not_doubled(self):
        self.connect()
        db.add_run_log("2026-11-17", "easy", 5.0, 3000, db_path=self.path)
        result = self.sync(FakeStrava([activity(1, miles=5.02)]))
        self.assertEqual(result["added"], [])
        self.assertEqual(len(self.logs()), 1)
        self.assertIn("1 already in your log", result["message"])

    def test_first_sync_looks_back_the_chosen_number_of_days(self):
        self.connect(start_days=90)
        strava = FakeStrava([])
        self.sync(strava)
        url = [c[0] for c in strava.calls if c[0].startswith(ss.ACTIVITIES_URL)][0]
        after = int(urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["after"][0])
        self.assertEqual(after, NOW - 90 * 86400)

    def test_later_syncs_start_a_little_before_the_last_one(self):
        self.connect(last_sync_epoch=NOW - 7200, other_backfill_done=1)
        strava = FakeStrava([])
        self.sync(strava)
        url = strava.calls[-1][0]
        after = int(urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["after"][0])
        self.assertEqual(after, NOW - 7200 - 3 * 86400)

    def test_many_activities_are_read_page_by_page(self):
        self.connect()
        many = [activity(i, kind="Ride") for i in range(1, 251)]
        strava = FakeStrava(many)
        self.sync(strava)
        pages = [c for c in strava.calls if c[0].startswith(ss.ACTIVITIES_URL)]
        self.assertEqual(len(pages), 3)             # 100 + 100 + 50
        self.assertEqual(len(db.strava_seen(range(1, 251), self.path)), 250)

    def test_expired_token_is_refreshed_and_saved(self):
        self.connect(expires_at=NOW - 10)
        strava = FakeStrava([])
        self.sync(strava)
        self.assertEqual(strava.calls[0][0], ss.TOKEN_URL)
        self.assertEqual(strava.calls[0][1]["grant_type"], "refresh_token")
        self.assertEqual(strava.calls[-1][2], "new-access")
        link = db.get_strava(self.path)
        self.assertEqual((link["access_token"], link["refresh_token"]),
                         ("new-access", "new-refresh"))

    def test_valid_token_is_not_refreshed(self):
        self.connect()
        strava = FakeStrava([])
        self.sync(strava)
        self.assertTrue(all(c[0] != ss.TOKEN_URL for c in strava.calls))

    def test_a_failure_is_saved_and_the_time_not_advanced(self):
        self.connect()
        with self.assertRaises(ss.StravaProblem):
            self.sync(FakeStrava(fail=ss.StravaProblem("Couldn't reach Strava.")))
        link = db.get_strava(self.path)
        self.assertEqual(link["last_message"], "Couldn't reach Strava.")
        self.assertIsNone(link["last_sync_epoch"])
        self.assertEqual(link["needs_reconnect"], 0)

    def test_a_rejected_login_asks_to_reconnect(self):
        self.connect()
        with self.assertRaises(ss.StravaProblem):
            self.sync(FakeStrava(fail=ss.StravaProblem("no", reconnect=True)))
        self.assertEqual(db.get_strava(self.path)["needs_reconnect"], 1)

    def test_not_connected(self):
        with self.assertRaises(ss.StravaProblem):
            self.sync(FakeStrava())

    def test_synced_runs_link_to_the_plan_and_count_as_logs(self):
        self.connect()
        db.save_profile("SLC Half", "2027-04-24", 7200, "2026-11-16",
                        db_path=self.path)
        self.sync(FakeStrava([activity(1)]))
        self.assertEqual(self.logs()[0]["workout_type"], "easy")

    def test_a_race_marked_on_strava_is_a_race(self):
        self.connect()
        self.sync(FakeStrava([activity(1, miles=3.1, minutes=24, workout_type=1,
                                       name="Turkey Trot")]))
        self.assertEqual(self.logs()[0]["workout_type"], "race")


class AutomaticCheckTests(DbCase):
    def test_not_connected_or_paused_is_never_due(self):
        self.assertFalse(ss.is_due(db.get_strava(self.path), NOW))
        self.connect(auto_sync=0)
        self.assertFalse(ss.is_due(db.get_strava(self.path), NOW))

    def test_due_only_after_fifteen_minutes(self):
        self.connect(last_attempt_epoch=NOW - 600)
        self.assertFalse(ss.is_due(db.get_strava(self.path), NOW))
        db.save_strava(self.path, last_attempt_epoch=NOW - 901)
        self.assertTrue(ss.is_due(db.get_strava(self.path), NOW))

    def test_needs_reconnect_stops_the_checks(self):
        self.connect(needs_reconnect=1)
        self.assertFalse(ss.is_due(db.get_strava(self.path), NOW))

    def test_sync_if_due_adds_runs_then_waits(self):
        self.connect()
        strava = FakeStrava([activity(1, day="2026-11-10")])
        first = ss.sync_if_due(self.path, now=NOW, fetch=strava)
        self.assertEqual(len(first["added"]), 1)
        self.assertIsNone(ss.sync_if_due(self.path, now=NOW + 60, fetch=strava))

    def test_sync_if_due_never_raises(self):
        self.connect()
        bad = FakeStrava(fail=ss.StravaProblem("down"))
        self.assertIsNone(ss.sync_if_due(self.path, now=NOW, fetch=bad))
        # and a failed try is not repeated for 15 minutes
        self.assertIsNone(ss.sync_if_due(self.path, now=NOW + 60, fetch=bad))


class FetchTests(unittest.TestCase):
    def test_authorize_url(self):
        url = ss.authorize_url("123", "http://127.0.0.1:8765/strava/callback", "st")
        query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        self.assertEqual(query["client_id"], ["123"])
        self.assertEqual(query["state"], ["st"])
        self.assertIn("activity:read_all", query["scope"][0])
        self.assertTrue(url.startswith("https://www.strava.com/oauth/authorize?"))

    def test_http_errors_become_friendly_problems(self):
        import io
        import urllib.error
        from unittest import mock

        def raises(code):
            error = urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(b""))
            with mock.patch("urllib.request.urlopen", side_effect=error):
                with self.assertRaises(ss.StravaProblem) as caught:
                    ss.fetch("https://example.invalid")
            return caught.exception

        self.assertTrue(raises(401).reconnect)
        self.assertIn("too many", str(raises(429)))
        self.assertFalse(raises(500).reconnect)
        with mock.patch("urllib.request.urlopen",
                        side_effect=urllib.error.URLError("offline")):
            with self.assertRaises(ss.StravaProblem) as caught:
                ss.fetch("https://example.invalid")
        self.assertIn("Couldn't reach Strava", str(caught.exception))


class DbTests(DbCase):
    def test_defaults_and_unknown_fields(self):
        link = db.get_strava(self.path)
        self.assertEqual((link["start_days"], link["auto_sync"]), (30, 1))
        with self.assertRaises(ValueError):
            db.save_strava(self.path, nonsense=1)

    def test_old_database_gets_the_new_pieces(self):
        import sqlite3
        conn = sqlite3.connect(self.path)
        conn.execute("DROP TABLE strava_connection")
        conn.execute("DROP TABLE strava_seen")
        conn.execute("ALTER TABLE run_logs DROP COLUMN strava_id")
        conn.commit()
        conn.close()
        db.init_db(self.path)
        db.save_strava(self.path, client_id="1")
        db.mark_strava_seen([5], self.path)
        db.add_run_log("2026-11-17", "easy", 3, 1800, strava_id=5, db_path=self.path)
        self.assertEqual(self.logs()[0]["strava_id"], 5)


class StravaPageTests(WebCase):
    def keys(self, **over):
        data = {"client_id": "12345", "client_secret": "abcdef0123456789abcd",
                "start_days": "30"}
        data.update(over)
        return self.post("/strava/keys", data)

    def use(self, strava):
        self.app.config["STRAVA_FETCH"] = strava
        return strava

    def test_page_starts_in_setup(self):
        page = self.text(self.client.get("/strava"))
        self.assertIn("Not set up yet", page)
        self.assertIn("127.0.0.1", page)

    def test_save_keys_then_connect_link(self):
        page = self.text(self.keys())
        self.assertIn("Saved. Now press Connect", page)
        self.assertIn("Connect to Strava", page)
        self.assertNotIn("abcdef0123456789abcd", page)     # secret never shown
        response = self.client.get("/strava/connect")
        self.assertEqual(response.status_code, 302)
        url = response.headers["Location"]
        self.assertTrue(url.startswith("https://www.strava.com/oauth/authorize"))
        query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        self.assertEqual(query["client_id"], ["12345"])
        self.assertEqual(query["state"], [db.get_strava(self.path)["oauth_state"]])
        self.assertTrue(query["redirect_uri"][0].startswith("http://127.0.0.1"))

    def test_bad_keys_are_refused(self):
        self.assertIn("is a number", self.text(self.keys(client_id="abc")))
        self.assertIn("exactly as Strava shows", self.text(self.keys(client_secret="short")))
        self.assertIsNone(db.get_strava(self.path)["client_id"])

    def test_blank_secret_keeps_the_saved_one(self):
        self.keys()
        self.keys(client_secret="", client_id="12345", start_days="90")
        link = db.get_strava(self.path)
        self.assertEqual(link["client_secret"], "abcdef0123456789abcd")
        self.assertEqual(link["start_days"], 90)

    def test_connect_without_keys_goes_back(self):
        page = self.text(self.client.get("/strava/connect", follow_redirects=True))
        self.assertIn("Enter your Client ID", page)

    def test_callback_with_wrong_state_is_refused(self):
        self.keys()
        self.client.get("/strava/connect")
        strava = self.use(FakeStrava())
        page = self.text(self.client.get(
            "/strava/callback?state=wrong&code=c&scope=read,activity:read_all",
            follow_redirects=True))
        self.assertIn("match. Press Connect", page)
        self.assertEqual(strava.calls, [])
        self.assertIsNone(db.get_strava(self.path)["refresh_token"])

    def connected(self, activities=()):
        self.keys()
        self.client.get("/strava/connect")
        state = db.get_strava(self.path)["oauth_state"]
        strava = self.use(FakeStrava(activities))
        page = self.text(self.client.get(
            f"/strava/callback?state={state}&code=thecode"
            "&scope=read,activity:read_all", follow_redirects=True))
        return strava, page

    def test_full_connect_runs_a_first_sync(self):
        strava, page = self.connected([activity(1, day="2026-11-17"),
                                       activity(2, kind="Ride", day="2026-11-17")])
        self.assertIn("Connected to Strava as Dax B", page)
        self.assertIn("Added 1 run", page)
        self.assertIn("1 cross-training or strength workout", page)
        self.assertIn("Connected", page)
        link = db.get_strava(self.path)
        self.assertEqual(link["refresh_token"], "new-refresh")
        self.assertIsNone(link["oauth_state"])
        self.assertEqual(len(self.logs()), 2)
        exchange = strava.calls[0]
        self.assertEqual(exchange[1]["grant_type"], "authorization_code")
        self.assertEqual(exchange[1]["code"], "thecode")

    def test_state_works_only_once(self):
        self.connected()
        state = "x"
        page = self.text(self.client.get(
            f"/strava/callback?state={state}&code=again", follow_redirects=True))
        self.assertIn("match. Press Connect", page)

    def test_declining_on_strava(self):
        self.keys()
        self.client.get("/strava/connect")
        state = db.get_strava(self.path)["oauth_state"]
        page = self.text(self.client.get(
            f"/strava/callback?state={state}&error=access_denied",
            follow_redirects=True))
        self.assertIn("not connected", page)

    def test_missing_permission_is_explained(self):
        self.keys()
        self.client.get("/strava/connect")
        state = db.get_strava(self.path)["oauth_state"]
        self.use(FakeStrava())
        page = self.text(self.client.get(
            f"/strava/callback?state={state}&code=c&scope=read", follow_redirects=True))
        self.assertIn("permission to read your activities", page)
        self.assertIsNone(db.get_strava(self.path)["refresh_token"])

    def test_sync_now_button(self):
        strava, _ = self.connected()
        strava.activities = [activity(9, day="2026-11-17")]
        page = self.text(self.post("/strava/sync"))
        self.assertIn("Added 1 run", page)

    def test_sync_error_is_shown(self):
        strava, _ = self.connected()
        strava.fail = ss.StravaProblem("Couldn't reach Strava (is the internet connected?).")
        page = self.text(self.post("/strava/sync"))
        self.assertIn("reach Strava (is the internet", page)

    def test_pause_and_resume(self):
        self.connected()
        self.assertIn("paused", self.text(self.post("/strava/auto", {"auto": "0"})))
        self.assertEqual(db.get_strava(self.path)["auto_sync"], 0)
        self.assertIn("is on", self.text(self.post("/strava/auto", {"auto": "1"})))

    def test_disconnect_keeps_runs_and_keys(self):
        strava, _ = self.connected([activity(1, day="2026-11-17")])
        page = self.text(self.post("/strava/disconnect"))
        self.assertIn("Disconnected", page)
        link = db.get_strava(self.path)
        self.assertIsNone(link["refresh_token"])
        self.assertEqual(link["client_id"], "12345")
        self.assertEqual(len(self.logs()), 1)
        self.assertTrue(any(c[0] == ss.DEAUTH_URL for c in strava.calls))

    def test_posts_need_the_csrf_token(self):
        response = self.client.post("/strava/sync", data={})
        self.assertEqual(response.status_code, 400)

    def test_log_page_shows_strava_state_and_add_temp_link(self):
        self.assertIn("Connect Strava", self.text(self.client.get("/log")))
        self.connected([activity(1, day="2026-11-17")])
        page = self.text(self.client.get("/log"))
        self.assertIn("Strava is connected", page)
        # A run with no GPS (treadmill) has nothing to look up: no question.
        self.assertNotIn("Add temp", page)
        # An older import that was never looked at still asks, until it has one.
        run = self.logs()[0]
        db.update_run_log(run["id"], db_path=self.path, weather_status=None)
        self.assertIn("Add temp", self.text(self.client.get("/log")))
        db.update_run_log(run["id"], db_path=self.path, temp_f=88)
        self.assertNotIn("Add temp", self.text(self.client.get("/log")))

    def test_log_page_asks_to_reconnect(self):
        self.keys()
        db.save_strava(self.path, refresh_token="r", needs_reconnect=1)
        self.assertIn("needs to be connected again", self.text(self.client.get("/log")))


if __name__ == "__main__":
    unittest.main()
