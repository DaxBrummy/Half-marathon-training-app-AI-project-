"""Tests for the Weekly Review page: weekly_review.py (the numbers),
the chart descriptions in chart_spec.py, and the /review page."""

import json
import re
import unittest
from datetime import date

import chart_spec
import db
import fitness
import weekly_review as wr
from tests.test_linking import LinkCase, MON, TUE, WED

TODAY = date(2026, 11, 18)        # a Wednesday; the plan began Mon Nov 16
THU, FRI, SAT = "2026-11-19", "2026-11-20", "2026-11-21"


def specs_in(page):
    found = re.findall(r'<script type="application/json">(.*?)</script>',
                       page, re.S)
    return [json.loads(x.replace("\\u0027", "'")) for x in found]


class PureHelperTests(unittest.TestCase):
    def test_hours_minutes(self):
        self.assertEqual(wr.hours_minutes(1800), "30 min")
        self.assertEqual(wr.hours_minutes(4500), "1 h 15 min")
        self.assertEqual(wr.hours_minutes(3600), "1 h 00 min")
        self.assertEqual(wr.hours_minutes(0), "0 min")

    def test_kind_of(self):
        self.assertEqual(wr.kind_of({"workout_type": "tempo"}), "running")
        self.assertEqual(wr.kind_of({"workout_type": "cross"}), "cross")
        self.assertEqual(wr.kind_of({"workout_type": "strength"}), "strength")

    def test_race_word(self):
        self.assertEqual(wr.race_word("Half Marathon"), "half-marathon")
        self.assertEqual(wr.race_word("Marathon"), "marathon")
        self.assertEqual(wr.race_word("10K"), "10K")


class WeekPickerTests(unittest.TestCase):
    def logs(self, *days):
        return [{"date": d} for d in days]

    def test_weeks_run_from_the_first_workout_to_this_week(self):
        weeks = wr.week_list(self.logs("2026-11-03"), [], TODAY)
        self.assertEqual(weeks[0], date(2026, 11, 2))
        self.assertEqual(weeks[-1], date(2026, 11, 16))
        self.assertEqual(len(weeks), 3)

    def test_a_planned_week_with_nothing_logged_still_shows(self):
        weeks = wr.week_list([], [{"date": "2026-11-09"}], TODAY)
        self.assertEqual(weeks, [date(2026, 11, 9), date(2026, 11, 16)])

    def test_future_dates_do_not_add_weeks(self):
        weeks = wr.week_list(self.logs("2026-11-16"),
                             [{"date": "2027-03-01"}], TODAY)
        self.assertEqual(weeks, [date(2026, 11, 16)])

    def test_nothing_at_all_is_just_this_week(self):
        self.assertEqual(wr.week_list([], [], TODAY), [date(2026, 11, 16)])

    def test_the_picker_stops_two_years_back(self):
        weeks = wr.week_list(self.logs("2010-01-04"), [], TODAY)
        self.assertEqual(len(weeks), wr.MAX_WEEKS)

    def test_default_is_this_week_midweek_and_last_week_early_in_the_week(self):
        weeks = wr.week_list(self.logs("2026-11-02"), [], TODAY)
        self.assertEqual(wr.default_week(date(2026, 11, 18), weeks),
                         date(2026, 11, 16))
        self.assertEqual(wr.default_week(date(2026, 11, 16), weeks),
                         date(2026, 11, 9))       # Monday: look back
        self.assertEqual(wr.default_week(date(2026, 11, 17), weeks),
                         date(2026, 11, 9))       # Tuesday too
        self.assertEqual(wr.default_week(date(2026, 11, 19), weeks),
                         date(2026, 11, 16))

    def test_default_is_this_week_when_there_is_no_earlier_week(self):
        weeks = [date(2026, 11, 16)]
        self.assertEqual(wr.default_week(date(2026, 11, 16), weeks),
                         date(2026, 11, 16))

    def test_pick_week_takes_any_day_and_clamps(self):
        weeks = wr.week_list(self.logs("2026-11-02"), [], TODAY)
        self.assertEqual(wr.pick_week("2026-11-12", TODAY, weeks),
                         date(2026, 11, 9))
        self.assertEqual(wr.pick_week("2030-01-01", TODAY, weeks),
                         date(2026, 11, 16))
        self.assertEqual(wr.pick_week("2020-01-01", TODAY, weeks),
                         date(2026, 11, 2))
        self.assertEqual(wr.pick_week("nonsense", TODAY, weeks),
                         wr.default_week(TODAY, weeks))
        self.assertEqual(wr.pick_week(None, TODAY, weeks),
                         wr.default_week(TODAY, weeks))


