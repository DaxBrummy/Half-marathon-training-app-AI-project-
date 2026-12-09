"""Tests for goals.py: priority rules, migration, weekly-mileage suggestion."""

import os
import tempfile
import unittest
from datetime import date, timedelta

import db
import fitness
import goals

TODAY = date(2026, 11, 18)


class Base(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        db.init_db(self.path)

    def tearDown(self):
        os.remove(self.path)

    def race(self, name, miles, when, seconds=None, label=None):
        return db.add_goal(name, "race", label or goals.distance_name(miles),
                           miles, when, seconds, db_path=self.path)

    def roles(self):
        return goals.classify(db.get_goals(self.path), TODAY)


class PriorityTests(Base):
    def test_soonest_half_or_longer_wins(self):
        marathon = self.race("Marathon", 26.219, "2027-05-01")
        half = self.race("Half", 13.109, "2027-03-01")
        roles = self.roles()
        self.assertEqual(roles[half], goals.PRIORITY)
        self.assertEqual(roles[marathon], goals.LATER)

    def test_short_race_close_to_the_long_one_is_quiet(self):
        half = self.race("Half", 13.109, "2027-04-24")
        tenk = self.race("10K", 6.214, "2027-03-10")          # 45 days before
        roles = self.roles()
        self.assertEqual(roles[half], goals.PRIORITY)
        self.assertEqual(roles[tenk], goals.TUNE_UP_QUIET)

    def test_exactly_sixty_days_is_still_quiet_sixty_one_adjusts(self):
        half = self.race("Half", 13.109, "2027-04-24")
        a = self.race("A", 3.107, "2027-02-23")               # 60 days
        b = self.race("B", 3.107, "2027-02-22")               # 61 days
        roles = self.roles()
        self.assertEqual(roles[a], goals.TUNE_UP_QUIET)
        self.assertEqual(roles[b], goals.TUNE_UP_ADJUSTS)
        self.assertEqual([g["id"] for g in goals.tune_up_goals(
            db.get_goals(self.path), TODAY)], [b])

    def test_short_race_with_no_long_race_is_priority(self):
        tenk = self.race("10K", 6.214, "2027-02-01")
        self.assertEqual(self.roles()[tenk], goals.PRIORITY)

    def test_short_race_is_not_priority_over_a_distant_long_race(self):
        half = self.race("Half", 13.109, "2027-09-01")
        tenk = self.race("10K", 6.214, "2027-02-01")
        roles = self.roles()
        self.assertEqual(roles[half], goals.PRIORITY)
        self.assertEqual(roles[tenk], goals.TUNE_UP_ADJUSTS)

    def test_maintenance_only_when_no_race_is_coming(self):
        m = db.add_goal("Stay fit", "maintain", db_path=self.path)
        self.assertEqual(self.roles()[m], goals.PRIORITY)
        half = self.race("Half", 13.109, "2027-04-24")
        self.assertEqual(self.roles()[m], goals.STANDBY)
        self.assertEqual(self.roles()[half], goals.PRIORITY)

    def test_past_races_and_archived_goals_are_ignored(self):
        old = self.race("Old", 13.109, "2026-10-01")
        gone = self.race("Gone", 26.219, "2027-01-01")
        db.update_goal(gone, db_path=self.path, status="archived")
        roles = self.roles()
        self.assertEqual(roles[old], goals.PAST)
        self.assertEqual(roles[gone], goals.ARCHIVED)
        self.assertIsNone(goals.priority_goal(db.get_goals(self.path), TODAY))

    def test_race_today_still_counts(self):
        race = self.race("Today", 13.109, TODAY.isoformat())
        self.assertEqual(self.roles()[race], goals.PRIORITY)

    def test_newest_maintenance_goal_wins(self):
        db.add_goal("Old", "maintain", db_path=self.path)
        new = db.add_goal("New", "maintain", db_path=self.path)
        self.assertEqual(self.roles()[new], goals.PRIORITY)


class TargetTests(Base):
    def test_no_goals(self):
        self.assertEqual(goals.active_target(self.path, TODAY)["kind"], "none")

    def test_race_target(self):
        self.race("Fall Marathon", 26.219, "2027-04-24", 12600, "Marathon")
        target = goals.active_target(self.path, TODAY)
        self.assertEqual((target["kind"], target["label"],
                          target["goal_seconds"], target["downhill"]),
                         ("race", "Marathon", 12600, False))
        self.assertEqual(target["race_date"], date(2027, 4, 24))

    def test_maintenance_target_has_no_date(self):
        db.add_goal("Stay fit", "maintain", target_weekly_miles=20,
                    db_path=self.path)
        target = goals.active_target(self.path, TODAY)
        self.assertEqual((target["kind"], target["weekly_miles"],
                          target["race_date"]), ("maintain", 20, None))

    def test_profile_becomes_goal_one(self):
        db.save_profile("SLC Half", "2027-04-24", 7200, "2026-11-16",
                        db_path=self.path)
        target = goals.active_target(self.path, TODAY)
        goal = target["goal"]
        self.assertEqual((goal["name"], goal["distance_label"],
                          goal["goal_time_seconds"], goal["plan_start"],
                          goal["downhill"], goal["start_miles"]),
                         ("SLC Half", "Half Marathon", 7200, "2026-11-16", 1,
                          12.0))
        self.assertEqual(len(db.get_goals(self.path)), 1)
        goals.ensure_goals(self.path)                      # safe to repeat
        self.assertEqual(len(db.get_goals(self.path)), 1)

    def test_a_deleted_goal_is_not_brought_back(self):
        db.save_profile("SLC Half", "2027-04-24", 7200, "2026-11-16",
                        db_path=self.path)
        goals.ensure_goals(self.path)
        for goal in db.get_goals(self.path):
            db.delete_goal(goal["id"], self.path)
        goals.ensure_goals(self.path)           # must not come back
        self.assertEqual(db.get_goals(self.path), [])
        self.assertEqual(goals.active_target(self.path, TODAY)["kind"],
                         "none")

    def test_view_target_keeps_a_finished_race(self):
        db.save_profile("SLC Half", "2027-04-24", 7200, "2026-11-16",
                        db_path=self.path)
        import plan_store
        db.add_best_time("Marathon", fitness.DISTANCES["Marathon"], 18000,
                         "2026-10-01", db_path=self.path)
        plan_store.generate_and_apply(date(2026, 11, 16), self.path)
        after = date(2027, 5, 1)
        self.assertEqual(goals.active_target(self.path, after)["kind"],
                         "none")
        self.assertEqual(goals.view_target(self.path, after)["name"],
                         "SLC Half")


class SuggestionTests(unittest.TestCase):
    def logs(self, weekly):
        """weekly = miles per week, oldest first, ending last full week."""
        monday = goals.monday_on_or_before(TODAY)
        rows = []
        for index, miles in enumerate(reversed(weekly), start=1):
            rows.append({"date": (monday - timedelta(days=7 * index)
                                  ).isoformat(), "distance_miles": miles})
        return rows

    def test_average_of_four_weeks(self):
        self.assertEqual(goals.suggest_weekly_miles(
            self.logs([20, 22, 18, 24]), TODAY), 21.0)

    def test_rounds_to_half_mile(self):
        self.assertEqual(goals.suggest_weekly_miles(
            self.logs([20, 21, 22, 22]), TODAY), 21.0)

    def test_too_little_history(self):
        self.assertIsNone(goals.suggest_weekly_miles([], TODAY))
        self.assertIsNone(goals.suggest_weekly_miles(
            self.logs([20]), TODAY))

    def test_weeks_before_your_first_run_are_not_zeros(self):
        rows = self.logs([0, 0, 20, 24])
        rows = [r for r in rows if r["distance_miles"]]
        self.assertEqual(goals.suggest_weekly_miles(rows, TODAY), 22.0)

    def test_this_unfinished_week_is_ignored(self):
        rows = self.logs([20, 20, 20, 20]) + [
            {"date": TODAY.isoformat(), "distance_miles": 3}]
        self.assertEqual(goals.suggest_weekly_miles(rows, TODAY), 20.0)

    def test_a_missed_week_counts_as_zero_once_you_have_started(self):
        rows = self.logs([20, 0, 20, 20])
        rows = [r for r in rows if r["distance_miles"]]
        self.assertEqual(goals.suggest_weekly_miles(rows, TODAY), 15.0)


class ValidationTests(unittest.TestCase):
    def check(self, **kw):
        base = dict(kind="race", name="Fall Marathon", distance="Marathon",
                    custom_miles="", date_text="2027-04-24", time_text="",
                    weekly_text="", downhill=False, today=TODAY)
        base.update(kw)
        return goals.validate_goal_entry(**base)

    def test_good_race(self):
        fields = self.check(time_text="3:59:00", downhill=True)
        self.assertEqual((fields["distance_label"], fields["race_date"],
                          fields["goal_time_seconds"], fields["downhill"]),
                         ("Marathon", "2027-04-24", 14340, 1))
        self.assertAlmostEqual(fields["distance_miles"], 26.219, places=2)

    def test_goal_time_is_optional(self):
        self.assertIsNone(self.check()["goal_time_seconds"])

    def test_custom_distance(self):
        fields = self.check(distance="Custom", custom_miles="31")
        self.assertEqual(fields["distance_miles"], 31.0)

    def test_problems(self):
        for kw in (dict(name=" "), dict(name="x" * 81),
                   dict(distance="Nope"), dict(date_text="soon"),
                   dict(date_text="2026-01-01"),
                   dict(distance="Custom", custom_miles="abc"),
                   dict(distance="Custom", custom_miles="0.2"),
                   dict(distance="Custom", custom_miles="400"),
                   dict(time_text="1:00"),            # 4 min/mi marathon
                   dict(time_text="fast"), dict(kind="other")):
            with self.assertRaises(ValueError, msg=str(kw)):
                self.check(**kw)

    def test_past_date_allowed_when_editing(self):
        self.assertEqual(self.check(date_text="2026-01-01",
                                    allow_past=True)["race_date"],
                         "2026-01-01")

    def test_maintain(self):
        fields = self.check(kind="maintain", weekly_text="22.3")
        self.assertEqual((fields["kind"], fields["target_weekly_miles"],
                          fields["race_date"]), ("maintain", 22.5, None))
        self.assertIsNone(self.check(kind="maintain")["target_weekly_miles"])
        for bad in ("abc", "2", "500"):
            with self.assertRaises(ValueError):
                self.check(kind="maintain", weekly_text=bad)


if __name__ == "__main__":
    unittest.main()
