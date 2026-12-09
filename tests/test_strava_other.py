"""Tests for importing every Strava activity (not only runs), counting a
workout for a planned cross-training/strength day, and keeping the home page
to the workout closest to the plan."""

import unittest
from datetime import date

import dashboard
import db
import plan_store
import proposals
import strava_sync as ss
from tests.test_strava import DbCase, FakeStrava, NOW, activity
from tests.test_web_log import TODAY
from tests import test_linking


class ConvertOtherTests(unittest.TestCase):
    def test_kinds_map_to_strength_or_cross(self):
        for kind, expected in [("WeightTraining", "strength"),
                               ("Crossfit", "strength"), ("Pilates", "strength"),
                               ("HighIntensityIntervalTraining", "strength"),
                               ("Workout", "cross"),
                               ("Ride", "cross"), ("Swim", "cross"),
                               ("Walk", "cross"), ("Yoga", "cross"),
                               ("EBikeRide", "cross"), ("Kayaking", "cross")]:
            other = ss.convert_other(activity(1, kind=kind), TODAY)
            self.assertEqual(other["type"], expected, kind)

    def test_runs_are_not_converted_here(self):
        for kind in ("Run", "TrailRun", "VirtualRun"):
            self.assertIsNone(ss.convert_other(activity(1, kind=kind), TODAY))

    def test_no_distance_but_time_heart_rate_and_notes_are_kept(self):
        other = ss.convert_other(
            activity(1, kind="Ride", miles=14.2, minutes=60, name="Lunch Ride",
                     hr=128.4), TODAY)
        self.assertEqual(other["miles"], 0.0)
        self.assertEqual(other["seconds"], 3600)
        self.assertEqual(other["hr"], 128)
        self.assertEqual(other["title"], "Lunch Ride (Ride, 14.2 mi)")

    def test_weights_have_no_distance_in_the_notes(self):
        other = ss.convert_other(
            activity(1, kind="WeightTraining", miles=0, minutes=40,
                     name="Legs"), TODAY)
        self.assertEqual(other["title"], "Legs (Weight training)")

    def test_unusable_activities_are_dropped(self):
        self.assertIsNone(ss.convert_other(
            activity(1, kind="Ride", minutes=1), TODAY))          # too short
        self.assertIsNone(ss.convert_other(
            activity(1, kind="Ride", day="2026-12-30"), TODAY))   # future
        self.assertIsNone(ss.convert_other(
            activity(1, kind="Ride", moving_time=None, elapsed_time=None), TODAY))


class SyncOtherTests(DbCase):
    def setUp(self):
        super().setUp()
        self.connect(other_backfill_done=1)

    def run_sync(self, strava):
        return ss.sync(self.path, today=TODAY, now=NOW, fetch=strava)

    def test_a_ride_is_logged_as_cross_training_with_no_distance(self):
        self.run_sync(FakeStrava([activity(2, kind="Ride", miles=12,
                                           minutes=55, name="Spin")]))
        log = self.logs()[0]
        self.assertEqual((log["workout_type"], log["distance_miles"],
                          log["duration_seconds"]), ("cross", 0, 3300))
        self.assertEqual(log["strava_id"], 2)
        self.assertEqual(log["weather_status"], "indoor")   # nothing to look up
        self.assertIsNone(log["temp_f"])

    def test_a_deleted_workout_does_not_come_back(self):
        strava = FakeStrava([activity(2, kind="Swim")])
        self.run_sync(strava)
        db.delete_run_log(self.logs()[0]["id"], db_path=self.path)
        self.run_sync(strava)
        self.assertEqual(self.logs(), [])

    def test_two_workouts_the_same_day_are_both_kept(self):
        self.run_sync(FakeStrava([
            activity(2, kind="WeightTraining", minutes=40),
            activity(3, kind="WeightTraining", minutes=40, name="Core")]))
        self.assertEqual(len(self.logs()), 2)

    def test_a_workout_you_already_typed_in_is_not_added_twice(self):
        db.add_run_log("2026-11-17", "strength", 0, 2400, db_path=self.path)
        result = self.run_sync(FakeStrava([
            activity(2, kind="WeightTraining", minutes=42)]))
        self.assertEqual(len(self.logs()), 1)
        self.assertIn("1 already in your log", result["message"])
        # a different kind of workout that day is not a duplicate
        self.run_sync(FakeStrava([activity(3, kind="Ride", minutes=42)]))
        self.assertEqual(len(self.logs()), 2)

    def test_other_workouts_do_not_add_running_miles(self):
        self.run_sync(FakeStrava([activity(2, kind="Ride", miles=30),
                                  activity(3, kind="Run", miles=3, minutes=30)]))
        import run_browser
        self.assertEqual(run_browser.totals(self.logs())["miles"], 3.0)

    def test_no_weather_lookup_or_temperature_question_for_them(self):
        calls = []
        ss.sync(self.path, today=TODAY, now=NOW,
                fetch=FakeStrava([activity(2, kind="Ride",
                                           start_latlng=[40.7, -111.8])]),
                weather_fetch=lambda url: calls.append(url))
        self.assertEqual(calls, [])