class ReviewCase(LinkCase):
    """The plan: Mon easy 2.5, Tue cross, Wed easy 2.5, Thu strength,
    Fri easy 2.5, Sat long 4.5, Sun rest. Today is Wed Nov 18."""

    def page(self, week=None, today=TODAY):
        return wr.review_page(self.path, week, today)

    def review(self, week=None, today=TODAY):
        return self.page(week, today)["review"]

    def day(self, iso, week=None, today=TODAY):
        return next(d for d in self.review(week, today)["days"]
                    if d["date"] == iso)

    def other(self, iso, kind, minutes, notes=None, hr=None):
        return db.add_run_log(iso, kind, 0, minutes * 60, hr, notes,
                              db_path=self.path)


class EveryWorkoutTests(ReviewCase):
    def test_every_recorded_workout_is_listed_planned_or_not(self):
        self.log(MON, "easy", 2.6, 27)
        self.other(TUE, "cross", 50, "Morning Ride (Ride, 12.4 mi)")
        extra_walk = self.other(WED, "cross", 25, "Evening Walk (Walk)")
        self.log(WED, "easy", 2.5, 26)
        review = self.review()
        listed = [a["id"] for d in review["days"] for a in d["activities"]]
        self.assertEqual(len(listed), 4)
        self.assertIn(extra_walk, listed)

    def test_the_counted_workout_comes_first_and_extras_are_marked(self):
        walk = self.other(WED, "cross", 25, "Evening Walk (Walk)")
        run = self.log(WED, "easy", 2.5, 26)
        activities = self.day(WED)["activities"]
        self.assertEqual([a["id"] for a in activities], [run, walk])
        self.assertEqual([a["counted"] for a in activities], [True, False])

    def test_a_run_on_a_day_with_no_plan_is_an_extra(self):
        extra = self.log(WED, "long", 3.0, 33)             # planned: easy
        sunday = self.log("2026-11-22", "easy", 2.0, 20)   # a rest day
        week = self.review(today=date(2026, 11, 23))["days"]
        rest_day = next(d for d in week if d["date"] == "2026-11-22")
        self.assertEqual([a["id"] for a in rest_day["activities"]], [sunday])
        self.assertFalse(rest_day["activities"][0]["counted"])
        self.assertTrue(self.day(WED, today=date(2026, 11, 23))
                        ["activities"][0]["counted"])
        self.assertIsNotNone(extra)

    def test_activity_details(self):
        run = self.log(MON, "easy", 2.6, 27)
        db.update_run_log(run, db_path=self.path, avg_hr=146, notes="felt good",
                          strava_id=777, start_local="2026-11-16T07:05:00")
        a = self.day(MON)["activities"][0]
        self.assertEqual(a["type"], "Easy run")
        self.assertEqual(a["miles_text"], "2.60 mi")
        self.assertEqual(a["time_text"], "27:00")
        self.assertEqual(a["pace_text"], "10:23 /mi")
        self.assertEqual(a["hr"], 146)
        self.assertEqual(a["notes"], "felt good")
        self.assertEqual(a["clock"], "7:05 AM")
        self.assertEqual(a["strava_url"], "https://www.strava.com/activities/777")
        self.assertEqual(a["kind"], "running")

    def test_cross_training_shows_time_and_no_miles_or_pace(self):
        self.other(TUE, "cross", 50, "Morning Ride (Ride, 12.4 mi)", 118)
        a = self.day(TUE)["activities"][0]
        self.assertEqual(a["kind"], "cross")
        self.assertEqual(a["time_text"], "50:00")
        self.assertEqual(a["miles_text"], "")
        self.assertEqual(a["pace_text"], "")
        self.assertEqual(a["miles"], 0.0)

    def test_how_the_counted_run_differed_from_the_plan(self):
        self.log(MON, "easy", 2.9, 27)           # 0.4 mi more than 2.5
        self.assertIn("0.4 mi more than planned",
                      self.day(MON)["activities"][0]["diff"])
        # target 12:44/mi; 2.5 mi in 25:00 is 10:00/mi = 164 s/mi faster
        self.log(WED, "easy", 2.5, 25)
        self.assertIn("164 s/mi faster than target",
                      self.day(WED)["activities"][0]["diff"])
        self.assertNotIn("planned", self.day(WED)["activities"][0]["diff"])

    def test_no_comparison_for_cross_training_or_extras(self):
        self.other(TUE, "cross", 50)
        self.assertEqual(self.day(TUE)["activities"][0]["diff"], "")
        self.log(WED, "easy", 2.5, 26)
        self.other(WED, "cross", 25)
        self.assertEqual(self.day(WED)["activities"][1]["diff"], "")

    def test_planned_workouts_are_shown_with_their_status(self):
        self.log(MON, "easy", 2.5, 26)
        days = {d["date"]: d for d in self.review()["days"]}
        self.assertEqual(days[MON]["planned"]["status"], "done")
        self.assertEqual(days[MON]["planned"]["label"], "Easy run")
        self.assertEqual(days[MON]["planned"]["miles_text"], "2.5 mi")
        self.assertEqual(days[TUE]["planned"]["status"], "missed")
        self.assertEqual(days[WED]["planned"]["status"], "today")
        self.assertEqual(days[FRI]["planned"]["status"], "upcoming")
        self.assertEqual(days["2026-11-22"]["planned"]["status"], "rest")
        self.assertTrue(days[WED]["is_today"])
        self.assertTrue(days[FRI]["is_future"])

    def test_a_workout_on_a_planned_cross_day_means_it_was_not_missed(self):
        self.other(TUE, "strength", 30)
        self.assertEqual(self.day(TUE)["planned"]["status"], "done")


