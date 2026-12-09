"""Tests for improvement items 11 and 12.

  #12  The Pace trend chart zooms to where most of your runs are (never
       slower than 15:30, and no limit on the fast side, so it stretches up as
       you get quicker), follows your pace as it changes, leaves outliers off
       the chart and lists them under it, and shows the goal pace as a note
       when it is outside the zoomed range.
  #11  Training Log dates read "Wed Dec 16", with a year only for other years.
"""

import json
import os
import unittest
from datetime import date

import matplotlib
matplotlib.use("Agg")
from matplotlib.figure import Figure

import chart_draw
import chart_spec
import charts
import db
from tests.test_web_log import WebCase
from webapp.viewmodels import log_day_text

SLOW, IMPOSSIBLE = charts.PACE_SLOW_LIMIT, charts.PACE_IMPOSSIBLE   # 15:30, 4:00
STATIC = os.path.join(os.path.dirname(__file__), "..", "webapp", "static")


def steady_runs(center, count=20, wobble=40):
    """`count` paces spread evenly over center +/- wobble seconds."""
    return [center - wobble + 2 * wobble * i / (count - 1) for i in range(count)]


def log(ident, day, kind, pace, miles=3.0, hr=None):
    return {"id": ident, "date": day, "workout_type": kind,
            "distance_miles": miles, "duration_seconds": round(pace * miles),
            "avg_hr": hr}


class PaceWindowTests(unittest.TestCase):
    def test_the_only_limits_are_15_30_slow_and_4_00_fast(self):
        self.assertEqual((SLOW, IMPOSSIBLE), (930, 240))
        self.assertFalse(hasattr(charts, "PACE_FAST_LIMIT"))   # no fast cap

    def test_no_runs_no_window(self):
        window = charts.pace_window([])
        self.assertEqual((window["low"], window["high"]), (None, None))

    def test_a_pace_slower_than_15_30_is_not_drawn(self):
        window = charts.pace_window(steady_runs(660) + [1100])      # 18:20
        self.assertFalse(window["keep"][-1])
        self.assertEqual(window["why"][-1], "slower than 15:30 /mi")

    def test_a_pace_nobody_can_run_is_a_mistake_not_a_run(self):
        window = charts.pace_window(steady_runs(660) + [150])       # 2:30 /mi
        self.assertFalse(window["keep"][-1])
        self.assertIn("faster than 4:00 /mi", window["why"][-1])

    def test_the_axis_never_goes_slower_than_the_limit(self):
        window = charts.pace_window(steady_runs(910, wobble=15) + [925])
        self.assertLessEqual(window["high"], SLOW)

    def test_there_is_no_limit_on_the_fast_side(self):
        """Getting quicker than 7:30 is the goal: the axis follows."""
        window = charts.pace_window(steady_runs(420, wobble=20))    # 7:00 easy
        self.assertTrue(all(window["keep"]))
        self.assertLessEqual(window["low"], 400)
        self.assertLessEqual(window["high"], 540)
        quick = charts.pace_window(steady_runs(480, wobble=15) + [330])
        self.assertTrue(quick["keep"][-1])                          # 5:30
        self.assertLessEqual(quick["low"], 330)

    def test_a_fast_easy_run_is_never_an_outlier(self):
        paces = steady_runs(690, 20, 40) + [540]      # 9:00 among 11:30 runs
        window = charts.pace_window(paces)
        self.assertTrue(window["keep"][-1])
        self.assertLessEqual(window["low"], 540)

    def test_a_far_off_run_is_an_outlier_when_there_are_enough_runs(self):
        paces = steady_runs(660) + [870]              # 14:30 among ~11:00 runs
        window = charts.pace_window(paces)
        self.assertFalse(window["keep"][-1])
        self.assertEqual(window["why"][-1], "much slower than your other runs")
        self.assertTrue(all(window["keep"][:-1]))

    def test_judging_can_be_limited_to_some_runs(self):
        """A slow tempo run or race is not judged against the easy runs."""
        paces = steady_runs(690, 12, 50) + [880]          # 14:40 among 11:30s
        everyone = charts.pace_window(paces)
        self.assertFalse(everyone["keep"][-1])
        easy_only = charts.pace_window(paces, judged=[True] * 12 + [False])
        self.assertTrue(easy_only["keep"][-1])
        self.assertGreaterEqual(easy_only["high"], 880)   # the axis reaches it

    def test_with_few_runs_only_the_limits_apply(self):
        paces = [600, 610, 620, 630, 640, 650, 870]   # 7 runs: no outliers yet
        self.assertTrue(all(charts.pace_window(paces)["keep"]))

    def test_a_very_steady_runner_is_not_over_trimmed(self):
        paces = steady_runs(660, wobble=5) + [710]    # 50 seconds slower
        self.assertTrue(charts.pace_window(paces)["keep"][-1])

    def test_the_axis_follows_your_pace(self):
        quick = charts.pace_window(steady_runs(540, wobble=25))      # ~9:00
        slow = charts.pace_window(steady_runs(780, wobble=25))       # ~13:00
        self.assertLess(quick["high"], 660)
        self.assertGreater(slow["low"], 660)
        for window, centre in ((quick, 540), (slow, 780)):
            self.assertLessEqual(window["low"], centre - 25)
            self.assertGreaterEqual(window["high"], centre + 25)

    def test_the_axis_is_tight_around_typical_runs(self):
        window = charts.pace_window(steady_runs(690, wobble=60))
        self.assertLessEqual(window["high"] - window["low"], 240)

    def test_the_limits_stand_aside_when_your_pace_has_moved(self):
        paces = steady_runs(1020, wobble=30)          # a 17:00 walk-run pace
        window = charts.pace_window(paces)
        self.assertTrue(all(window["keep"]))
        self.assertGreaterEqual(window["high"], 1050)

    def test_the_axis_sits_on_30_second_marks_and_is_at_least_3_minutes(self):
        for paces in (steady_runs(667, wobble=33), [700], [600, 610]):
            window = charts.pace_window(paces)
            self.assertEqual(window["low"] % 30, 0)
            self.assertEqual(window["high"] % 30, 0)
            self.assertGreaterEqual(window["high"] - window["low"], 180)
            self.assertLessEqual(window["low"], min(paces))
            self.assertGreaterEqual(window["high"], max(paces))


