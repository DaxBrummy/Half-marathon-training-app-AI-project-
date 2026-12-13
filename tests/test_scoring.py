"""Tests for scoring.py: the score of a run, the score of a week, the two-week
rule and the 3% pace step. Pure numbers, no database."""

import unittest

import fitness
import scoring


def workout(kind="easy", miles=2.5, pace=600, wid=1, day="2026-11-17",
            description=""):
    return {"id": wid, "date": day, "workout_type": kind,
            "distance_miles": miles, "target_pace_secs": pace,
            "description": description}


def log(miles=2.5, seconds=1500, wid=1, kind="easy", day="2026-11-17",
        temp=None, lid=1):
    return {"id": lid, "workout_id": wid, "date": day, "workout_type": kind,
            "distance_miles": miles, "duration_seconds": seconds,
            "temp_f": temp}


EASY = 600.0          # 10:00 per mile


class RunScoreTests(unittest.TestCase):
    def test_exactly_as_planned_is_100(self):
        result = scoring.run_score(workout(), log(2.5, 1500), EASY)
        self.assertAlmostEqual(result["score"], 100)

    def test_distance_alone_matches_your_examples(self):
        self.assertAlmostEqual(scoring.distance_score(2.75, 2.5), 110)
        self.assertAlmostEqual(scoring.distance_score(2.25, 2.5), 90)

    def test_pace_alone_matches_your_examples(self):
        self.assertAlmostEqual(scoring.pace_score(540, 600), 110)   # 9:00 vs 10:00
        self.assertAlmostEqual(scoring.pace_score(660, 600), 90)    # 11:00 vs 10:00

    def test_the_run_score_is_the_average_of_distance_and_pace(self):
        # 2.75 miles (110) at 9:00 per mile (110): 110
        result = scoring.run_score(workout(), log(2.75, 2.75 * 540), EASY)
        self.assertAlmostEqual(result["score"], 110)
        # 2.25 miles (90) at 9:00 (110): average 100
        result = scoring.run_score(workout(), log(2.25, 2.25 * 540), EASY)
        self.assertAlmostEqual(result["distance"], 90)
        self.assertAlmostEqual(result["pace"], 110)
        self.assertAlmostEqual(result["score"], 100)

    def test_scores_are_held_between_0_and_200(self):
        self.assertEqual(scoring.distance_score(20, 2.5), 200)
        self.assertEqual(scoring.distance_score(0, 2.5), 0)
        self.assertEqual(scoring.pace_score(3000, 600), 0)    # five times slower
        self.assertLess(scoring.pace_score(60, 600), 200)     # pace can't reach 200

    def test_no_pace_in_the_plan_scores_distance_only(self):
        result = scoring.run_score(workout(pace=None), log(2.75, 1500), EASY)
        self.assertIsNone(result["pace"])
        self.assertAlmostEqual(result["score"], 110)

    def test_a_hot_day_is_not_marked_down(self):
        # 10:00 pace planned; ran 10:40 at 85 F (11.5% heat slowdown)
        plain = scoring.run_score(workout(), log(2.5, 2.5 * 640), EASY)
        hot = scoring.run_score(workout(), log(2.5, 2.5 * 640, temp=85), EASY)
        self.assertLess(plain["pace"], 100)
        self.assertGreater(hot["pace"], plain["pace"])

    def test_things_that_cannot_be_scored(self):
        self.assertIsNone(scoring.run_score(None, log(), EASY))
        self.assertIsNone(scoring.run_score(workout("strength", None, None),
                                            log(kind="strength"), EASY))
        self.assertIsNone(scoring.run_score(workout(miles=0), log(), EASY))
        self.assertIsNone(scoring.run_score(workout(), log(kind="cross"), EASY))