class TotalsTests(ReviewCase):
    def setUp(self):
        super().setUp()
        self.log(MON, "easy", 2.5, 25)
        self.other(TUE, "cross", 50, hr=118)
        self.log(WED, "easy", 3.0, 30)
        self.other(WED, "strength", 35, hr=110)
        self.other(WED, "cross", 25)

    def tiles(self):
        return {t["label"]: t for t in self.review()["tiles"]}

    def test_running_miles_leave_out_cross_training_and_strength(self):
        tile = self.tiles()["Running miles"]
        self.assertEqual(tile["value"], "5.5 mi")
        self.assertIn("of 12.0 mi planned", tile["sub"])   # 2.5 + 2.5 + 2.5 + 4.5
        self.assertIn("46%", tile["sub"])

    def test_all_workouts_counts_every_kind(self):
        tile = self.tiles()["All workouts"]
        self.assertEqual(tile["value"], "5")
        self.assertEqual(tile["sub"],
                         "2 runs · 2 cross-training · 1 strength")

    def test_planned_workouts_done(self):
        tile = self.tiles()["Planned workouts done"]
        self.assertEqual(tile["value"], "3 of 6")
        self.assertIn("3 still to do", tile["sub"])      # Thu, Fri, Sat

    def test_total_time_adds_every_workout(self):
        # 25 + 50 + 30 + 35 + 25 minutes
        self.assertEqual(self.tiles()["Total time"]["value"], "2 h 45 min")

    def test_by_kind_table(self):
        kinds = {k["name"]: k for k in self.review()["kinds"]}
        self.assertEqual(list(kinds), ["Running", "Cross-training", "Strength"])
        self.assertEqual(kinds["Running"]["count"], 2)
        self.assertEqual(kinds["Running"]["miles_text"], "5.5 mi")
        self.assertEqual(kinds["Running"]["detail"], "2 easy runs")
        self.assertEqual(kinds["Cross-training"]["count"], 2)
        self.assertEqual(kinds["Cross-training"]["time_text"], "1 h 15 min")
        self.assertEqual(kinds["Cross-training"]["miles_text"], "")
        self.assertEqual(kinds["Cross-training"]["hr"], 118)
        self.assertEqual(kinds["Strength"]["hr"], 110)

    def test_kinds_you_did_not_do_are_left_out(self):
        for log in self.logs():
            db.update_run_log(log["id"], db_path=self.path,
                              date="2026-11-09")            # last week
        self.assertEqual(self.review()["kinds"], [])
        self.assertFalse(self.review()["has_workouts"])
        tiles = {t["label"]: t for t in self.review()["tiles"]}
        self.assertEqual(tiles["Total time"]["value"], "—")
        self.assertEqual(tiles["All workouts"]["sub"], "none recorded")


