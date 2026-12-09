"""
Tests for plan_generator.py.

The first group checks YOUR plan (Nov 16, 2026 -> Apr 24, 2027, goal 2:00).
The last group is a stress test: it builds over a thousand different plans
(different mileage, race lengths, long run days, run days) and checks that the
basic safety rules hold for every one.

Run from the project folder with:   python -m unittest tests.test_plan_generator -v
"""

import os
import tempfile
import unittest
from datetime import date, timedelta

import db
import fitness
import plan_generator as pg

START = "2026-11-16"
RACE = "2027-04-24"
GOAL = 7200
VDOT = fitness.vdot_from_performance(5 * 3600, fitness.DISTANCES["Marathon"])


def default_plan(**overrides):
    kwargs = dict(start_date=START, race_date=RACE, vdot=VDOT,
                  goal_seconds=GOAL)
    kwargs.update(overrides)
    return pg.generate_plan(**kwargs)


def all_workouts(plan):
    return [w for week in plan for w in week["workouts"]]


def of_type(week, *types):
    return [w for w in week["workouts"] if w["workout_type"] in types]


def longest_run(week):
    return max(w["distance_miles"] for w in of_type(week, "long", "race"))


class StructureTests(unittest.TestCase):
    def setUp(self):
        self.plan = default_plan()

    def test_23_weeks_starting_on_the_right_monday(self):
        self.assertEqual(len(self.plan), 23)
        self.assertEqual(self.plan[0]["start_date"], START)
        self.assertEqual(date.fromisoformat(START).weekday(), 0)

    def test_every_week_has_seven_consecutive_days(self):
        expected = date.fromisoformat(START)
        for week in self.plan:
            self.assertEqual(len(week["workouts"]), 7)
            for workout in week["workouts"]:
                self.assertEqual(workout["date"], expected.isoformat())
                expected += timedelta(days=1)

    def test_phase_lengths_are_3_8_8_2_2(self):
        counts = {}
        for week in self.plan:
            counts[week["phase"]] = counts.get(week["phase"], 0) + 1
        self.assertEqual(counts, {"recovery": 3, "base": 8, "build": 8,
                                  "peak": 2, "taper": 2})

    def test_phases_are_in_order(self):
        order = ["recovery", "base", "build", "peak", "taper"]
        indexes = [order.index(w["phase"]) for w in self.plan]
        self.assertEqual(indexes, sorted(indexes))

    def test_race_is_on_race_day_in_the_last_week(self):
        race = [w for w in all_workouts(self.plan)
                if w["workout_type"] == "race"]
        self.assertEqual(len(race), 1)
        self.assertEqual(race[0]["date"], RACE)
        self.assertEqual(race[0]["distance_miles"], 13.1)
        self.assertIn(RACE, [w["date"] for w in self.plan[-1]["workouts"]])
        self.assertEqual(
            race[0]["target_pace_secs"],
            int(round(GOAL / fitness.HALF_MARATHON_MILES)))   # 9:09/mile

    def test_day_after_race_is_rest(self):
        last = self.plan[-1]["workouts"]
        self.assertEqual(last[-1]["workout_type"], "rest")      # Sunday

    def test_rejects_bad_inputs(self):
        with self.assertRaises(ValueError):                     # not a Monday
            default_plan(start_date="2026-11-17")
        with self.assertRaises(ValueError):                     # race too soon
            default_plan(race_date="2027-01-09")
        with self.assertRaises(ValueError):                     # race < start
            default_plan(race_date="2026-11-01")
        with self.assertRaises(ValueError):                     # peak < start
            default_plan(peak_miles=10)
        with self.assertRaises(ValueError):
            default_plan(run_days=7)

    def test_accepts_date_objects(self):
        plan = default_plan(start_date=date(2026, 11, 16),
                            race_date=date(2027, 4, 24))
        self.assertEqual(len(plan), 23)