class ExpectedPaceTests(unittest.TestCase):
    TEMPO = ("Tempo: 1 mi easy, 3 mi at tempo pace (8:30/mi, comfortably "
             "hard), 1 mi easy.")
    INTERVALS = ("Intervals: 1 mi easy, 6 x 800 m at interval pace (7:40/mi) "
                 "with 400 m easy jog between, 1 mi easy.")

    def test_easy_and_long_use_the_target_as_it_is(self):
        for kind in ("easy", "long", "race"):
            self.assertEqual(scoring.expected_pace(workout(kind), EASY), 600)

    def test_a_tempo_day_mixes_the_tempo_and_easy_pace(self):
        tempo = workout("tempo", 5.0, 510, description=self.TEMPO)
        # 3 miles at 8:30 and 2 miles at 10:00 -> (3*510 + 2*600) / 5 = 546
        self.assertAlmostEqual(scoring.expected_pace(tempo, EASY), 546)

    def test_running_the_whole_tempo_session_as_planned_scores_100(self):
        tempo = workout("tempo", 5.0, 510, description=self.TEMPO)
        planned_seconds = 5.0 * scoring.expected_pace(tempo, EASY)
        result = scoring.run_score(tempo, log(5.0, planned_seconds,
                                              kind="tempo"), EASY)
        self.assertAlmostEqual(result["score"], 100)

    def test_without_the_mix_a_tempo_day_would_look_slow(self):
        tempo = workout("tempo", 5.0, 510, description=self.TEMPO)
        seconds = 5.0 * 546                    # exactly the planned session
        naive = scoring.pace_score(seconds / 5.0, 510)
        self.assertLess(naive, 95)             # what a naive comparison says
        self.assertAlmostEqual(
            scoring.run_score(tempo, log(5.0, seconds, kind="tempo"),
                              EASY)["pace"], 100)

    def test_intervals_count_the_reps_as_the_hard_part(self):
        session = workout("intervals", 5.5, 460, description=self.INTERVALS)
        hard = 6 * 800 / fitness.MILE_METERS
        expected = (hard * 460 + (5.5 - hard) * 600) / 5.5
        self.assertAlmostEqual(scoring.expected_pace(session, EASY), expected)

    def test_unknown_descriptions_and_downhill_repeats_give_no_pace(self):
        edited = workout("tempo", 5.0, 510, description="Do what you like.")
        self.assertIsNone(scoring.expected_pace(edited, EASY))
        downhill = workout("intervals", 4.0, None,
                           description="Downhill repeats: 1 mi easy, 6 x 60-90 sec")
        self.assertIsNone(scoring.expected_pace(downhill, EASY))
        tempo = workout("tempo", 5.0, 510, description=self.TEMPO)
        self.assertIsNone(scoring.expected_pace(tempo, None))


class WeekScoreTests(unittest.TestCase):
    def week(self, workouts, logs, excused=frozenset()):
        return scoring.week_score(workouts, logs,
                                  scoring.EasyPaces(workouts, EASY), excused)

    def plan(self):
        return [workout("easy", 3.0, 600, 1, "2026-11-16"),
                workout("easy", 3.0, 600, 2, "2026-11-18"),
                workout("long", 6.0, 600, 3, "2026-11-21")]

    def test_a_perfect_week_is_100(self):
        logs = [log(3, 1800, 1, day="2026-11-16", lid=1),
                log(3, 1800, 2, day="2026-11-18", lid=2),
                log(6, 3600, 3, kind="long", day="2026-11-21", lid=3)]
        result = self.week(self.plan(), logs)
        self.assertAlmostEqual(result["score"], 100)
        self.assertEqual(result["planned_miles"], 12)

    def test_an_extra_run_makes_up_for_a_missed_run(self):
        logs = [log(3, 1800, 1, day="2026-11-16", lid=1),
                log(6, 3600, 3, kind="long", day="2026-11-21", lid=3),
                # not part of the plan at all (workout_id None)
                log(3, 1800, None, day="2026-11-19", lid=4)]
        result = self.week(self.plan(), logs)
        self.assertAlmostEqual(result["distance"], 100)     # 12 of 12 miles

    def test_a_missed_run_without_a_make_up_lowers_the_week(self):
        logs = [log(3, 1800, 1, day="2026-11-16", lid=1),
                log(6, 3600, 3, kind="long", day="2026-11-21", lid=3)]
        result = self.week(self.plan(), logs)
        self.assertAlmostEqual(result["distance"], 75)       # 9 of 12 miles
        self.assertAlmostEqual(result["pace"], 100)
        self.assertAlmostEqual(result["score"], 87.5)

    def test_pace_is_the_average_of_the_paces_over_the_average_planned(self):
        # all three runs 5% faster than planned
        logs = [log(3, 3 * 570, 1, day="2026-11-16", lid=1),
                log(3, 3 * 570, 2, day="2026-11-18", lid=2),
                log(6, 6 * 570, 3, kind="long", day="2026-11-21", lid=3)]
        result = self.week(self.plan(), logs)
        self.assertAlmostEqual(result["pace"], 105)

    def test_a_week_with_nothing_logged_scores_zero(self):
        result = self.week(self.plan(), [])
        self.assertEqual(result["score"], 0)
        self.assertIsNone(result["pace"])

    def test_days_marked_as_time_off_are_left_out_of_the_plan(self):
        logs = [log(3, 1800, 1, day="2026-11-16", lid=1),
                log(6, 3600, 3, kind="long", day="2026-11-21", lid=3)]
        result = self.week(self.plan(), logs, excused={"2026-11-18"})
        self.assertEqual(result["planned_miles"], 9)
        self.assertAlmostEqual(result["score"], 100)

    def test_a_week_without_planned_running_has_no_score(self):
        rest = [workout("rest", None, None, 1), workout("strength", None, None, 2)]
        self.assertIsNone(self.week(rest, []))

    def test_rides_do_not_count_as_running_miles(self):
        logs = [log(3, 1800, 1, day="2026-11-16", lid=1),
                log(20, 3600, None, kind="cross", day="2026-11-19", lid=2)]
        self.assertAlmostEqual(self.week(self.plan(), logs)["actual_miles"], 3)

    def test_week_scores_groups_by_monday(self):
        workouts = self.plan() + [workout("easy", 3.0, 600, 9, "2026-11-23")]
        logs = [log(3, 1800, 9, day="2026-11-23", lid=9)]
        scores = scoring.week_scores(workouts, logs, EASY)
        self.assertEqual(sorted(scores), ["2026-11-16", "2026-11-23"])
        self.assertAlmostEqual(scores["2026-11-23"]["score"], 100)
        self.assertEqual(scores["2026-11-16"]["score"], 0)


