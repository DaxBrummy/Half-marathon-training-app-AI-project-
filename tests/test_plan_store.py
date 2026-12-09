"""
Tests for plan_store.py (saving, regenerating and editing the plan).

The most important tests are about REGENERATING: past, hand-edited and
completed workouts must survive, and nothing may be duplicated.

Run from the project folder with:   python -m unittest tests.test_plan_store -v
"""

import os
import tempfile
import unittest
from datetime import date, timedelta

import db
import fitness
import plan_generator as pg
import plan_store as ps

START = "2026-11-16"
RACE = "2027-04-24"
MARATHON = fitness.DISTANCES["Marathon"]
VDOT = fitness.vdot_from_performance(5 * 3600, MARATHON)


def build(**overrides):
    kwargs = dict(start_date=START, race_date=RACE, vdot=VDOT,
                  goal_seconds=7200)
    kwargs.update(overrides)
    return pg.generate_plan(**kwargs)


class StoreTestCase(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        db.init_db(self.path)

    def tearDown(self):
        os.remove(self.path)

    def workouts(self):
        return db.get_workouts(db_path=self.path)

    def by_date(self, iso):
        return [w for w in self.workouts() if w["date"] == iso]


class ApplyPlanTests(StoreTestCase):
    def test_first_save_stores_everything(self):
        added = ps.apply_plan(build(), today=date(2026, 11, 16),
                              db_path=self.path)
        self.assertEqual(added, 23 * 7)
        self.assertEqual(len(db.get_plan_weeks(self.path)), 23)
        self.assertEqual(len(self.workouts()), 23 * 7)
        self.assertTrue(ps.plan_exists(self.path))

    def test_no_workouts_are_created_in_the_past(self):
        ps.apply_plan(build(), today=date(2026, 11, 19), db_path=self.path)
        dates = [w["date"] for w in self.workouts()]
        self.assertEqual(min(dates), "2026-11-19")
        self.assertEqual(len(dates), 23 * 7 - 3)

    def test_applying_twice_creates_no_duplicates(self):
        today = date(2026, 11, 16)
        ps.apply_plan(build(), today=today, db_path=self.path)
        ps.apply_plan(build(), today=today, db_path=self.path)
        dates = [w["date"] for w in self.workouts()]
        self.assertEqual(len(dates), 23 * 7)
        self.assertEqual(len(set(dates)), 23 * 7)
        self.assertEqual(len(db.get_plan_weeks(self.path)), 23)

    def test_unedited_future_workouts_are_replaced(self):
        today = date(2026, 11, 16)
        ps.apply_plan(build(peak_miles=38), today=today, db_path=self.path)
        before = {w["date"]: w["distance_miles"] for w in self.workouts()}
        ps.apply_plan(build(peak_miles=32), today=today, db_path=self.path)
        after = {w["date"]: w["distance_miles"] for w in self.workouts()}
        self.assertNotEqual(before, after)            # plan really changed
        self.assertEqual(set(before), set(after))     # same days covered

    def test_past_workouts_are_never_changed(self):
        ps.apply_plan(build(peak_miles=38), today=date(2026, 11, 16),
                      db_path=self.path)
        before = [w for w in self.workouts() if w["date"] < "2027-01-01"]
        ps.apply_plan(build(peak_miles=32), today=date(2027, 1, 1),
                      db_path=self.path)
        after = [w for w in self.workouts() if w["date"] < "2027-01-01"]
        self.assertEqual(before, after)               # same rows, same ids

    def test_hand_edited_workouts_survive_regeneration(self):
        today = date(2026, 11, 16)
        ps.apply_plan(build(), today=today, db_path=self.path)
        target = self.by_date("2027-02-10")[0]
        ps.edit_workout(target["id"], {
            "workout_type": "easy", "distance_miles": 9.9,
            "target_pace_secs": 700, "description": "My change"},
            db_path=self.path)
        ps.apply_plan(build(peak_miles=32), today=today, db_path=self.path)
        kept = self.by_date("2027-02-10")
        self.assertEqual(len(kept), 1)                # no duplicate
        self.assertEqual(kept[0]["id"], target["id"])
        self.assertEqual(kept[0]["distance_miles"], 9.9)
        self.assertEqual(kept[0]["description"], "My change")
        self.assertEqual(kept[0]["is_edited"], 1)

    def test_completed_workouts_survive_and_stay_linked(self):
        today = date(2026, 11, 16)
        ps.apply_plan(build(), today=today, db_path=self.path)
        planned = self.by_date("2026-11-17")[0]
        log_id = db.add_run_log("2026-11-17", planned["workout_type"], 3.0,
                                2000, workout_id=planned["id"],
                                db_path=self.path)
        ps.apply_plan(build(peak_miles=32), today=today, db_path=self.path)
        log = [l for l in db.get_run_logs(db_path=self.path)
               if l["id"] == log_id][0]
        self.assertEqual(log["workout_id"], planned["id"])
        self.assertEqual(len(self.by_date("2026-11-17")), 1)

    def test_plan_week_rows_are_updated_in_place(self):
        today = date(2026, 11, 16)
        ps.apply_plan(build(peak_miles=38), today=today, db_path=self.path)
        week20_before = db.get_plan_weeks(self.path)[19]
        ps.apply_plan(build(peak_miles=34), today=today, db_path=self.path)
        week20_after = db.get_plan_weeks(self.path)[19]
        self.assertEqual(week20_before["id"], week20_after["id"])
        self.assertLess(week20_after["target_miles"],
                        week20_before["target_miles"])

    def test_changed_start_date_is_rejected(self):
        ps.apply_plan(build(), today=date(2026, 11, 16), db_path=self.path)
        with self.assertRaises(ValueError):
            ps.apply_plan(build(start_date="2026-11-23"),
                          today=date(2026, 11, 16), db_path=self.path)


class LinkingTests(StoreTestCase):
    def test_runs_logged_before_the_plan_get_linked(self):
        # Look up what the plan will contain, log matching runs first.
        plan = build()
        monday = plan[0]["workouts"][0]
        wed = plan[0]["workouts"][2]
        db.add_run_log(monday["date"], monday["workout_type"], 3.0, 2000,
                       db_path=self.path)
        db.add_run_log(wed["date"], "tempo", 3.0, 2000,       # different kind
                       db_path=self.path)
        ps.apply_plan(plan, today=date(2026, 11, 16), db_path=self.path)

        logs = {l["date"]: l for l in db.get_run_logs(db_path=self.path)}
        planned_monday = self.by_date(monday["date"])[0]
        self.assertEqual(logs[monday["date"]]["workout_id"],
                         planned_monday["id"])
        # A different kind of run still counts as that day's run.
        self.assertEqual(logs[wed["date"]]["workout_id"],
                         self.by_date(wed["date"])[0]["id"])

    def test_link_function_returns_count_and_is_repeatable(self):
        plan = build()
        day = plan[0]["workouts"][0]
        ps.apply_plan(plan, today=date(2026, 11, 16), db_path=self.path)
        db.add_run_log(day["date"], day["workout_type"], 3.0, 2000,
                       db_path=self.path)
        self.assertEqual(ps.link_logs_to_workouts(self.path), 1)
        self.assertEqual(ps.link_logs_to_workouts(self.path), 0)

    def test_two_logs_cannot_claim_the_same_workout(self):
        plan = build()
        day = plan[0]["workouts"][0]
        ps.apply_plan(plan, today=date(2026, 11, 16), db_path=self.path)
        for _ in range(2):
            db.add_run_log(day["date"], day["workout_type"], 3.0, 2000,
                           db_path=self.path)
        ps.link_logs_to_workouts(self.path)
        linked = [l for l in db.get_run_logs(db_path=self.path)
                  if l["workout_id"] is not None]
        self.assertEqual(len(linked), 1)


class EditingTests(StoreTestCase):
    def setUp(self):
        super().setUp()
        ps.apply_plan(build(), today=date(2026, 11, 16), db_path=self.path)
        self.tue = self.by_date("2026-11-17")[0]     # cross-training
        self.wed = self.by_date("2026-11-18")[0]     # easy run

    def test_edit_workout_flags_it_as_edited(self):
        ps.edit_workout(self.wed["id"], {
            "workout_type": "tempo", "distance_miles": 4.0,
            "target_pace_secs": 640, "description": "Tempo"},
            db_path=self.path)
        saved = self.by_date("2026-11-18")[0]
        self.assertEqual(saved["workout_type"], "tempo")
        self.assertEqual(saved["is_edited"], 1)
        self.assertEqual(saved["date"], "2026-11-18")      # date unchanged

    def test_edit_missing_workout_raises(self):
        with self.assertRaises(ValueError):
            ps.edit_workout(99999, {"workout_type": "easy",
                                    "distance_miles": 1, "target_pace_secs":
                                    None, "description": "x"},
                            db_path=self.path)

    def test_make_rest_day(self):
        ps.make_rest_day(self.wed["id"], db_path=self.path)
        saved = self.by_date("2026-11-18")[0]
        self.assertEqual(saved["workout_type"], "rest")
        self.assertIsNone(saved["distance_miles"])
        self.assertEqual(saved["is_edited"], 1)
        self.assertEqual(len(self.by_date("2026-11-18")), 1)

    def test_swap_exchanges_contents_but_not_dates(self):
        ps.swap_workouts(self.tue["id"], self.wed["id"], db_path=self.path)
        new_tue = self.by_date("2026-11-17")[0]
        new_wed = self.by_date("2026-11-18")[0]
        self.assertEqual(new_tue["workout_type"], self.wed["workout_type"])
        self.assertEqual(new_tue["distance_miles"], self.wed["distance_miles"])
        self.assertEqual(new_wed["workout_type"], self.tue["workout_type"])
        self.assertEqual((new_tue["is_edited"], new_wed["is_edited"]), (1, 1))
        self.assertEqual(len(self.workouts()), 23 * 7)

    def test_swapped_days_survive_regeneration(self):
        ps.swap_workouts(self.tue["id"], self.wed["id"], db_path=self.path)
        ps.apply_plan(build(peak_miles=32), today=date(2026, 11, 16),
                      db_path=self.path)
        self.assertEqual(self.by_date("2026-11-17")[0]["workout_type"],
                         self.wed["workout_type"])

    def test_completed_workouts_cannot_be_moved_or_removed(self):
        db.add_run_log("2026-11-18", self.wed["workout_type"], 3.0, 2000,
                       workout_id=self.wed["id"], db_path=self.path)
        with self.assertRaises(ValueError):
            ps.swap_workouts(self.tue["id"], self.wed["id"],
                             db_path=self.path)
        with self.assertRaises(ValueError):
            ps.make_rest_day(self.wed["id"], db_path=self.path)
        # Nothing changed.
        self.assertEqual(self.by_date("2026-11-18")[0]["is_edited"], 0)


class GenerateAndApplyTests(StoreTestCase):
    def test_needs_a_profile_and_a_best_time(self):
        with self.assertRaises(ValueError):
            ps.generate_and_apply(db_path=self.path)           # no profile
        db.save_profile("SLC Half", RACE, 7200, START, db_path=self.path)
        with self.assertRaises(ValueError):
            ps.generate_and_apply(db_path=self.path)           # no results
        self.assertFalse(ps.plan_exists(self.path))

    def test_builds_and_saves_from_profile_and_results(self):
        db.save_profile("SLC Half", RACE, 7200, START, db_path=self.path)
        db.add_best_time("Marathon", MARATHON, 18000, "2026-10-18",
                         db_path=self.path)
        weeks = ps.generate_and_apply(today=date(2026, 11, 16),
                                      db_path=self.path)
        self.assertEqual(weeks, 23)
        self.assertEqual(len(self.workouts()), 23 * 7)
        self.assertAlmostEqual(db.get_profile(self.path)["vdot"], 28.7,
                               delta=0.3)

    def test_plan_options_are_passed_through(self):
        db.save_profile("SLC Half", RACE, 7200, START, db_path=self.path)
        db.add_best_time("Marathon", MARATHON, 18000, "2026-10-18",
                         db_path=self.path)
        ps.generate_and_apply(today=date(2026, 11, 16), db_path=self.path,
                              peak_miles=34)
        self.assertEqual(db.get_plan_weeks(self.path)[19]["target_miles"],
                         34.0)


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------------------
# Weekly setup
# ---------------------------------------------------------------------------
class WeeklySetupTests(StoreTestCase):
    TODAY = date(2026, 11, 16)

    def setUp(self):
        super().setUp()
        db.save_profile("SLC Half", RACE, 7200, START, db_path=self.path)
        db.add_best_time("Marathon", MARATHON, 18000, "2026-10-18",
                         db_path=self.path)
        ps.generate_and_apply(today=self.TODAY, db_path=self.path)

    def long_day_of(self, week_number):
        start = date.fromisoformat(START) + timedelta(days=7 * (week_number - 1))
        for offset in range(7):
            iso = (start + timedelta(days=offset)).isoformat()
            if any(w["workout_type"] == "long" for w in self.by_date(iso)):
                return offset

    def test_first_generation_remembers_the_fitness_behind_the_plan(self):
        self.assertAlmostEqual(db.get_profile(self.path)["plan_vdot"], 28.7,
                               delta=0.3)

    def test_apply_moves_the_long_run_and_remembers_the_choice(self):
        result = ps.apply_week_setup(5, 6, None, today=self.TODAY,
                                     db_path=self.path)
        self.assertEqual(result["weeks_changed"], [5])
        self.assertEqual(self.long_day_of(5), 6)
        self.assertEqual(self.long_day_of(4), 5)             # others untouched
        self.assertEqual(db.get_week_setups(self.path),
                         {5: {"long_day": 6, "run_days": None}})
        self.assertEqual(db.get_plan_weeks(self.path)[4]["long_run_day"], 6)

    def test_still_one_workout_per_day_after_a_change(self):
        ps.apply_week_setup(5, 6, 6, today=self.TODAY, db_path=self.path)
        dates = [w["date"] for w in self.workouts()]
        self.assertEqual(len(dates), 23 * 7)
        self.assertEqual(len(set(dates)), 23 * 7)

    def test_choice_survives_rebuilding_the_plan(self):
        ps.apply_week_setup(5, 6, None, today=self.TODAY, db_path=self.path)
        ps.generate_and_apply(today=self.TODAY, db_path=self.path)
        self.assertEqual(self.long_day_of(5), 6)

    def paces_by_type(self):
        """{workout type: set of target paces} across the whole plan."""
        found = {}
        for w in self.workouts():
            if w["target_pace_secs"] is not None:
                found.setdefault(w["workout_type"], set()).add(
                    w["target_pace_secs"])
        return found

    def test_paces_do_not_change_when_a_week_is_rearranged(self):
        before = self.paces_by_type()
        # A much faster result arrives, but nobody has rebuilt the plan.
        db.add_best_time("10K", fitness.DISTANCES["10K"], 2700, "2026-11-10",
                         db_path=self.path)
        db.update_vdot(48.0, self.path)       # what the Best Times tab does
        ps.apply_week_setup(10, 6, None, today=self.TODAY, db_path=self.path)
        self.assertEqual(self.paces_by_type(), before)
        # ...but rebuilding on purpose DOES use the new fitness.
        ps.generate_and_apply(today=self.TODAY, db_path=self.path)
        self.assertNotEqual(self.paces_by_type(), before)

    def test_plans_saved_before_plan_vdot_existed_still_work(self):
        with db.connect(self.path) as conn:
            conn.execute("UPDATE profile SET plan_vdot = NULL")
        ps.apply_week_setup(5, 6, None, today=self.TODAY, db_path=self.path)
        self.assertEqual(self.long_day_of(5), 6)

    def test_apply_to_later_weeks_skips_race_week(self):
        result = ps.apply_week_setup(20, 6, None, apply_to_later=True,
                                     today=self.TODAY, db_path=self.path)
        self.assertEqual(result["weeks_changed"], [20, 21, 22])
        self.assertNotIn(23, db.get_week_setups(self.path))
        self.assertEqual(self.by_date(RACE)[0]["workout_type"], "race")

    def test_later_week_that_cannot_take_it_is_skipped_not_fatal(self):
        # Week 6's Sunday is a day the runner edited, so no long run can go
        # there; the change still applies everywhere else.
        sunday = self.by_date("2026-12-27")[0]
        ps.edit_workout(sunday["id"], {
            "workout_type": "cross", "distance_miles": None,
            "target_pace_secs": None, "description": "Bike"},
            db_path=self.path)
        result = ps.apply_week_setup(5, 6, None, apply_to_later=True,
                                     today=self.TODAY, db_path=self.path)
        self.assertEqual([n for n, _ in result["weeks_skipped"]], [6])
        self.assertIn(5, result["weeks_changed"])
        self.assertIn(7, result["weeks_changed"])

    def test_race_week_cannot_be_changed(self):
        with self.assertRaises(ValueError):
            ps.apply_week_setup(23, 2, None, today=self.TODAY,
                                db_path=self.path)

    def test_cannot_put_the_long_run_on_a_day_that_has_passed(self):
        today = date(2026, 11, 19)                 # Thursday of week 1
        with self.assertRaises(ValueError) as caught:
            ps.apply_week_setup(1, 2, None, today=today, db_path=self.path)
        self.assertIn("already passed", str(caught.exception))
        # ...but a day from today onward is fine.
        ps.apply_week_setup(1, 6, None, today=today, db_path=self.path)

    def test_cannot_change_a_week_that_is_over(self):
        with self.assertRaises(ValueError):
            ps.apply_week_setup(1, 6, None, today=date(2026, 12, 1),
                                db_path=self.path)

    def test_cannot_put_the_long_run_on_an_edited_or_completed_day(self):
        edited = self.by_date("2026-12-20")[0]          # Sunday of week 5
        ps.edit_workout(edited["id"], {
            "workout_type": "cross", "distance_miles": None,
            "target_pace_secs": None, "description": "Bike"},
            db_path=self.path)
        with self.assertRaises(ValueError):
            ps.apply_week_setup(5, 6, None, today=self.TODAY,
                                db_path=self.path)

    def test_bad_choices_are_rejected_and_nothing_is_saved(self):
        for args in [(5, 9, None), (5, 2, 7), (99, 2, None)]:
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    ps.apply_week_setup(*args, today=self.TODAY,
                                        db_path=self.path)
        self.assertEqual(db.get_week_setups(self.path), {})

    def test_back_to_back_long_runs_are_refused_without_saving(self):
        ps.apply_week_setup(9, 6, None, today=self.TODAY, db_path=self.path)
        before = [(w["date"], w["workout_type"]) for w in self.workouts()]
        with self.assertRaises(ValueError) as caught:
            ps.apply_week_setup(10, 0, None, today=self.TODAY,
                                db_path=self.path)
        self.assertIn("back-to-back", str(caught.exception))
        self.assertEqual(db.get_week_setups(self.path),
                         {9: {"long_day": 6, "run_days": None}})
        self.assertEqual(before, [(w["date"], w["workout_type"])
                                  for w in self.workouts()])

    def test_edited_days_survive_a_weekly_change(self):
        wed = self.by_date("2026-12-16")[0]              # week 5
        ps.edit_workout(wed["id"], {
            "workout_type": "easy", "distance_miles": 9.9,
            "target_pace_secs": 700, "description": "Mine"},
            db_path=self.path)
        ps.apply_week_setup(5, 6, None, today=self.TODAY, db_path=self.path)
        kept = self.by_date("2026-12-16")
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0]["distance_miles"], 9.9)

    def test_preview_changes_nothing(self):
        before = [(w["id"], w["workout_type"]) for w in self.workouts()]
        preview = ps.preview_week_setup(5, 6, None, today=self.TODAY,
                                        db_path=self.path)
        self.assertEqual(len(preview), 7)
        self.assertEqual(preview[6]["workout_type"], "long")
        self.assertEqual(before, [(w["id"], w["workout_type"])
                                  for w in self.workouts()])
        self.assertEqual(db.get_week_setups(self.path), {})

    def test_preview_marks_kept_days(self):
        wed = self.by_date("2026-12-16")[0]
        ps.edit_workout(wed["id"], {
            "workout_type": "easy", "distance_miles": 9.9,
            "target_pace_secs": 700, "description": "Mine"},
            db_path=self.path)
        preview = ps.preview_week_setup(5, 6, None, today=self.TODAY,
                                        db_path=self.path)
        kept = [d for d in preview if d["kept"]]
        self.assertEqual([d["date"] for d in kept], ["2026-12-16"])
        self.assertEqual(kept[0]["distance_miles"], 9.9)

    def test_preview_raises_for_a_disallowed_setup(self):
        with self.assertRaises(ValueError):
            ps.preview_week_setup(23, 2, None, today=self.TODAY,
                                  db_path=self.path)


class PlanVdotTests(StoreTestCase):
    def test_save_profile_keeps_plan_vdot(self):
        db.save_profile("A", RACE, 7200, START, db_path=self.path)
        db.set_plan_vdot(31.5, self.path)
        db.save_profile("B", RACE, 7000, START, db_path=self.path)
        self.assertEqual(db.get_profile(self.path)["plan_vdot"], 31.5)
        self.assertEqual(db.get_profile(self.path)["race_name"], "B")