class MileageTests(unittest.TestCase):
    def setUp(self):
        self.plan = default_plan()
        self.miles = [w["target_miles"] for w in self.plan]

    def test_starts_at_12_and_peaks_at_38_in_week_20(self):
        self.assertEqual(self.miles[0], 12.0)
        self.assertEqual(self.miles[19], 38.0)
        self.assertEqual(max(self.miles), 38.0)

    def test_loading_weeks_never_jump_more_than_10_percent(self):
        previous = None
        for week in self.plan[:20]:           # weeks 1-20
            if week["is_cutback"]:
                continue
            if previous is not None:
                # +0.5 allows for rounding to half miles.
                self.assertLessEqual(week["target_miles"],
                                     previous * 1.10 + 0.5,
                                     f"week {week['week_number']}")
            previous = week["target_miles"]

    def test_cutback_weeks_are_4_8_12_16_and_clearly_lighter(self):
        cutbacks = [w["week_number"] for w in self.plan if w["is_cutback"]]
        self.assertEqual(cutbacks, [4, 8, 12, 16])
        for number in cutbacks:
            self.assertLessEqual(self.miles[number - 1],
                                 self.miles[number - 2] * 0.85)

    def test_taper_reduces_volume(self):
        self.assertLess(self.miles[20], self.miles[19])    # week 21 < peak
        self.assertLess(self.miles[21], self.miles[20])    # week 22 < week 21
        self.assertLess(self.miles[22], self.miles[21])    # race week lightest

    def test_weekly_target_matches_sum_of_planned_miles(self):
        for week in self.plan:
            self.assertAlmostEqual(week["target_miles"],
                                   pg.total_run_miles(week["workouts"]),
                                   places=6)

    def test_run_days_field_matches_the_workouts(self):
        for week in self.plan:
            running = len(of_type(week, *pg.RUN_TYPES))
            self.assertEqual(week["run_days"], running)
            self.assertIn(running, (4, 5, 6))


class LongRunTests(unittest.TestCase):
    def setUp(self):
        self.plan = default_plan()

    def test_long_run_on_saturday_in_normal_weeks(self):
        for week in self.plan[:-1]:
            saturday = week["workouts"][5]
            self.assertEqual(saturday["workout_type"], "long")

    def test_long_run_is_never_over_the_cap(self):
        for week in self.plan[:-1]:
            self.assertLessEqual(longest_run(week), pg.LONG_RUN_CAP)

    def test_peaks_at_12_miles_in_week_20_three_weeks_out(self):
        self.assertEqual(longest_run(self.plan[19]), 12.0)
        self.assertEqual(max(longest_run(w) for w in self.plan[:-1]), 12.0)

    def test_long_run_grows_gradually(self):
        previous = None
        for week in self.plan[:20]:
            if week["is_cutback"]:
                continue
            if previous is not None:
                self.assertLessEqual(longest_run(week) - previous, 2.0,
                                     f"week {week['week_number']}")
            previous = longest_run(week)

    def test_long_run_is_the_longest_run_of_every_normal_week(self):
        for week in self.plan[:-1]:
            long_miles = of_type(week, "long")[0]["distance_miles"]
            for workout in of_type(week, *pg.RUN_TYPES):
                self.assertLessEqual(workout["distance_miles"], long_miles)

    def test_long_runs_over_75_minutes_get_a_fueling_note(self):
        for week in self.plan[:-1]:
            long_run = of_type(week, "long")[0]
            minutes = long_run["distance_miles"] * long_run[
                "target_pace_secs"] / 60
            self.assertEqual("fueling" in long_run["description"],
                             minutes >= 75, f"week {week['week_number']}")


