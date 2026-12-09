"""
Tests for charts.py (the numbers) and chart_draw.py (the pictures).

The drawing tests render to an in-memory image with matplotlib's Agg canvas;
they check that nothing crashes for normal, empty and one-point data.

Run with:   python -m unittest tests.test_charts -v
"""

import os
import tempfile
import unittest
from datetime import date, timedelta

import db
import fitness
import plan_store
import charts

try:
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    import chart_draw
except ImportError:          # matplotlib not installed
    chart_draw = None

MARATHON = fitness.DISTANCES["Marathon"]


def run(day, kind, miles, seconds, run_id=1):
    return {"id": run_id, "date": day, "workout_type": kind,
            "distance_miles": miles, "duration_seconds": seconds}


class WeeklyMileageTests(unittest.TestCase):
    WEEKS = [{"week_number": 1, "start_date": "2026-11-16"},
             {"week_number": 2, "start_date": "2026-11-23"},
             {"week_number": 3, "start_date": "2026-11-30"}]
    PLAN = [
        {"date": "2026-11-17", "workout_type": "easy", "distance_miles": 3.0},
        {"date": "2026-11-21", "workout_type": "long", "distance_miles": 6.0},
        {"date": "2026-11-19", "workout_type": "strength", "distance_miles": None},
        {"date": "2026-11-23", "workout_type": "easy", "distance_miles": 4.0},
    ]

    def test_planned_counts_only_run_workouts(self):
        rows = charts.weekly_mileage(self.WEEKS, self.PLAN, [], date(2026, 11, 18))
        self.assertEqual([r["planned"] for r in rows], [9.0, 4.0, 0])

    def test_actual_counts_logged_runs_by_week_and_skips_cross_training(self):
        logs = [run("2026-11-17", "easy", 3.2, 2000),
                run("2026-11-22", "long", 6.5, 4000),      # Sunday: week 1
                run("2026-11-23", "easy", 3.0, 1900),      # Monday: week 2
                run("2026-11-18", "cross", 5.0, 1800)]
        rows = charts.weekly_mileage(self.WEEKS, self.PLAN, logs, date(2026, 11, 25))
        self.assertEqual([r["actual"] for r in rows], [9.7, 3.0, 0])

    def test_current_and_future_flags(self):
        rows = charts.weekly_mileage(self.WEEKS, self.PLAN, [], date(2026, 11, 25))
        self.assertEqual([(r["is_current"], r["is_future"]) for r in rows],
                         [(False, False), (True, False), (False, True)])

    def test_no_weeks(self):
        self.assertEqual(charts.weekly_mileage([], [], []), [])


class PaceTests(unittest.TestCase):
    def test_rolling_average(self):
        self.assertEqual(charts.rolling_average([10, 20, 30], window=2),
                         [10, 15, 25])
        self.assertEqual(charts.rolling_average([]), [])

    def test_groups_and_ordering(self):
        logs = [run("2026-12-05", "easy", 4.0, 2400, 3),       # 10:00
                run("2026-12-01", "long", 8.0, 5120, 1),       # 10:40
                run("2026-12-03", "tempo", 5.0, 2400, 2),      # 8:00
                run("2026-12-04", "intervals", 5.0, 2000, 4),  # skipped
                run("2026-12-06", "easy", 0.5, 300, 5),        # too short
                run("2026-12-07", "cross", 5.0, 1800, 6)]      # not a run
        data = charts.pace_data(logs)
        self.assertEqual([(d.isoformat(), p) for d, p in data["steady"]],
                         [("2026-12-01", 640.0), ("2026-12-05", 600.0)])
        self.assertEqual([p for _, p in data["steady_average"]], [640.0, 620.0])
        self.assertEqual([p for _, p in data["hard"]], [480.0])

    def test_empty(self):
        data = charts.pace_data([])
        self.assertEqual(data, {"steady": [], "hard": [], "steady_average": []})