class TrendTests(ReviewCase):
    def setUp(self):
        super().setUp()
        # Two earlier weeks of runs, then this week.
        for day, miles in (("2026-11-02", 4.0), ("2026-11-04", 4.0),
                           ("2026-11-07", 8.0),
                           ("2026-11-09", 5.0), ("2026-11-11", 5.0),
                           ("2026-11-14", 10.0)):
            kind = "long" if miles >= 8 else "easy"
            db.add_run_log(day, kind, miles, int(miles * 600), 140, None,
                           db_path=self.path)
        self.log(MON, "easy", 3.0, 27)             # 9:00/mi against 10:00/mi

    def rows(self, week=None):
        return {r["label"]: r for r in self.review(week)["trend"]}

    def test_compares_with_the_average_of_the_earlier_weeks(self):
        rows = self.rows()
        self.assertEqual(rows["Running miles"]["this"], "3.0 mi")
        self.assertEqual(rows["Running miles"]["average"], "18.0 mi")  # 16 and 20
        self.assertIn("−15.0 mi", rows["Running miles"]["change"])
        self.assertEqual(rows["Longest run"]["average"], "9.0 mi")     # 8 and 10
        self.assertIn("faster", rows["Easy and long run pace"]["change"])
        self.assertEqual(rows["Easy and long run heart rate"]["average"],
                         "140 bpm")
        self.assertEqual(self.review()["trend_note"],
                         "Average of the 2 weeks before")

    def test_weeks_before_your_first_workout_do_not_count(self):
        # Reviewing the first week with data: nothing to compare with.
        self.assertIsNone(self.review("2026-11-02")["trend"])
        # Second week: compared with just the first, not three empty weeks.
        review = self.review("2026-11-09")
        self.assertEqual(review["trend_note"], "The week before")
        rows = {r["label"]: r for r in review["trend"]}
        self.assertEqual(rows["Running miles"]["average"], "16.0 mi")

    def test_tiny_differences_are_called_about_the_same(self):
        self.assertEqual(wr._miles_change(10.02, 10.0), "about the same")
        self.assertEqual(wr._miles_change(12.0, 10.0), "+2.0 mi (+20%)")
        self.assertEqual(wr._miles_change(8.0, 10.0),
                         "\u22122.0 mi (\u221220%)")
        self.assertEqual(wr._miles_change(3.0, 0), "+3.0 mi")

    def test_prediction_line_says_where_the_prediction_stands(self):
        line = self.review()["prediction"]
        self.assertTrue(line.startswith("Predicted half-marathon time now: "))
        self.assertIn("4 weeks earlier", line)

    def test_prediction_line_changes_with_a_new_result(self):
        db.add_best_time("10K", fitness.DISTANCES["10K"], 45 * 60, TUE,
                         db_path=self.path)
        line = self.review()["prediction"]
        self.assertIn("faster than 4 weeks earlier", line)