class QualitySessionTests(unittest.TestCase):
    def setUp(self):
        self.plan = default_plan()

    def count(self, week_number, kind):
        return len(of_type(self.plan[week_number - 1], kind))

    def test_no_hard_sessions_in_weeks_1_to_7(self):
        for number in range(1, 8):
            self.assertEqual(self.count(number, "tempo"), 0)
            self.assertEqual(self.count(number, "intervals"), 0)

    def test_one_tempo_a_week_in_weeks_8_to_11(self):
        for number in range(8, 12):
            self.assertEqual(self.count(number, "tempo"), 1)
            self.assertEqual(self.count(number, "intervals"), 0)

    def test_tempo_plus_intervals_in_build_and_peak(self):
        for number in range(12, 22):
            self.assertEqual(self.count(number, "tempo"), 1, number)
            self.assertEqual(self.count(number, "intervals"), 1, number)

    def test_downhill_repeats_only_on_weeks_15_17_19(self):
        for number in range(1, 24):
            intervals = of_type(self.plan[number - 1], "intervals")
            downhill = [w for w in intervals if "Downhill" in w["description"]]
            self.assertEqual(len(downhill), 1 if number in (15, 17, 19) else 0,
                             f"week {number}")

    def test_taper_week_has_one_light_tempo_no_intervals(self):
        self.assertEqual(self.count(22, "tempo"), 1)
        self.assertEqual(self.count(22, "intervals"), 0)

    def test_paces_come_from_fitness(self):
        paces = fitness.training_paces(VDOT)
        week = self.plan[19]
        self.assertEqual(of_type(week, "tempo")[0]["target_pace_secs"],
                         int(round(paces["tempo"])))
        self.assertEqual(of_type(week, "intervals")[0]["target_pace_secs"],
                         int(round(paces["interval"])))
        self.assertEqual(of_type(week, "long")[0]["target_pace_secs"],
                         int(round(paces["easy"])))

    def test_faster_fitness_gives_faster_paces(self):
        faster = default_plan(vdot=VDOT + 5)
        slow_pace = of_type(self.plan[19], "tempo")[0]["target_pace_secs"]
        fast_pace = of_type(faster[19], "tempo")[0]["target_pace_secs"]
        self.assertLess(fast_pace, slow_pace)

    def test_tempo_block_never_exceeds_40_minutes(self):
        paces = fitness.training_paces(VDOT + 15)       # fast runner
        for weekly in (30, 50, 80):
            total, workout = pg._tempo_session(weekly, 1.0, paces, "build")
            tempo_minutes = (total - 2.0) * paces["tempo"] / 60
            self.assertLessEqual(tempo_minutes, pg.MAX_TEMPO_MINUTES)


class DayLayoutTests(unittest.TestCase):
    def test_no_back_to_back_hard_days_across_the_whole_plan(self):
        workouts = all_workouts(default_plan())
        for today, tomorrow in zip(workouts, workouts[1:]):
            both_hard = (today["workout_type"] in pg.HARD_TYPES
                         and tomorrow["workout_type"] in pg.HARD_TYPES)
            self.assertFalse(both_hard, today["date"])

    def test_day_before_long_run_or_race_is_easy_or_rest(self):
        workouts = all_workouts(default_plan())
        for today, tomorrow in zip(workouts, workouts[1:]):
            if tomorrow["workout_type"] in ("long", "race"):
                self.assertNotIn(today["workout_type"], ("tempo", "intervals"))

    def test_day_after_long_run_is_rest(self):
        for week in default_plan()[:-2]:
            self.assertEqual(week["workouts"][6]["workout_type"], "rest")

    def test_layout_week_for_every_option(self):
        for run_days in (4, 5, 6):
            for long_day in range(7):
                roles = pg.layout_week(run_days, long_day)
                self.assertEqual(sorted(roles), list(range(7)))
                self.assertEqual(roles[long_day], "long")
                self.assertEqual(roles[(long_day + 1) % 7], "rest")
                running = [r for r in roles.values()
                           if r in ("long", "easy", "quality1", "quality2")]
                self.assertEqual(len(running), run_days)

    def test_layout_week_rejects_bad_values(self):
        with self.assertRaises(ValueError):
            pg.layout_week(3, 5)
        with self.assertRaises(ValueError):
            pg.layout_week(5, 7)

    def test_sunday_long_run_option(self):
        plan = default_plan(long_day=6)
        for week in plan[:-1]:
            self.assertEqual(week["workouts"][6]["workout_type"], "long")

    def test_asking_for_run_days(self):
        for forced in (4, 5, 6):
            plan = default_plan(run_days=forced)
            for week in plan[:-1]:
                if forced < 6 or week["target_miles"] >= 30:
                    self.assertEqual(week["run_days"], forced)
                else:
                    # Very light weeks can't fit 6 runs, so they use fewer.
                    self.assertTrue(4 <= week["run_days"] <= 6)


class DatabaseFitTests(unittest.TestCase):
    """The generated plan must fit the database tables."""

    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        db.init_db(self.path)

    def tearDown(self):
        os.remove(self.path)

    def test_plan_saves_into_database(self):
        for week in default_plan():
            week_id = db.add_plan_week(
                week["week_number"], week["start_date"], week["phase"],
                week["target_miles"], week["long_run_day"], week["run_days"],
                db_path=self.path)
            for w in week["workouts"]:
                db.add_workout(
                    week_id, w["date"], w["workout_type"],
                    w["distance_miles"], w["target_pace_secs"],
                    w["description"], db_path=self.path)
        self.assertEqual(len(db.get_plan_weeks(self.path)), 23)
        self.assertEqual(len(db.get_workouts(db_path=self.path)), 23 * 7)


