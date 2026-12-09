"""Tests for plans built for different goals: distances, maintenance,
short-notice plans, tune-up races and switching the plan between goals."""

import os
import tempfile
import unittest
from datetime import date, timedelta

import db
import fitness
import goals
import plan_generator as pg
import plan_store

MARATHON = fitness.DISTANCES["Marathon"]
VDOT = fitness.vdot_from_performance(4 * 3600, MARATHON)
START = date(2026, 11, 16)


def race_date(weeks):
    return (START + timedelta(days=7 * weeks - 1))   # Sunday of the last week


def plan_for(miles, weeks, **kw):
    kw.setdefault("downhill", False)
    return pg.generate_plan(START, race_date(weeks), VDOT, None,
                            race_miles=miles, **kw)


def workouts(plan):
    return [w for week in plan for w in week["workouts"]]


class ProfileTests(unittest.TestCase):
    def test_profiles_by_distance(self):
        names = [pg.race_profile(m)["name"] for m in (3.1, 6.2, 13.1, 26.2,
                                                       31.1, 62, 100)]
        self.assertEqual(names, ["short", "short", "half", "marathon",
                                 "ultra", "ultra", "ultra"])

    def test_longer_races_need_more_weeks_and_miles(self):
        half, full, ultra = (pg.race_profile(m) for m in (13.1, 26.2, 100))
        self.assertLess(half["min_weeks"], full["min_weeks"])
        self.assertLess(full["min_weeks"], ultra["min_weeks"])
        self.assertLess(half["peak_miles"], full["peak_miles"])
        self.assertLess(full["long_cap"], ultra["long_cap"])


class DistancePlanTests(unittest.TestCase):
    def test_marathon_plan(self):
        plan = plan_for(26.219, 20, start_miles=20)
        self.assertEqual(len(plan), 20)
        long_runs = [w["distance_miles"] for w in workouts(plan)
                     if w["workout_type"] == "long"]
        self.assertEqual(max(long_runs), 20.0)
        race = [w for w in workouts(plan) if w["workout_type"] == "race"]
        self.assertEqual(len(race), 1)
        self.assertEqual(race[0]["distance_miles"], 26.2)
        self.assertEqual(race[0]["date"], race_date(20).isoformat())
        self.assertNotIn("downhill", race[0]["description"])
        self.assertIn("Target about", race[0]["description"])

    def test_marathon_taper_is_three_weeks(self):
        plan = plan_for(26.219, 20, start_miles=20)
        self.assertEqual([w["phase"] for w in plan[-3:]], ["taper"] * 3)
        peak = max(w["target_miles"] for w in plan[:-3])
        self.assertLess(plan[-3]["target_miles"], peak)
        self.assertLess(plan[-2]["target_miles"], plan[-3]["target_miles"])

    def test_marathon_too_soon_is_rejected(self):
        with self.assertRaises(ValueError):
            plan_for(26.219, 12, start_miles=20)

    def test_goal_time_sets_race_pace(self):
        plan = pg.generate_plan(START, race_date(20), VDOT, 14400,
                                race_miles=26.219, start_miles=20)
        race = [w for w in workouts(plan) if w["workout_type"] == "race"][0]
        self.assertEqual(race["target_pace_secs"],
                         int(round(14400 / 26.219)))
        self.assertIn("Goal 4:00:00", race["description"])

    def test_short_race_plan(self):
        plan = plan_for(6.214, 10, start_miles=12)
        long_runs = [w["distance_miles"] for w in workouts(plan)
                     if w["workout_type"] == "long"]
        self.assertLessEqual(max(long_runs), 8.0)
        self.assertEqual(plan[-1]["phase"], "taper")

    def test_ultra_has_back_to_backs_and_long_long_runs(self):
        plan = plan_for(31.07, 24, start_miles=25)
        days = workouts(plan)
        back = [w for w in days if "Back-to-back" in (w["description"] or "")]
        self.assertGreaterEqual(len(back), 4)
        self.assertEqual(max(w["distance_miles"] for w in days
                             if w["workout_type"] == "long"), 22.0)
        by_date = {w["date"]: w for w in days}
        for w in back:                       # the day before is the long run
            before = date.fromisoformat(w["date"]) - timedelta(days=1)
            self.assertEqual(by_date[before.isoformat()]["workout_type"],
                             "long")
            after = by_date.get((date.fromisoformat(w["date"])
                                 + timedelta(days=1)).isoformat())
            if after:
                self.assertNotIn(after["workout_type"],
                                 ("tempo", "intervals"))

    def test_half_plan_unchanged_by_defaults(self):
        explicit = pg.generate_plan(START, "2027-04-24", VDOT, 7200,
                                    race_miles=fitness.HALF_MARATHON_MILES)
        default = pg.generate_plan(START, "2027-04-24", VDOT, 7200)
        self.assertEqual([w["target_miles"] for w in explicit],
                         [w["target_miles"] for w in default])
        self.assertIn("downhill", explicit[-1]["workouts"][-3]["description"]
                      + explicit[-1]["workouts"][-2]["description"]
                      + [w for w in explicit[-1]["workouts"]
                         if w["workout_type"] == "race"][0]["description"])

    def test_downhill_flag_controls_downhill_repeats(self):
        yes = " ".join(w["description"] for w in workouts(plan_for(
            13.109, 23, start_miles=12, downhill=True)))
        no = " ".join(w["description"] for w in workouts(plan_for(
            13.109, 23, start_miles=12, downhill=False)))
        self.assertIn("Downhill repeats", yes)
        self.assertNotIn("Downhill", no)

    def test_one_workout_per_day_and_no_back_to_back_hard_days(self):
        for miles, weeks in ((26.219, 22), (31.07, 24), (6.214, 12)):
            plan = plan_for(miles, weeks, start_miles=20 if miles > 20 else 12)
            days = workouts(plan)
            dates = [w["date"] for w in days]
            self.assertEqual(len(dates), len(set(dates)))
            self.assertEqual(len(dates), 7 * weeks)
            for a, b in zip(days, days[1:]):
                self.assertFalse(
                    a["workout_type"] in ("tempo", "intervals")
                    and b["workout_type"] in ("tempo", "intervals"),
                    (a["date"], b["date"]))