class ChartDataTests(ReviewCase):
    def test_week_chart_ends_with_the_chosen_week_and_skips_empty_start(self):
        self.log(MON, "easy", 2.5, 26)
        self.other(TUE, "cross", 50)
        logs = db.get_run_logs(db_path=self.path)
        workouts = db.get_workouts(db_path=self.path)
        rows = wr.week_chart_rows(logs, workouts, date(2026, 11, 16), TODAY)
        self.assertEqual([r["start"] for r in rows], ["2026-11-16"])
        self.assertTrue(rows[0]["is_current"])
        self.assertEqual(rows[0]["actual"], 2.5)      # the ride adds nothing
        self.assertEqual(rows[0]["planned"], 12.0)

    def test_weeks_before_the_plan_show_run_miles_with_no_plan(self):
        db.add_run_log("2026-10-27", "easy", 4.0, 2400, db_path=self.path)
        logs = db.get_run_logs(db_path=self.path)
        workouts = db.get_workouts(db_path=self.path)
        rows = wr.week_chart_rows(logs, workouts, date(2026, 11, 16), TODAY)
        self.assertEqual([r["start"] for r in rows],
                         ["2026-10-26", "2026-11-02", "2026-11-09",
                          "2026-11-16"])
        self.assertEqual(rows[0]["actual"], 4.0)
        self.assertEqual(rows[0]["planned"], 0.0)
        self.assertEqual(len(wr.week_chart_rows(logs, workouts,
                                                date(2026, 11, 16), TODAY)), 4)

    def test_month_chart_counts_running_miles_only(self):
        db.add_run_log("2026-10-05", "easy", 4.0, 2400, db_path=self.path)
        db.add_run_log("2026-10-20", "long", 9.0, 5400, db_path=self.path)
        db.add_run_log("2026-10-21", "cross", 5.0, 1800, db_path=self.path)
        self.log(MON, "easy", 2.5, 26)
        rows = wr.month_chart_rows(db.get_run_logs(db_path=self.path),
                                   date(2026, 11, 16), TODAY)
        self.assertEqual([r["start"] for r in rows],
                         [date(2026, 10, 1), date(2026, 11, 1)])
        october, november = rows
        self.assertEqual(october["actual"], 13.0)
        self.assertEqual(october["runs"], 2)
        self.assertEqual(october["longest"], 9.0)
        self.assertEqual(november["actual"], 2.5)
        self.assertTrue(november["is_current"])
        self.assertTrue(november["in_progress"])
        self.assertFalse(october["in_progress"])

    def test_month_chart_crosses_a_year_boundary(self):
        db.add_run_log("2026-12-30", "easy", 4.0, 2400, db_path=self.path)
        db.add_run_log("2027-01-02", "easy", 3.0, 1800, db_path=self.path)
        rows = wr.month_chart_rows(db.get_run_logs(db_path=self.path),
                                   date(2027, 1, 4), date(2027, 1, 5))
        self.assertEqual([r["start"] for r in rows],
                         [date(2026, 12, 1), date(2027, 1, 1)])

    def test_long_runs_done_and_planned(self):
        long_run = self.log(SAT, "long", 5.0, 55)
        easy_as_long = db.add_run_log("2026-11-28", "easy", 5.5, 3300,
                                      db_path=self.path)
        other_easy = self.log(MON, "easy", 2.5, 26)
        today = date(2026, 11, 29)
        import plan_store
        plan_store.link_logs_to_workouts(self.path)
        done, planned = wr.long_run_data(db.get_run_logs(db_path=self.path),
                                         db.get_workouts(db_path=self.path),
                                         today)
        ids = [d["id"] for d in done]
        self.assertEqual(ids, [long_run, easy_as_long])      # not the Monday run
        self.assertEqual(done[0]["planned_miles"], 4.5)
        self.assertEqual(done[1]["type"], "easy")            # counted as long
        self.assertNotIn(other_easy, ids)
        self.assertEqual([p["date"] for p in planned[:2]],
                         [date(2026, 11, 21), date(2026, 11, 28)])
        self.assertEqual(planned[0]["status"], "done")
        self.assertEqual(planned[0]["done_miles"], 5.0)
        self.assertEqual(planned[1]["done_miles"], 5.5)

    def test_cross_training_never_appears_as_a_long_run(self):
        db.add_run_log(SAT, "cross", 8.0, 5400, db_path=self.path)
        done, _ = wr.long_run_data(db.get_run_logs(db_path=self.path),
                                   db.get_workouts(db_path=self.path), TODAY)
        self.assertEqual(done, [])