class StressTests(unittest.TestCase):
    """Build 1,000+ plans and check the safety rules on every one."""

    def test_rules_hold_for_many_plan_variations(self):
        start = date(2026, 11, 16)
        problems = []
        built = 0
        for start_miles in (8, 12, 16, 20):
            for peak in (26, 38, 48):
                if peak <= start_miles:
                    continue
                for weeks in (12, 17, 23, 30):
                    race = start + timedelta(days=7 * (weeks - 1) + 5)
                    for long_day in range(7):
                        for run_days in (None, 4, 5, 6):
                            label = (start_miles, peak, weeks, long_day,
                                     run_days)
                            try:
                                plan = pg.generate_plan(
                                    start, race, VDOT, GOAL,
                                    start_miles=start_miles, peak_miles=peak,
                                    long_day=long_day, run_days=run_days)
                            except ValueError as error:
                                problems.append((label, "raised", str(error)))
                                continue
                            built += 1
                            problems.extend(self.check(plan, label))
        self.assertGreater(built, 1000)
        self.assertEqual(problems[:5], [], f"{len(problems)} problems")

    def check(self, plan, label):
        problems = []
        flat = all_workouts(plan)
        for today, tomorrow in zip(flat, flat[1:]):
            if (today["workout_type"] in pg.HARD_TYPES
                    and tomorrow["workout_type"] in pg.HARD_TYPES):
                problems.append((label, "back-to-back hard", today["date"]))
            if (tomorrow["workout_type"] in ("long", "race")
                    and today["workout_type"] in ("tempo", "intervals")):
                problems.append((label, "hard before long", today["date"]))
        for week in plan:
            if len(week["workouts"]) != 7:
                problems.append((label, "not 7 days", week["week_number"]))
            total = pg.total_run_miles(week["workouts"])
            if abs(total - week["target_miles"]) > 1e-6:
                problems.append((label, "sum != target", week["week_number"]))
            if week is plan[-1]:
                continue
            long_miles = longest_run(week)
            for w in of_type(week, *pg.RUN_TYPES):
                if w["distance_miles"] > long_miles + 1e-9:
                    problems.append((label, "run longer than long run",
                                     week["week_number"]))
                if w["distance_miles"] < 1.0:
                    problems.append((label, "run under 1 mile",
                                     week["week_number"]))
        return problems


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------------------
# Weekly setup: per-week overrides and the week-boundary fix
# ---------------------------------------------------------------------------
class WeekOverrideTests(unittest.TestCase):
    def test_override_moves_the_long_run_for_that_week_only(self):
        plan = default_plan(week_overrides={5: {"long_day": 6,
                                                "run_days": None}})
        self.assertEqual(plan[4]["workouts"][6]["workout_type"], "long")
        self.assertEqual(plan[4]["long_run_day"], 6)
        for number in (4, 6):               # neighbours keep Saturday
            self.assertEqual(plan[number - 1]["workouts"][5]["workout_type"],
                             "long")

    def test_override_run_days(self):
        plan = default_plan(week_overrides={14: {"long_day": 5,
                                                 "run_days": 6}})
        self.assertEqual(plan[13]["run_days"], 6)
        self.assertEqual(len(of_type(plan[13], *pg.RUN_TYPES)), 6)
        self.assertEqual(plan[12]["run_days"], 5)          # neighbour unchanged

    def test_override_beats_the_global_long_day(self):
        plan = default_plan(long_day=6,
                            week_overrides={3: {"long_day": 2,
                                                "run_days": None}})
        self.assertEqual(plan[2]["workouts"][2]["workout_type"], "long")
        self.assertEqual(plan[3]["workouts"][6]["workout_type"], "long")

    def test_race_week_ignores_overrides(self):
        plain = default_plan()
        changed = default_plan(week_overrides={23: {"long_day": 1,
                                                    "run_days": 6}})
        self.assertEqual(plain[-1]["workouts"], changed[-1]["workouts"])

    def test_bad_overrides_are_rejected(self):
        with self.assertRaises(ValueError):
            default_plan(week_overrides={3: {"long_day": 9, "run_days": None}})
        with self.assertRaises(ValueError):
            default_plan(week_overrides={3: {"long_day": 5, "run_days": 7}})

    def test_overrides_never_change_weekly_miles_or_paces(self):
        base = default_plan()
        moved = default_plan(week_overrides={w: {"long_day": 6,
                                                 "run_days": None}
                                             for w in range(5, 12)})
        for a, b in zip(base, moved):
            self.assertEqual(a["target_miles"], b["target_miles"])
        paces = {w["target_pace_secs"] for week in moved
                 for w in of_type(week, "tempo")}
        self.assertEqual(paces, {w["target_pace_secs"] for week in base
                                 for w in of_type(week, "tempo")})