class CatchUpTests(DbCase):
    def test_the_first_sync_after_the_upgrade_picks_up_skipped_activities(self):
        self.connect(last_sync_epoch=NOW - 3600)          # flag still 0
        # These were all looked at (and skipped) by the old version.
        db.mark_strava_seen([1, 2, 3], self.path)
        db.add_run_log("2026-11-17", "easy", 5, 3000, strava_id=1,
                       db_path=self.path)
        strava = FakeStrava([activity(1), activity(2, kind="Ride"),
                             activity(3, kind="WeightTraining",
                                      day="2026-11-10")])
        result = ss.sync(self.path, today=TODAY, now=NOW, fetch=strava)
        self.assertEqual(len(result["others"]), 2)
        self.assertEqual(sorted(l["strava_id"] for l in self.logs()), [1, 2, 3])
        self.assertEqual(db.get_strava(self.path)["other_backfill_done"], 1)
        # it looked back over the whole first window, not just a few days
        first = [c[0] for c in strava.calls
                 if c[0].startswith(ss.ACTIVITIES_URL)][0]
        self.assertIn(f"after={NOW - 30 * 86400}", first)
        # ...and only once
        again = ss.sync(self.path, today=TODAY, now=NOW, fetch=strava)
        self.assertEqual(again["others"], [])
        db.delete_run_log(
            [l for l in self.logs() if l["strava_id"] == 2][0]["id"],
            db_path=self.path)
        ss.sync(self.path, today=TODAY, now=NOW, fetch=strava)
        self.assertEqual(sorted(l["strava_id"] for l in self.logs()), [1, 3])

    def test_a_skipped_run_that_was_a_duplicate_stays_skipped(self):
        self.connect(last_sync_epoch=NOW - 3600)
        db.mark_strava_seen([5], self.path)         # a run skipped as duplicate
        ss.sync(self.path, today=TODAY, now=NOW,
                fetch=FakeStrava([activity(5)]))
        self.assertEqual(self.logs(), [])