class PaceViewTests(unittest.TestCase):
    def logs(self):
        runs = [log(i, f"2026-10-{i:02d}", "easy", p)
                for i, p in enumerate(steady_runs(690, 12, 50), start=1)]
        runs += [log(20, "2026-11-01", "tempo", 560),
                 log(21, "2026-11-02", "long", 1100, miles=6.0),      # a walk
                 log(22, "2026-11-03", "race", 150, miles=3.1),       # a GPS slip
                 log(23, "2026-11-04", "intervals", 300),             # not charted
                 log(24, "2026-11-05", "easy", 600, miles=0.5)]       # too short
        return runs

    def test_outliers_are_split_out_newest_first_with_their_reason(self):
        view = charts.pace_view(self.logs())
        self.assertEqual([r["id"] for r in view["outliers"]], [22, 21])
        self.assertIn("faster than 4:00 /mi", view["outliers"][0]["why"])
        self.assertEqual(view["outliers"][1]["why"], "slower than 15:30 /mi")

    def test_a_tempo_run_much_faster_than_easy_runs_is_still_drawn(self):
        view = charts.pace_view(self.logs())
        self.assertEqual([r["id"] for r in view["hard"]], [20])
        self.assertLessEqual(view["low"], 540)

    def test_a_race_faster_than_7_30_is_drawn(self):
        logs = self.logs() + [log(30, "2026-11-10", "race", 420, miles=3.1)]
        view = charts.pace_view(logs)
        self.assertIn(30, [r["id"] for r in view["hard"]])
        self.assertLessEqual(view["low"], 420)

    def test_drawn_runs_leave_the_outliers_out(self):
        view = charts.pace_view(self.logs())
        self.assertEqual(len(view["steady"]), 12)
        self.assertEqual([r["id"] for r in view["hard"]], [20])
        drawn = [r["pace"] for r in view["steady"] + view["hard"]]
        self.assertTrue(all(view["low"] <= p <= view["high"] for p in drawn))

    def test_no_runs(self):
        view = charts.pace_view([])
        self.assertEqual((view["steady"], view["hard"], view["outliers"]),
                         ([], [], []))
        self.assertIsNone(view["low"])

    def test_picture_data_matches(self):
        data = charts.windowed_pace_data(self.logs())
        self.assertEqual(len(data["steady"]), 12)
        self.assertEqual(len(data["steady_average"]), 12)
        self.assertEqual(data["outliers"], 2)
        view = charts.pace_view(self.logs())
        self.assertEqual((data["low"], data["high"]), (view["low"], view["high"]))
        # the 4-run average is not dragged by the walk that was left off
        self.assertLess(max(a for _, a in data["steady_average"]), 760)

    def test_the_old_unzoomed_data_is_unchanged(self):
        data = charts.pace_data(self.logs())
        self.assertEqual(set(data), {"steady", "hard", "steady_average"})
        self.assertEqual(len(data["steady"]), 13)         # every easy/long run, the walk too