class MaintenanceTests(unittest.TestCase):
    def test_steady_weeks(self):
        plan = pg.generate_maintenance_plan(START, 12, VDOT, 24)
        self.assertEqual(len(plan), 12)
        self.assertEqual([w["target_miles"] for w in plan],
                         [24, 24, 24, 19.0, 24, 24, 24, 19.0, 24, 24, 24,
                          19.0])
        self.assertTrue(all(w["phase"] == "maintain" for w in plan))
        self.assertEqual([w["is_cutback"] for w in plan][:4],
                         [False, False, False, True])

    def test_week_totals_match_workouts(self):
        for week in pg.generate_maintenance_plan(START, 8, VDOT, 20):
            self.assertAlmostEqual(pg.total_run_miles(week["workouts"]),
                                   week["target_miles"])

    def test_one_quality_run_alternating(self):
        plan = pg.generate_maintenance_plan(START, 4, VDOT, 24)
        kinds = [[w["workout_type"] for w in week["workouts"]
                  if w["workout_type"] in ("tempo", "intervals")]
                 for week in plan]
        self.assertEqual(kinds, [["tempo"], ["intervals"], ["tempo"], []])

    def test_low_mileage_has_no_hard_sessions(self):
        plan = pg.generate_maintenance_plan(START, 3, VDOT, 8)
        self.assertEqual([w["workout_type"] for week in plan
                          for w in week["workouts"]
                          if w["workout_type"] in ("tempo", "intervals")], [])

    def test_validation(self):
        with self.assertRaises(ValueError):
            pg.generate_maintenance_plan("2026-11-17", 4, VDOT, 20)
        with self.assertRaises(ValueError):
            pg.generate_maintenance_plan(START, 4, VDOT, 2)
        with self.assertRaises(ValueError):
            pg.generate_maintenance_plan(START, 0, VDOT, 20)