class BestTimesHistoryTests(ReviewCase):
    def history(self):
        return wr.best_times_history(self.path, "Half Marathon",
                                     fitness.HALF_MARATHON_MILES)

    def groups(self):
        return {g["name"]: g for g in self.history()}

    def test_grouped_by_distance_shortest_first(self):
        db.add_best_time("5K", fitness.DISTANCES["5K"], 1500, "2026-05-01",
                         db_path=self.path)
        db.add_best_time("Half Marathon", fitness.HALF_MARATHON_MILES, 7000,
                         "2026-03-01", db_path=self.path)
        self.assertEqual([g["name"] for g in self.history()],
                         ["5K", "Half Marathon", "Marathon"])

    def test_change_and_personal_best_marks(self):
        five = fitness.DISTANCES["5K"]
        db.add_best_time("5K", five, 1560, "2026-03-01", db_path=self.path)
        db.add_best_time("5K", five, 1500, "2026-06-01", db_path=self.path)
        db.add_best_time("5K", five, 1530, "2026-09-01", db_path=self.path)
        db.add_best_time("5K", five, 1470, "2026-10-01", db_path=self.path)
        group = self.groups()["5K"]
        self.assertEqual(group["count"], 4)
        self.assertEqual(group["best_text"], "24:30")
        rows = group["rows"]                              # newest first
        self.assertEqual([r["date"] for r in rows],
                         ["2026-10-01", "2026-09-01", "2026-06-01",
                          "2026-03-01"])
        self.assertEqual([r["change"] for r in rows],
                         ["1:00 faster", "0:30 slower", "1:00 faster",
                          "first result"])
        self.assertEqual([r["record"] for r in rows],
                         [True, False, True, False])      # first isn't a "PB then"
        self.assertEqual([r["is_best"] for r in rows],
                         [True, False, False, False])
        self.assertEqual(rows[0]["pace_text"], "7:53")

    def test_equivalent_time_for_the_goal_distance(self):
        db.add_best_time("10K", fitness.DISTANCES["10K"], 3000, "2026-09-01",
                         db_path=self.path)
        row = self.groups()["10K"]["rows"][0]
        expected = fitness.format_time(fitness.riegel_predict(
            3000, fitness.DISTANCES["10K"], fitness.HALF_MARATHON_MILES))
        self.assertEqual(row["as_race"], expected)

    def test_a_logged_race_joins_its_distance(self):
        db.add_best_time("10K", fitness.DISTANCES["10K"], 3000, "2026-09-01",
                         db_path=self.path)
        run = db.add_run_log("2026-11-01", "race", 6.2, 2880, db_path=self.path)
        group = self.groups()["10K"]
        self.assertEqual(group["count"], 2)
        self.assertEqual(group["rows"][0]["logged"], True)
        self.assertEqual(group["best_text"], "48:00")
        self.assertIsNotNone(run)

    def test_a_race_at_an_odd_distance_gets_its_own_group(self):
        db.add_run_log("2026-11-01", "race", 8.0, 3600, db_path=self.path)
        self.assertIn("8.0 miles", self.groups())

    def test_hot_weather_results_compare_by_the_time_they_count_as(self):
        five = fitness.DISTANCES["5K"]
        db.add_best_time("5K", five, 1500, "2026-06-01", db_path=self.path)
        db.add_best_time("5K", five, 1500, "2026-07-15", temp_f=90,
                         db_path=self.path)
        rows = self.groups()["5K"]["rows"]
        hot = rows[0]
        self.assertIn("at 90", hot["time_text"])
        self.assertIn("counts as", hot["time_text"])
        self.assertIn("faster", hot["change"])             # adjusted < 25:00

    def test_no_results_means_no_history(self):
        for r in db.get_best_times(self.path):
            db.delete_best_time(r["id"], self.path)
        self.assertEqual(self.history(), [])