class PaceSpecTests(unittest.TestCase):
    GOAL = 549                                             # 9:09

    def spec(self, logs=None, goal=GOAL):
        logs = PaceViewTests.logs(None) if logs is None else logs
        return chart_spec.pace_spec(charts.pace_data(logs), logs, goal)

    def test_the_axis_is_the_zoomed_range(self):
        spec = self.spec()
        view = charts.pace_view(PaceViewTests.logs(None))
        self.assertEqual((spec["ymin"], spec["ymax"]), (view["low"], view["high"]))
        self.assertTrue(spec["yinvert"])
        self.assertLess(spec["ymin"], spec["ymax"])

    def test_outliers_are_listed_not_drawn(self):
        spec = self.spec()
        drawn = [p["y"] for s in spec["series"] for p in s["points"]]
        self.assertTrue(all(spec["ymin"] <= y <= spec["ymax"] for y in drawn))
        self.assertEqual([o["id"] for o in spec["outliers"]], [22, 21])
        first = spec["outliers"][1]
        self.assertEqual(first["title"], "Mon Nov 2, 2026")
        self.assertEqual(first["pace"], "18:20 /mi")
        self.assertEqual(first["detail"], "6 mi in 1:50:00 · Long run")
        self.assertEqual(first["why"], "slower than 15:30 /mi")

    def test_notes_say_what_the_zoom_is(self):
        spec = self.spec()
        self.assertIn("Zoomed to", spec["notes"][0])
        self.assertIn("2 runs outside it are left off", spec["notes"][0])
        clean = self.spec([log(i, f"2026-10-{i:02d}", "easy", p)
                           for i, p in enumerate(steady_runs(690, 12, 50), 1)])
        self.assertEqual(clean["outliers"], [])
        self.assertNotIn("left off", clean["notes"][0])

    def test_a_goal_inside_the_range_is_a_line_with_no_note(self):
        logs = [log(i, f"2026-10-{i:02d}", "easy", p)
                for i, p in enumerate(steady_runs(560, 12, 40), 1)]
        spec = self.spec(logs, goal=549)
        self.assertEqual(len(spec["refs"]), 1)
        self.assertEqual(spec["refs"][0]["label"], "Goal race pace (9:09)")
        self.assertEqual(len(spec["notes"]), 1)

    def test_a_goal_outside_the_range_is_a_note_not_a_line(self):
        spec = self.spec(goal=360)                         # 6:00 /mi
        self.assertEqual(spec["refs"], [])
        self.assertIn("Goal race pace is 6:00 /mi, faster than this chart goes",
                      spec["notes"][-1])
        slow = self.spec(goal=900)
        self.assertEqual(slow["refs"], [])
        self.assertIn("slower than this chart goes", slow["notes"][-1])
        # and the axis is not stretched to reach it
        self.assertGreater(spec["ymin"], 360)

    def test_stats_cover_the_drawn_runs(self):
        spec = self.spec()
        stats = dict(spec["stats"])
        self.assertEqual(stats["Runs shown"], "13")        # 12 easy + 1 tempo
        self.assertEqual(stats["Outliers (not drawn)"], "2")
        self.assertIn("Pace range shown", stats)
        self.assertEqual(stats["Average easy/long pace"], "11:30 /mi")

    def test_no_runs_is_the_empty_chart(self):
        spec = self.spec([])
        self.assertEqual(spec["series"], [])
        self.assertNotIn("ymin", spec)
        self.assertTrue(spec["empty"])

    def test_the_spec_is_plain_json(self):
        json.dumps(self.spec())