class ShortNoticeTests(unittest.TestCase):
    def race(self, weeks, miles=6.214):
        return {"date": race_date(weeks), "miles": miles,
                "goal_seconds": None, "downhill": False}

    def test_ends_with_race_week(self):
        plan = pg.generate_maintenance_plan(START, 0, VDOT, 20,
                                            race=self.race(5))
        self.assertEqual(len(plan), 5)
        self.assertEqual([w["phase"] for w in plan][-2:], ["taper", "taper"])
        races = [w for w in workouts(plan) if w["workout_type"] == "race"]
        self.assertEqual(len(races), 1)
        self.assertEqual(races[0]["distance_miles"], 6.2)

    def test_pre_race_week_is_lighter(self):
        plan = pg.generate_maintenance_plan(START, 0, VDOT, 20,
                                            race=self.race(5))
        self.assertEqual(plan[-2]["target_miles"], 16.0)

    def test_a_race_this_week(self):
        plan = pg.generate_maintenance_plan(START, 0, VDOT, 20,
                                            race=self.race(1, 3.107))
        self.assertEqual(len(plan), 1)
        self.assertEqual(plan[0]["workouts"][-1]["workout_type"], "race")

    def test_race_before_start_rejected(self):
        with self.assertRaises(ValueError):
            pg.generate_maintenance_plan(
                START, 0, VDOT, 20,
                race={"date": START - timedelta(days=3), "miles": 6.2,
                      "goal_seconds": None})


class TuneUpTests(unittest.TestCase):
    def setUp(self):
        self.base = pg.generate_plan(START, "2027-04-24", VDOT, 7200)

    def tune(self, when, miles=6.214):
        return pg.generate_plan(
            START, "2027-04-24", VDOT, 7200,
            tune_ups=[{"date": when, "miles": miles, "name": "Jan 10K",
                       "goal_seconds": None}])

    def day(self, plan, iso):
        return next(w for w in workouts(plan) if w["date"] == iso)

    def test_race_replaces_the_day_and_neighbours_are_gentle(self):
        plan = self.tune("2027-01-23")
        self.assertEqual(self.day(plan, "2027-01-23")["workout_type"], "race")
        self.assertIn("Tune-up race", self.day(plan, "2027-01-23")["description"])
        self.assertEqual(self.day(plan, "2027-01-24")["workout_type"], "rest")
        self.assertLessEqual(self.day(plan, "2027-01-22")["distance_miles"]
                             or 0, 2.0)
        for back in (1, 2):
            iso = (date(2027, 1, 23) - timedelta(days=back)).isoformat()
            self.assertNotIn(self.day(plan, iso)["workout_type"],
                             ("tempo", "intervals", "long"))

    def test_week_total_matches_workouts(self):
        for week in self.tune("2027-01-23"):
            self.assertAlmostEqual(pg.total_run_miles(week["workouts"]),
                                   week["target_miles"])

    def test_other_weeks_are_unchanged(self):
        plan = self.tune("2027-01-23")
        changed = [a["week_number"] for a, b in zip(plan, self.base)
                   if [w["description"] for w in a["workouts"]]
                   != [w["description"] for w in b["workouts"]]]
        self.assertLessEqual(len(changed), 2)

    def test_race_week_and_outside_dates_are_ignored(self):
        for when in ("2027-04-21", "2026-11-01", "2027-06-01"):
            plan = self.tune(when)
            self.assertEqual(
                [w["workout_type"] for w in workouts(plan)],
                [w["workout_type"] for w in workouts(self.base)])


