"""Tests for where the scores show: the Training Log, the Plan page, the
Weekly Review and the Dashboard."""

import html
from datetime import date, timedelta

import db
import fitness
import plan_store
import runlog
import score_data
from tests.test_web_log import WebCase

MARATHON = fitness.DISTANCES["Marathon"]
WEEK1 = date(2026, 11, 16)
WEEK2 = date(2026, 11, 23)
MONDAY_AFTER = date(2026, 11, 30)


class ScoreCase(WebCase):
    def setUp(self):
        super().setUp()
        db.add_best_time("Marathon", MARATHON, 18000, "2026-10-18",
                         db_path=self.path)
        plan_store.generate_and_apply(today=WEEK1, db_path=self.path)
        self.app.config["TODAY"] = MONDAY_AFTER

    def text(self, response):
        return html.unescape(super().text(response))

    def do_week(self, monday, miles=1.0, pace=1.0):
        week = db.get_workouts(monday.isoformat(),
                               (monday + timedelta(days=6)).isoformat(),
                               db_path=self.path)
        for w in week:
            if w["workout_type"] in runlog.RUN_TYPES and w["distance_miles"]:
                ran = w["distance_miles"] * miles
                seconds = int(round(ran * w["target_pace_secs"] * pace))
                db.add_run_log(w["date"], w["workout_type"], ran, seconds,
                               workout_id=w["id"], db_path=self.path)


class RunScoreOnPagesTests(ScoreCase):
    def one_run(self, miles, pace):
        planned = db.get_workouts("2026-11-16", "2026-11-16",
                                  db_path=self.path)[0]
        ran = planned["distance_miles"] * miles
        db.add_run_log("2026-11-16", "easy", ran,
                       int(round(ran * planned["target_pace_secs"] * pace)),
                       workout_id=planned["id"], db_path=self.path)

    def test_the_log_shows_the_score_of_a_run_that_counted_for_the_plan(self):
        self.one_run(1.1, 0.9)             # 10% farther, 10% faster
        page = self.text(self.client.get("/log"))
        self.assertIn("Distance 110", page)
        self.assertIn("Pace 110", page)
        self.assertIn("<span>Score</span>", page)

    def test_a_run_with_no_planned_run_gets_no_score(self):
        db.add_run_log("2026-10-01", "easy", 3.0, 1800, db_path=self.path)
        page = self.text(self.client.get("/log"))
        self.assertNotIn("<span>Score</span>", page)

    def test_the_weekly_review_shows_the_run_and_week_score(self):
        self.do_week(WEEK1, 1.0, 1.0)
        page = self.text(self.client.get("/review?week=2026-11-16"))
        self.assertIn("Week score", page)
        self.assertIn("in your range", page)
        self.assertIn("run-score", page)

    def test_the_plan_page_shows_run_scores_and_the_week_score(self):
        self.do_week(WEEK1, 1.0, 1.0)
        page = self.text(self.client.get("/plan?week=1"))
        self.assertIn("Week score", page)
        self.assertIn("run-score", page)
        self.assertIn("(Miles 100 · Pace 100", page)
        self.assertIn("In your 75-150 range", page)

    def test_a_week_that_has_not_started_has_no_score(self):
        page = self.text(self.client.get("/plan?week=8"))
        self.assertNotIn("Week score", page)


class DashboardScoreTests(ScoreCase):
    def test_last_weeks_score_is_a_tile(self):
        self.do_week(WEEK2, 1.2, 1.0)
        page = self.text(self.client.get("/"))
        self.assertIn("Last week's score", page)
        self.assertIn("score-tile range", page)

    def test_a_week_over_150_is_shown_as_above_the_range(self):
        self.do_week(WEEK2, 2.4, 1.0)      # 240% of the miles at the planned pace: 170
        page = self.text(self.client.get("/"))
        self.assertIn("above your range", page)

    def test_a_week_under_75_is_shown_as_below_the_range(self):
        self.do_week(WEEK2, 0.3, 1.0)
        page = self.text(self.client.get("/"))
        self.assertIn("below your range", page)

    def test_a_note_explains_why_extra_miles_alone_left_paces_alone(self):
        self.do_week(WEEK1, 1.7, 1.0)
        self.do_week(WEEK2, 1.7, 1.0)
        page = self.text(self.client.get("/"))
        self.assertIn("paces were left alone", page)

    def test_no_tiles_before_there_is_anything_to_score(self):
        self.app.config["TODAY"] = WEEK1
        page = self.text(self.client.get("/"))
        self.assertNotIn("Last week's score", page)
        self.assertNotIn("Week score so far", page)


class ScoresHelperTests(ScoreCase):
    def scores(self, today=MONDAY_AFTER):
        return score_data.Scores(self.path, today)

    def test_the_current_week_is_scored_on_its_finished_days_only(self):
        self.do_week(WEEK1, 1.0, 1.0)
        # Wednesday of week 1: only Monday's and Tuesday's planned runs count
        scores = self.scores(date(2026, 11, 18))
        week = scores.week("2026-11-16")
        self.assertTrue(week["so_far"])
        self.assertEqual(week["score"], "100")
        # and the same week is scored as a whole once it is over
        self.assertFalse(self.scores().week("2026-11-16")["so_far"])

    def test_a_future_week_has_no_score(self):
        self.assertIsNone(self.scores().week("2026-12-07"))

    def test_the_last_finished_week(self):
        self.do_week(WEEK2, 1.0, 1.0)
        monday, week = self.scores().last_finished()
        self.assertEqual(monday, "2026-11-23")
        self.assertEqual(week["score"], "100")

    def test_run_detail_text(self):
        self.do_week(WEEK1, 1.0, 1.0)
        log = db.get_run_logs(db_path=self.path)[0]
        run = self.scores().run(log["id"])
        self.assertEqual(run["score"], "100")
        self.assertEqual(run["detail"], "Distance 100 · Pace 100")