class PaceDrawTests(unittest.TestCase):
    def test_the_picture_uses_the_zoomed_range_and_notes_the_rest(self):
        logs = PaceViewTests.logs(None)
        fig = Figure()
        chart_draw.draw_pace(fig, charts.windowed_pace_data(logs), 360)
        ax = fig.axes[0]
        view = charts.pace_view(logs)
        self.assertEqual(ax.get_ylim(), (view["high"], view["low"]))
        notes = [t.get_text() for t in ax.texts]
        self.assertTrue(any("2 outlier runs not drawn" in n for n in notes))
        self.assertTrue(any("faster than this chart goes" in n for n in notes))

    def test_plain_data_without_a_range_still_draws(self):
        fig = Figure()
        chart_draw.draw_pace(fig, {"steady": [(date(2026, 12, 1), 600.0)],
                                   "hard": [], "steady_average": []}, 550)
        self.assertEqual(len(fig.axes), 1)


class PaceChartPageTests(WebCase):
    def add(self, day, kind, pace, miles=3.0):
        return db.add_run_log(day, kind, miles, round(pace * miles),
                              db_path=self.path)

    def fill(self):
        for i, pace in enumerate(steady_runs(690, 12, 50), start=1):
            self.add(f"2026-10-{i:02d}", "easy", pace)
        self.walk = self.add("2026-11-02", "easy", 1200)

    def test_the_page_has_an_outliers_button_linking_to_each_run(self):
        self.fill()
        page = self.text(self.client.get("/charts"))
        self.assertIn("<summary>Outliers (1)</summary>", page)
        self.assertIn(f'href="/log?run={self.walk}#run-{self.walk}"', page)
        self.assertIn("slower than 15:30 /mi", page)
        self.assertIn("Zoomed to", page)

    def test_without_outliers_there_is_no_button(self):
        for i, pace in enumerate(steady_runs(690, 12, 50), start=1):
            self.add(f"2026-10-{i:02d}", "easy", pace)
        page = self.text(self.client.get("/charts"))
        self.assertNotIn("<summary>Outliers", page)
        self.assertIn("Zoomed to", page)

    def test_the_spec_in_the_page_carries_the_link(self):
        self.fill()
        page = self.text(self.client.get("/charts"))
        self.assertIn(f"/log?run={self.walk}#run-{self.walk}", page)
        self.assertIn('data-outliers-list', page)            # the big view's list

    def test_the_picture_fallback_still_draws(self):
        self.fill()
        for theme in ("light", "dark"):
            response = self.client.get(f"/charts/pace.png?theme={theme}")
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.data.startswith(b"\x89PNG"))
            response.close()

    def test_the_view_as_table_still_lists_every_drawn_run(self):
        self.fill()
        page = self.text(self.client.get("/charts"))
        self.assertIn("<th>Pace (/mi)</th>", page)

    def test_the_script_knows_the_zoom_the_notes_and_the_list(self):
        with open(os.path.join(STATIC, "charts.js"), encoding="utf-8") as f:
            script = f.read()
        self.assertIn("spec.ymin != null ? spec.ymin", script)
        self.assertIn("function showNotes(spec)", script)
        self.assertIn("[data-outliers]", script)
        self.assertIn('spec.yfmt === "pace" ? 30', script)       # a mark per minute


class LogDateTests(WebCase):
    def test_this_year_has_no_year(self):
        today = date(2026, 12, 20)
        self.assertEqual(log_day_text("2026-12-16", today), "Wed Dec 16")
        self.assertEqual(log_day_text("2026-01-05", today), "Mon Jan 5")

    def test_another_year_keeps_its_year(self):
        self.assertEqual(log_day_text("2025-12-31", date(2026, 1, 2)),
                         "Wed Dec 31, 2025")

    def test_the_training_log_shows_them(self):
        db.add_run_log("2026-11-14", "easy", 3.0, 1800, db_path=self.path)
        db.add_run_log("2025-12-30", "easy", 3.0, 1800, db_path=self.path)
        page = self.text(self.client.get("/log"))
        self.assertIn('<div class="act-when">Sat Nov 14</div>', page)
        self.assertIn('<div class="act-when">Tue Dec 30, 2025</div>', page)
        self.assertNotIn("Sat Nov 14, 2026", page)


if __name__ == "__main__":
    unittest.main()