class PlanEffectTests(test_linking.LinkCase):
    def connect(self, **extra):
        fields = dict(client_id="123", client_secret="s" * 20,
                      access_token="tok", refresh_token="ref",
                      expires_at=NOW + 3600, athlete_name="Dax B")
        fields.update(extra)
        db.save_strava(self.path, **fields)

    def test_a_strava_workout_means_a_cross_training_day_is_not_missed(self):
        cross_day = self.planned(test_linking.TUE)
        self.assertEqual(cross_day["workout_type"], "cross")
        self.connect(other_backfill_done=1)
        ss.sync(self.path, today=date(2026, 11, 18), now=NOW,
                fetch=FakeStrava([activity(9, kind="Ride",
                                           day=test_linking.TUE)]))
        self.app.config["TODAY"] = date(2026, 11, 18)
        page = self.text(self.client.get("/plan"))
        row = page[page.index("Cross-training"):][:400]
        self.assertNotIn("Missed", row)
        self.assertIn("Done", row)

    def test_without_a_workout_the_day_is_still_missed(self):
        self.app.config["TODAY"] = date(2026, 11, 18)
        page = self.text(self.client.get("/plan"))
        self.assertIn("Missed", page)

    def test_a_ride_on_a_run_day_does_not_count_as_the_run(self):
        monday = self.planned(test_linking.MON)
        ride = db.add_run_log(test_linking.MON, "cross", 0, 3600,
                              db_path=self.path)
        plan_store.link_logs_to_workouts(self.path)
        self.assertIsNone(self.link_of(ride))
        self.assertEqual(db.get_workouts(
            test_linking.MON, test_linking.MON, db_path=self.path)[0]["id"],
            monday["id"])
        logs = db.get_run_logs(db_path=self.path)
        week = {"start_date": test_linking.MON}
        self.assertEqual(
            len(proposals.missed_workouts(week, [monday], logs)), 1)

    def test_home_page_names_the_workout_counted_for_the_plan_and_lists_the_rest_as_extras(self):
        self.connect(other_backfill_done=1)
        monday = self.planned(test_linking.MON)
        mon_miles = monday["distance_miles"]
        ss.sync(self.path, today=date(2026, 11, 16), now=NOW,
                fetch=FakeStrava([
                    activity(1, miles=mon_miles, minutes=30,
                             day=test_linking.MON, name="Plan run"),
                    activity(2, miles=1.0, minutes=11, day=test_linking.MON,
                             name="Cooldown jog"),
                    activity(3, kind="Walk", day=test_linking.MON,
                             name="Dog walk", minutes=40)]))
        self.app.config["TODAY"] = date(2026, 11, 16)
        home = self.text(self.client.get("/"))
        # the plan's run is what Monday counts as ("You did"); the other two
        # are listed once, under "Also that day", in the day's details
        self.assertEqual(home.count("You did:"), 1)
        self.assertEqual(home.count("Also that day:"), 1)
        self.assertIn("1.00 mi @ 11:00", home)
        self.assertIn("Done 1 of 6", home)
        log = self.text(self.client.get("/log"))
        for name in ("Plan run", "Cooldown jog", "Dog walk"):
            self.assertIn(name, log)

    def test_last_logged_skips_the_extras(self):
        logs = [
            {"id": 3, "date": "2026-11-17", "workout_type": "easy",
             "workout_id": None},                      # extra run, same day
            {"id": 2, "date": "2026-11-17", "workout_type": "easy",
             "workout_id": 7},                         # counted for the plan
            {"id": 1, "date": "2026-11-16", "workout_type": "easy",
             "workout_id": None}]
        self.assertEqual(dashboard._last_counted_log(logs)["id"], 2)
        walk = [{"id": 9, "date": "2026-11-18", "workout_type": "cross",
                 "workout_id": None}] + logs
        self.assertEqual(dashboard._last_counted_log(walk)["id"], 2)
        lone = [{"id": 4, "date": "2026-11-18", "workout_type": "easy",
                 "workout_id": None}] + logs
        self.assertEqual(dashboard._last_counted_log(lone)["id"], 4)   # no plan that day
        self.assertIsNone(dashboard._last_counted_log(walk[:1]))

    def test_the_card_says_what_you_did_for_a_non_run(self):
        db.add_run_log(test_linking.TUE, "cross", 0, 3000, db_path=self.path)
        plan_store.link_logs_to_workouts(self.path)
        card = dashboard.today_card(
            dashboard.build_dashboard(date(2026, 11, 17), self.path))
        self.assertIn("You did cross-training: 50:00", card["detail"])

    def test_quick_log_stays_when_only_a_walk_was_logged_today(self):
        db.add_run_log(test_linking.MON, "cross", 0, 1800, db_path=self.path)
        self.app.config["TODAY"] = date(2026, 11, 16)
        page = self.text(self.client.get("/"))
        self.assertIn('name="distance"', page)