class PredictedHistoryTests(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(charts.predicted_history([]), [])

    def test_improves_as_better_results_arrive(self):
        results = [
            {"distance_miles": MARATHON, "time_seconds": 18000, "date": "2026-10-18"},
            {"distance_miles": fitness.DISTANCES["10K"], "time_seconds": 3300,
             "date": "2027-01-30"},
        ]
        history = charts.predicted_history(results)
        self.assertEqual([d.isoformat() for d, _ in history],
                         ["2026-10-18", "2027-01-30"])
        self.assertLess(history[1][1], history[0][1])

    def test_a_slower_later_result_does_not_make_the_prediction_worse(self):
        results = [
            {"distance_miles": fitness.DISTANCES["10K"], "time_seconds": 3300,
             "date": "2026-12-01"},
            {"distance_miles": fitness.DISTANCES["10K"], "time_seconds": 3600,
             "date": "2027-01-01"},
        ]
        history = charts.predicted_history(results)
        self.assertEqual(history[0][1], history[1][1])

    def test_last_point_matches_the_best_times_screen(self):
        results = [
            {"distance_miles": MARATHON, "time_seconds": 18000, "date": "2026-10-18"},
            {"distance_miles": fitness.DISTANCES["5K"], "time_seconds": 1620,
             "date": "2026-12-20"},
        ]
        summary = fitness.fitness_summary(results, 7200)
        self.assertAlmostEqual(charts.predicted_history(results)[-1][1],
                               summary["predicted_half_seconds"])

    def test_same_date_results_make_one_point(self):
        results = [
            {"distance_miles": 3.107, "time_seconds": 1700, "date": "2026-12-01"},
            {"distance_miles": 6.214, "time_seconds": 3500, "date": "2026-12-01"},
        ]
        self.assertEqual(len(charts.predicted_history(results)), 1)


class LoadAllTests(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        db.init_db(self.path)
        db.save_profile("SLC Half", "2027-04-24", 7200, "2026-11-16",
                        db_path=self.path)

    def tearDown(self):
        os.remove(self.path)

    def test_empty_database(self):
        data = charts.load_all(self.path, date(2026, 11, 20))
        self.assertEqual(data["mileage"], [])
        self.assertEqual(data["predicted"], [])
        self.assertEqual(data["goal_seconds"], 7200)

    def test_with_a_plan_logs_and_best_time(self):
        db.add_best_time("Marathon", MARATHON, 18000, "2026-10-18",
                         db_path=self.path)
        plan_store.generate_and_apply(today=date(2026, 11, 16),
                                      db_path=self.path)
        first = db.get_workouts(db_path=self.path)[0]
        run_day = next(w for w in db.get_workouts(db_path=self.path)
                       if w["workout_type"] == "easy")
        db.add_run_log(run_day["date"], "easy", 3.0, 1900, db_path=self.path)
        data = charts.load_all(self.path, date(2026, 11, 20))
        self.assertEqual(len(data["mileage"]), 23)
        self.assertEqual(data["mileage"][0]["actual"], 3.0)
        self.assertGreater(data["mileage"][0]["planned"], 0)
        self.assertEqual(len(data["predicted"]), 1)
        self.assertEqual(len(data["pace"]["steady"]), 1)
        self.assertIsNotNone(first)


@unittest.skipIf(chart_draw is None, "matplotlib is not installed")
class DrawTests(unittest.TestCase):
    def render(self, draw, *args):
        figure = Figure(figsize=(6, 3.5), dpi=60)
        FigureCanvasAgg(figure)
        draw(figure, *args)
        figure.canvas.draw()                  # really paints; errors surface here
        return figure

    def test_empty_states_show_a_message(self):
        for figure in (self.render(chart_draw.draw_mileage, []),
                       self.render(chart_draw.draw_pace,
                                   {"steady": [], "hard": [],
                                    "steady_average": []}, 550),
                       self.render(chart_draw.draw_predicted, [], 7200)):
            self.assertTrue(figure.axes[0].texts)

    def test_drawing_twice_does_not_stack_axes(self):
        rows = [{"week_number": 1, "start": "2026-11-16", "planned": 12,
                 "actual": 10, "is_current": True, "is_future": False}]
        figure = self.render(chart_draw.draw_mileage, rows)
        chart_draw.draw_mileage(figure, rows)
        self.assertEqual(len(figure.axes), 1)

    def test_single_point_charts(self):
        history = [(date(2026, 12, 1), 7500.0)]
        self.render(chart_draw.draw_predicted, history, 7200)
        pace = {"steady": [(date(2026, 12, 1), 600.0)], "hard": [],
                "steady_average": [(date(2026, 12, 1), 600.0)]}
        self.render(chart_draw.draw_pace, pace, 550)

    def test_prediction_faster_than_goal(self):
        self.render(chart_draw.draw_predicted,
                    [(date(2026, 12, 1), 7300.0), (date(2027, 1, 1), 7100.0)],
                    7200)

    def test_full_data_for_all_three_charts(self):
        rows = [{"week_number": n, "start": (date(2026, 11, 16) + timedelta(days=7 * (n - 1))).isoformat(), "planned": 10 + n,
                 "actual": 9 + n, "is_current": n == 3, "is_future": n > 3}
                for n in range(1, 24)]
        self.render(chart_draw.draw_mileage, rows)


if __name__ == "__main__":
    unittest.main()