class EasyPacesTests(unittest.TestCase):
    def test_a_week_keeps_the_easy_pace_it_was_planned_with(self):
        old = workout("easy", 3, 600, 1, "2026-11-16")
        new = workout("easy", 3, 582, 2, "2026-11-23")
        paces = scoring.EasyPaces([old, new], 500)
        self.assertEqual(paces.for_day("2026-11-18"), 600)
        self.assertEqual(paces.for_day("2026-11-25"), 582)
        self.assertEqual(paces.for_day("2026-12-02"), 500)      # no data: fallback


class ReadingScoresTests(unittest.TestCase):
    def test_show_rounds_to_a_whole_number(self):
        self.assertEqual(scoring.show(109.6), "110")
        self.assertEqual(scoring.show(87.5), "88")

    def test_bands(self):
        self.assertEqual(scoring.band(74.9), "low")
        self.assertEqual(scoring.band(75), "range")
        self.assertEqual(scoring.band(150), "range")
        self.assertEqual(scoring.band(150.1), "high")


def week(score, distance=None, pace=None):
    return {"score": score, "distance": distance if distance is not None
            else score, "pace": pace}


class StreakTests(unittest.TestCase):
    def test_nothing_happens_inside_75_to_130(self):
        for a, b in ((100, 100), (130, 130), (75, 75), (60, 90), (150, 110)):
            self.assertIsNone(scoring.streak(week(a), week(b)), (a, b))

    def test_two_high_weeks_with_faster_pace_speed_up_the_paces(self):
        result = scoring.streak(week(135, 130, 140), week(140, 130, 150))
        self.assertEqual(result["action"], "faster")
        self.assertAlmostEqual(result["average"], 137.5)

    def test_it_is_the_average_of_the_two_weeks(self):
        # a slack week and then a big week does not trigger
        self.assertIsNone(scoring.streak(week(70), week(160)))
        # 150 then 112 averages 131: over the line even though one week is fine
        self.assertEqual(scoring.streak(week(150, 150, 150),
                                        week(112, 112, 112))["action"], "faster")

    def test_high_only_because_of_extra_miles_does_not_change_paces(self):
        result = scoring.streak(week(135, 170, 100), week(140, 180, 100))
        self.assertEqual(result["action"], "miles_only")

    def test_a_pace_barely_over_100_is_not_a_reason_to_speed_up(self):
        # 3% steps only make sense when the pace score is clearly off 100
        self.assertEqual(scoring.streak(week(135, 170, 101), week(135, 170, 101))
                         ["action"], "miles_only")
        self.assertEqual(scoring.streak(week(135, 170, 103), week(135, 170, 103))
                         ["action"], "faster")

    def test_a_pace_barely_under_100_does_not_slow_the_paces(self):
        self.assertEqual(scoring.streak(week(60, 100, 99), week(60, 100, 99))
                         ["action"], "ease")

    def test_no_pace_evidence_means_no_pace_change(self):
        self.assertEqual(scoring.streak(week(140), week(140))["action"],
                         "miles_only")

    def test_two_low_weeks_from_slow_running_slow_the_paces_down(self):
        result = scoring.streak(week(70, 95, 45), week(72, 96, 48))
        self.assertEqual(result["action"], "slower")

    def test_two_low_weeks_from_missing_miles_ease_off(self):
        result = scoring.streak(week(60, 30, 90), week(50, 20, 80))
        self.assertEqual(result["action"], "ease")

    def test_low_weeks_with_no_pace_are_about_missing_runs(self):
        self.assertEqual(scoring.streak(week(0), week(0))["action"], "ease")

    def test_a_week_without_a_score_means_no_streak(self):
        self.assertIsNone(scoring.streak(None, week(200)))
        self.assertIsNone(scoring.streak(week(0), None))


class PaceStepTests(unittest.TestCase):
    def test_faster_is_about_three_percent_quicker_everywhere(self):
        vdot = 40.0
        new = scoring.vdot_for_pace_change(vdot, faster=True)
        self.assertGreater(new, vdot)
        before, after = (fitness.training_paces(v) for v in (vdot, new))
        for name in ("easy", "tempo", "interval"):
            ratio = after[name] / before[name]
            self.assertAlmostEqual(ratio, 0.97, delta=0.006, msg=name)

    def test_slower_is_about_three_percent_slower(self):
        vdot = 40.0
        new = scoring.vdot_for_pace_change(vdot, faster=False)
        self.assertLess(new, vdot)
        ratio = (fitness.training_paces(new)["easy"]
                 / fitness.training_paces(vdot)["easy"])
        self.assertAlmostEqual(ratio, 1.03, delta=0.001)


if __name__ == "__main__":
    unittest.main()