class SpecTests(unittest.TestCase):
    def week_row(self, start, planned, actual, current=False):
        return {"start": start, "planned": planned, "actual": actual,
                "is_current": current, "is_future": False,
                "week_number": 1}

    def test_weeks_spec(self):
        rows = [self.week_row("2026-11-09", 10.0, 12.5),
                self.week_row("2026-11-16", 0.0, 6.0, True)]
        spec = chart_spec.review_weeks_spec(rows, True)
        self.assertEqual(spec["kind"], "bars")
        self.assertEqual(spec["unit"], "week")
        self.assertEqual(spec["currentLabel"], "this week")
        first, second = spec["groups"]
        self.assertEqual(first["lines"][0], "Planned: 10.0 mi")
        self.assertIn("125% of plan", first["lines"][1])
        self.assertEqual(second["planned"], None)
        self.assertEqual(second["lines"][0], "Nothing planned")
        self.assertTrue(second["current"])
        self.assertIn("This week", second["lines"])
        stats = dict(spec["stats"])
        self.assertEqual(stats["Weeks shown"], "2")
        self.assertEqual(stats["Run"], "18.5 mi")
        self.assertEqual(stats["Average per week"], "9.2 mi")

    def test_weeks_spec_for_an_earlier_week(self):
        spec = chart_spec.review_weeks_spec(
            [self.week_row("2026-11-09", 10.0, 9.0, True)], False)
        self.assertEqual(spec["currentLabel"], "shown")
        self.assertIn("The week shown above", spec["groups"][0]["lines"])

    def test_empty_specs_carry_a_message(self):
        self.assertEqual(chart_spec.review_weeks_spec([], True)["groups"], [])
        self.assertTrue(chart_spec.review_weeks_spec([], True)["empty"])
        self.assertEqual(chart_spec.review_months_spec([])["groups"], [])
        spec = chart_spec.long_run_spec([], [])
        self.assertEqual(spec["series"], [])
        self.assertTrue(spec["empty"])

    def test_months_spec_has_no_planned_bars(self):
        rows = [{"start": date(2026, 12, 1), "actual": 40.0, "runs": 8,
                 "longest": 9.0, "is_current": False, "in_progress": False},
                {"start": date(2027, 1, 1), "actual": 12.5, "runs": 3,
                 "longest": 5.0, "is_current": True, "in_progress": True}]
        spec = chart_spec.review_months_spec(rows)
        self.assertEqual([g["label"] for g in spec["groups"]],
                         ["Dec ’26", "Jan ’27"])
        self.assertTrue(all(g["planned"] is None for g in spec["groups"]))
        self.assertEqual([k["name"] for k in spec["legend"]], ["Run"])
        self.assertIn("8 runs, longest 9 mi", spec["groups"][0]["lines"])
        self.assertIn("Month still in progress", spec["groups"][1]["lines"])
        self.assertEqual(spec["currentLabel"], "this month")
        self.assertEqual(dict(spec["stats"])["Biggest month"],
                         "40.0 mi (December 2026)")

    def test_long_run_spec(self):
        done = [{"id": 1, "date": date(2026, 11, 7), "miles": 6.0,
                 "seconds": 3900, "pace": 650.0, "hr": 148, "type": "long",
                 "planned_miles": 6.0},
                {"id": 2, "date": date(2026, 11, 14), "miles": 7.5,
                 "seconds": 4800, "pace": 640.0, "hr": None, "type": "easy",
                 "planned_miles": 7.0}]
        planned = [{"date": date(2026, 11, 14), "miles": 7.0,
                    "status": "done", "done_miles": 7.5},
                   {"date": date(2026, 11, 21), "miles": 8.0,
                    "status": "upcoming", "done_miles": None}]
        spec = chart_spec.long_run_spec(done, planned)
        keys = [s["key"] for s in spec["series"]]
        self.assertEqual(keys, ["planned", "done"])
        self.assertTrue(spec["series"][0]["dash"])
        self.assertEqual(spec["ymin"], 0)
        point = spec["series"][1]["points"][1]
        self.assertIn("7.5 mi in 1:20:00", point["lines"][0])
        self.assertTrue(any("counted as the planned long run" in l
                            for l in point["lines"]))
        stats = dict(spec["stats"])
        self.assertEqual(stats["Long runs done"], "2")
        self.assertEqual(stats["Since your first long run"], "+1.5 mi")
        self.assertIn("8 mi", stats["Next planned long run"])
        self.assertEqual(spec["series"][0]["points"][1]["lines"][1],
                         "Coming up")

    def test_long_run_spec_with_only_a_plan(self):
        spec = chart_spec.long_run_spec([], [
            {"date": date(2026, 11, 21), "miles": 4.5, "status": "upcoming",
             "done_miles": None}])
        self.assertEqual([s["key"] for s in spec["series"]], ["planned"])
        self.assertNotIn("Long runs done", dict(spec["stats"]))