if __name__ == "__main__":
    unittest.main()


class RecategorizeWorkoutTests(DbCase):
    """Strava's generic "Workout" and yoga are cross-training. Ones imported
    while "Workout" still meant Strength are moved over once."""

    def add(self, notes, kind="strength", strava_id=None):
        return db.add_run_log("2026-11-17", kind, 0, 2400, notes=notes,
                              db_path=self.path, strava_id=strava_id)

    def kind_of(self, log_id):
        return {l["id"]: l["workout_type"] for l in self.logs()}[log_id]

    def test_new_generic_workouts_and_yoga_are_cross_training(self):
        self.connect(other_backfill_done=1, workout_recat_done=1)
        ss.sync(self.path, today=TODAY, now=NOW, fetch=FakeStrava([
            activity(2, kind="Workout", minutes=30, name="Gym"),
            activity(3, kind="Yoga", minutes=45, name="Flow"),
            activity(4, kind="WeightTraining", minutes=40, name="Legs")]))
        kinds = {l["strava_id"]: l["workout_type"] for l in self.logs()}
        self.assertEqual(kinds, {2: "cross", 3: "cross", 4: "strength"})

    def test_old_generic_workouts_are_moved_to_cross_training(self):
        titles = ["Workout", "Morning Workout (Workout)",
                  "Gym (Workout, 1.2 mi)"]
        moved = [self.add(t, strava_id=10 + i) for i, t in enumerate(titles)]
        self.assertEqual(ss.recategorize_generic_workouts(self.path), 3)
        for log_id in moved:
            self.assertEqual(self.kind_of(log_id), "cross")

    def test_other_strength_is_left_alone(self):
        keep = [
            self.add("Legs (Weight training)", strava_id=20),
            self.add("Leg Workout (Weight training)", strava_id=21),
            self.add("Evening (Workout) (Weight training)", strava_id=22),
            self.add("Workout", strava_id=None),            # typed by hand
            self.add("Workout", kind="cross", strava_id=23)]  # already cross
        self.assertEqual(ss.recategorize_generic_workouts(self.path), 0)
        self.assertEqual([self.kind_of(i) for i in keep],
                         ["strength"] * 4 + ["cross"])

    def test_the_first_sync_does_it_once_and_a_later_edit_sticks(self):
        self.connect(other_backfill_done=1)
        log_id = self.add("Workout", strava_id=30)
        ss.sync(self.path, today=TODAY, now=NOW, fetch=FakeStrava([]))
        self.assertEqual(self.kind_of(log_id), "cross")
        self.assertEqual(db.get_strava(self.path)["workout_recat_done"], 1)
        # you change it back by hand: the next sync must not undo that
        db.update_run_log(log_id, db_path=self.path, workout_type="strength")
        ss.sync(self.path, today=TODAY, now=NOW + 900, fetch=FakeStrava([]))
        self.assertEqual(self.kind_of(log_id), "strength")

    def test_a_planned_cross_day_now_counts_the_recategorized_workout(self):
        from tests.test_linking import LinkCase
        # (the plan's Tuesday is cross-training; Thursday is strength)
        case = LinkCase()
        case.setUp()
        self.addCleanup(case.tearDown)
        thursday = "2026-11-19"
        log_id = db.add_run_log(thursday, "strength", 0, 1800,
                                notes="Gym (Workout)", db_path=case.path,
                                strava_id=40)
        self.assertEqual(ss.recategorize_generic_workouts(case.path), 1)
        row = next(l for l in db.get_run_logs(db_path=case.path)
                   if l["id"] == log_id)
        self.assertEqual(row["workout_type"], "cross")
        # still counts for the planned strength day (any workout does)
        self.assertEqual(row["workout_id"], case.planned(thursday)["id"])