class StoreCase(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        db.init_db(self.path)
        # The profile row holds the plan's bookkeeping; the app always has
        # one. Mark it migrated so it doesn't become a goal of its own.
        db.save_profile("x", "2027-04-24", 7200, "2026-11-16",
                        db_path=self.path)
        db.mark_goals_migrated(self.path)
        db.add_best_time("Marathon", MARATHON, 4 * 3600, "2026-10-01",
                         db_path=self.path)

    def tearDown(self):
        os.remove(self.path)

    def race(self, name, miles, when, seconds=None, **kw):
        return db.add_goal(name, "race", goals.distance_name(miles), miles,
                           when, seconds, db_path=self.path, **kw)


class StoreTests(StoreCase):
    TODAY = date(2026, 11, 16)

    def test_needs_a_goal(self):
        with self.assertRaises(ValueError):
            plan_store.generate_and_apply(self.TODAY, self.path)

    def test_marathon_plan_is_saved(self):
        goal = self.race("Fall Marathon", 26.219, "2027-04-24", 14400)
        weeks = plan_store.generate_and_apply(self.TODAY, self.path)
        self.assertGreaterEqual(weeks, 20)
        self.assertEqual(plan_store.plan_goal_id(self.path), goal)
        self.assertEqual(db.get_goal(goal, self.path)["plan_start"],
                         "2026-11-16")
        race = [w for w in db.get_workouts(db_path=self.path)
                if w["workout_type"] == "race"]
        self.assertEqual(race[0]["distance_miles"], 26.2)

    def test_start_miles_come_from_recent_running(self):
        self.race("Marathon", 26.219, "2027-04-24")
        for week in range(1, 5):
            db.add_run_log(
                (date(2026, 11, 9) - timedelta(days=7 * (week - 1))).isoformat(),
                "easy", 30.0, 30 * 600, db_path=self.path)
        target = goals.active_target(self.path, self.TODAY)
        settings = plan_store.plan_settings(target, self.TODAY, self.path)
        self.assertEqual((settings["start_miles"], settings["source"]),
                         (30.0, "recent"))

    def test_close_race_gets_a_short_notice_plan(self):
        self.race("10K", 6.214, "2026-12-19")
        target = goals.active_target(self.path, self.TODAY)
        self.assertTrue(plan_store.plan_is_short_notice(
            target, self.TODAY, self.path))
        plan_store.generate_and_apply(self.TODAY, self.path)
        weeks = db.get_plan_weeks(self.path)
        self.assertEqual(weeks[-1]["phase"], "taper")

    def test_maintenance_plan(self):
        db.add_goal("Stay fit", "maintain", target_weekly_miles=20,
                    db_path=self.path)
        plan_store.generate_and_apply(self.TODAY, self.path)
        weeks = db.get_plan_weeks(self.path)
        self.assertGreaterEqual(len(weeks), 12)
        self.assertEqual(weeks[0]["target_miles"], 20)
        self.assertFalse(plan_store.plan_mismatch(self.TODAY, self.path))

    def test_maintenance_uses_recent_running_when_no_target(self):
        db.add_goal("Stay fit", "maintain", db_path=self.path)
        for week in range(1, 5):
            db.add_run_log(
                (date(2026, 11, 9) - timedelta(days=7 * (week - 1))).isoformat(),
                "easy", 18.0, 18 * 600, db_path=self.path)
        plan_store.generate_and_apply(self.TODAY, self.path)
        self.assertEqual(db.get_plan_weeks(self.path)[0]["target_miles"], 18)

    def test_maintenance_is_extended_before_it_runs_out(self):
        db.add_goal("Stay fit", "maintain", target_weekly_miles=20,
                    db_path=self.path)
        plan_store.generate_and_apply(self.TODAY, self.path)
        count = len(db.get_plan_weeks(self.path))
        self.assertFalse(plan_store.maintain_upkeep(self.TODAY, self.path))
        late = self.TODAY + timedelta(days=7 * (count - 2))
        self.assertTrue(plan_store.maintain_upkeep(late, self.path))
        self.assertGreater(len(db.get_plan_weeks(self.path)), count)

    def test_no_best_times_means_no_plan(self):
        for r in db.get_best_times(self.path):
            db.delete_best_time(r["id"], self.path)
        self.race("Half", 13.109, "2027-04-24")
        with self.assertRaises(ValueError):
            plan_store.generate_and_apply(self.TODAY, self.path)


class SwitchTests(StoreCase):
    TODAY = date(2026, 11, 16)

    def test_sooner_long_race_takes_over_and_history_is_kept(self):
        first = self.race("Spring Half", 13.109, "2027-04-24", 7200)
        plan_store.generate_and_apply(self.TODAY, self.path)
        old_weeks = len(db.get_plan_weeks(self.path))
        later = date(2026, 11, 25)
        db.add_run_log("2026-11-18", "easy", 3.0, 1800, db_path=self.path)
        plan_store.generate_and_apply(later, self.path)    # link the log
        second = self.race("Winter Half", 13.109, "2027-02-20", 7200)
        # the old goal is still live, so nothing switches without a yes
        self.assertIsNone(
            plan_store.follow_goals(later, self.path, changed=second))
        self.assertEqual(plan_store.plan_goal_id(self.path), first)
        with self.assertRaises(plan_store.SwitchNeedsConfirmation):
            plan_store.generate_and_apply(later, self.path)
        plan_store.generate_and_apply(later, self.path, confirmed=True)
        self.assertEqual(plan_store.plan_goal_id(self.path), second)
        weeks = db.get_plan_weeks(self.path)
        self.assertEqual(weeks[0]["week_number"], 1)
        self.assertLess(len(weeks), old_weeks)
        archived = [w for w in db.get_plan_weeks(self.path,
                                                 include_archived=True)
                    if w["week_number"] >= db.ARCHIVE_OFFSET]
        self.assertEqual(len(archived), old_weeks)
        # the run you already did is still linked to its (archived) workout
        log = db.get_run_logs(db_path=self.path)[0]
        self.assertIsNotNone(log["workout_id"])
        # one workout per date among the live plan
        dates = [w["date"] for w in db.get_workouts(db_path=self.path)]
        self.assertEqual(len(dates), len(set(dates)))
        self.assertIsNotNone(first)

    def test_nothing_happens_when_the_plan_already_follows_the_goal(self):
        self.race("Half", 13.109, "2027-04-24")
        plan_store.generate_and_apply(self.TODAY, self.path)
        self.assertIsNone(plan_store.follow_goals(self.TODAY, self.path))

    def test_quiet_tune_up_does_not_change_the_plan(self):
        self.race("Half", 13.109, "2027-04-24", 7200)
        plan_store.generate_and_apply(self.TODAY, self.path)
        before = [(w["date"], w["workout_type"], w["distance_miles"])
                  for w in db.get_workouts(db_path=self.path)]
        self.race("Spring 10K", 6.214, "2027-03-20")        # 35 days before
        goals_now = db.get_goals(self.path)
        self.assertEqual(goals.tune_up_goals(goals_now, self.TODAY), [])
        plan_store.generate_and_apply(self.TODAY, self.path)
        after = [(w["date"], w["workout_type"], w["distance_miles"])
                 for w in db.get_workouts(db_path=self.path)]
        self.assertEqual(before, after)

    def test_distant_tune_up_is_built_into_the_plan(self):
        self.race("Half", 13.109, "2027-04-24", 7200)
        self.race("Winter 10K", 6.214, "2027-01-23")         # 91 days before
        plan_store.generate_and_apply(self.TODAY, self.path)
        races = [w for w in db.get_workouts(db_path=self.path)
                 if w["workout_type"] == "race"]
        self.assertEqual({w["date"] for w in races},
                         {"2027-01-23", "2027-04-24"})

    def test_race_finishes_and_maintenance_takes_over(self):
        self.race("Half", 13.109, "2027-04-24", 7200)
        db.add_goal("Stay fit", "maintain", target_weekly_miles=20,
                    db_path=self.path)
        plan_store.generate_and_apply(self.TODAY, self.path)
        after = date(2027, 4, 26)
        self.assertIsNotNone(plan_store.plan_mismatch(after, self.path))
        outcome = plan_store.follow_goals(after, self.path)
        self.assertEqual(outcome[1], "ok")
        self.assertEqual(db.get_plan_weeks(self.path)[0]["phase"], "maintain")

    def test_switch_without_best_times_reports_a_problem_and_keeps_the_plan(self):
        self.race("Half", 13.109, "2027-04-24")
        plan_store.generate_and_apply(self.TODAY, self.path)
        for r in db.get_best_times(self.path):
            db.delete_best_time(r["id"], self.path)
        sooner = self.race("Sooner", 13.109, "2027-02-20")
        self.assertIsNone(plan_store.follow_goals(self.TODAY, self.path,
                                                  changed=sooner))
        with self.assertRaises(ValueError):
            plan_store.generate_and_apply(self.TODAY, self.path,
                                          confirmed=True)
        self.assertIsNotNone(plan_store.plan_mismatch(self.TODAY, self.path))
        self.assertTrue(db.get_plan_weeks(self.path))

    def test_week_setup_still_works_for_a_marathon_plan(self):
        self.race("Marathon", 26.219, "2027-04-24")
        plan_store.generate_and_apply(self.TODAY, self.path)
        result = plan_store.apply_week_setup(
            3, 6, None, today=self.TODAY, db_path=self.path)
        self.assertEqual(result["weeks_changed"], [3])

    def test_maintenance_has_no_fixed_race_week(self):
        db.add_goal("Stay fit", "maintain", target_weekly_miles=20,
                    db_path=self.path)
        plan_store.generate_and_apply(self.TODAY, self.path)
        last = len(db.get_plan_weeks(self.path))
        plan_store.validate_week_setup(last, 5, None, self.TODAY, self.path)


if __name__ == "__main__":
    unittest.main()