class WeekBoundaryTests(unittest.TestCase):
    def test_sunday_long_then_saturday_week_swaps_monday_tempo_for_easy(self):
        # Week 10 long run on Sunday; week 11 back on Saturday would start
        # with a tempo run on Monday, right after the Sunday long run.
        plan = default_plan(week_overrides={10: {"long_day": 6,
                                                 "run_days": None}})
        sunday = plan[9]["workouts"][6]
        monday = plan[10]["workouts"][0]
        self.assertEqual(sunday["workout_type"], "long")
        self.assertEqual(monday["workout_type"], "easy")
        self.assertIn("Replaces a hard session", monday["description"])
        # Weekly miles are unchanged by the swap.
        self.assertEqual(pg.total_run_miles(plan[10]["workouts"]),
                         plan[10]["target_miles"])

    def test_quality_session_before_a_monday_long_run_is_swapped(self):
        # Week 10 long on Wednesday puts a quality session on Sunday; week 11
        # long on Monday would follow it directly.
        plan = default_plan(week_overrides={
            10: {"long_day": 2, "run_days": None},
            11: {"long_day": 0, "run_days": None}})
        self.assertEqual(plan[10]["workouts"][0]["workout_type"], "long")
        self.assertNotIn(plan[9]["workouts"][6]["workout_type"],
                         ("tempo", "intervals"))

    def test_back_to_back_long_runs_raise_a_clear_error(self):
        with self.assertRaises(ValueError) as caught:
            default_plan(week_overrides={9: {"long_day": 6, "run_days": None},
                                         10: {"long_day": 0,
                                              "run_days": None}})
        self.assertIn("back-to-back", str(caught.exception))

    def test_unchanged_plan_has_no_boundary_swaps(self):
        for week in default_plan():
            for w in week["workouts"]:
                self.assertNotIn("Replaces a hard session", w["description"])


class OverrideStressTests(unittest.TestCase):
    """Random weekly choices must always give a valid plan (or a clear error)."""

    def test_random_weekly_choices(self):
        import random
        rng = random.Random(7)
        problems, built, refused = [], 0, 0
        for trial in range(400):
            overrides = {}
            for week in range(1, 23):
                if rng.random() < 0.6:
                    overrides[week] = {
                        "long_day": rng.randrange(7),
                        "run_days": rng.choice([None, 4, 5, 6])}
            try:
                plan = default_plan(week_overrides=overrides)
            except ValueError as error:
                refused += 1
                if "back-to-back" not in str(error):
                    problems.append(("unexpected error", str(error)))
                continue
            built += 1
            flat = all_workouts(plan)
            for today, tomorrow in zip(flat, flat[1:]):
                if (today["workout_type"] in pg.HARD_TYPES
                        and tomorrow["workout_type"] in pg.HARD_TYPES):
                    problems.append(("back-to-back hard", today["date"]))
                if (tomorrow["workout_type"] in ("long", "race")
                        and today["workout_type"] in ("tempo", "intervals")):
                    problems.append(("hard before long", today["date"]))
            for week in plan:
                total = pg.total_run_miles(week["workouts"])
                if abs(total - week["target_miles"]) > 1e-6:
                    problems.append(("sum != target", week["week_number"]))
                if len(week["workouts"]) != 7:
                    problems.append(("not 7 days", week["week_number"]))
        self.assertEqual(problems[:5], [])
        self.assertGreater(built, 100)
        self.assertGreater(refused, 0)       # Sunday->Monday long runs do occur