class ReviewPageTests(ReviewCase):
    def get(self, url="/review"):
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200, url)
        return self.text(response)

    def setUp(self):
        super().setUp()
        self.run = self.log(MON, "easy", 2.6, 27)
        self.other(TUE, "cross", 50, "Morning Ride (Ride, 12.4 mi)")
        self.walk = self.other(WED, "cross", 25, "Evening Walk (Walk)")
        self.log(WED, "easy", 2.5, 26)

    def test_the_tab_is_in_the_menu_and_marked_when_open(self):
        page = self.get()
        self.assertIn('href="/review"', page)
        self.assertIn('href="/review" class="active"', page)
        self.assertIn("Weekly Review", page)

    def test_the_page_shows_every_workout_with_links_to_the_log(self):
        page = self.get()
        self.assertIn("Every workout, day by day", page)
        self.assertIn("Morning Ride", page)
        self.assertIn("Evening Walk", page)
        self.assertIn(f'/log?run={self.walk}#run-{self.walk}', page)
        self.assertIn(f'/log?run={self.run}#run-{self.run}', page)
        self.assertIn("counts for the plan", page)
        self.assertIn(">extra<", page)

    def test_tiles_and_tables(self):
        page = self.get()
        self.assertIn("Running miles", page)
        self.assertIn("5.1 mi", page)
        self.assertIn("All workouts", page)
        self.assertIn("The week by kind of workout", page)
        self.assertIn("Compared with the weeks before", page)
        self.assertIn("There are no earlier weeks to compare with yet", page)

    def test_the_four_charts_and_the_dialog_are_on_the_page(self):
        page = self.get()
        self.assertEqual([s["id"] for s in specs_in(page)],
                         ["review-weeks", "review-months", "review-long",
                          "predicted"])
        self.assertIn('id="chart-dialog"', page)
        self.assertIn("charts.js", page)
        self.assertEqual(page.count("data-expand"), 4)
        self.assertIn("View as table", page)

    def test_best_times_history_is_shown(self):
        page = self.get()
        self.assertIn("Best times history", page)
        self.assertIn("Marathon", page)
        self.assertIn("5:00:00", page)

    def test_choosing_another_week(self):
        db.add_run_log("2026-11-10", "easy", 4.0, 2400, db_path=self.path)
        page = self.get("/review?week=2026-11-12")
        self.assertIn("Nov 9 – 15, 2026", page)
        self.assertNotIn("this week so far", page)
        self.assertIn("This week</a>", page)          # the way back
        self.assertIn("4.0 mi", page)
        self.assertNotIn("Morning Ride", page)

    def test_a_future_or_bad_week_falls_back_without_an_error(self):
        for week in ("2031-01-01", "junk", "", "<script>"):
            page = self.get("/review?week=" + week)
            self.assertIn("Nov 16 – 22, 2026", page)
            self.assertNotIn("<script>alert", page)

    def test_notes_are_escaped(self):
        self.other(THU, "cross", 20, "<script>alert(1)</script>")
        page = self.get()
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)

    def test_the_page_works_with_no_data_at_all(self):
        for log in self.logs():
            db.delete_run_log(log["id"], db_path=self.path)
        db.save_profile("SLC Half", "2027-04-24", 7200, "2026-11-16",
                        db_path=self.path)
        page = self.get()
        self.assertIn("Nothing recorded", page)

    def test_a_first_time_user_with_no_plan_sees_empty_states(self):
        import os
        import tempfile
        from tests.test_web_log import TODAY as WEB_TODAY
        from webapp import create_app
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.addCleanup(os.remove, path)
        db.init_db(path)
        app = create_app(path)
        app.config["TODAY"] = WEB_TODAY
        page = app.test_client().get("/review").get_data(as_text=True)
        self.assertIn("Nothing was recorded this week yet", page)
        self.assertIn("No race results yet", page)
        self.assertIn("Weekly Review", page)

    def test_weeks_before_a_plan_are_not_called_extra(self):
        db.add_run_log("2026-11-10", "easy", 4.0, 2400, db_path=self.path)
        db.add_run_log("2026-11-11", "cross", 0, 1800, db_path=self.path)
        page = self.get("/review?week=2026-11-09")
        self.assertNotIn(">extra<", page)
        self.assertNotIn("counts for the plan", page)

    def test_reviewing_does_not_change_which_run_counts(self):
        import plan_store
        plan_store.link_logs_to_workouts(self.path)
        before = {l["id"]: l["workout_id"] for l in self.logs()}
        self.assertTrue(any(before.values()))
        self.get()
        self.get("/review?week=2026-11-09")
        self.assertEqual({l["id"]: l["workout_id"] for l in self.logs()},
                         before)


if __name__ == "__main__":
    unittest.main()
