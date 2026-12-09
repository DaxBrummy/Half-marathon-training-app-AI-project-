"""Tests for the Charts web page and the fueling chart."""

import unittest
from datetime import date

import matplotlib
matplotlib.use("Agg")
from matplotlib.figure import Figure

import chart_draw
import charts
import db
import fitness
import fuellog
import plan_store
from tests.test_web_log import WebCase

PNG = b"\x89PNG\r\n\x1a\n"


class FuelingDataTests(unittest.TestCase):
    def row(self, day, carbs, gi="none", ident=1):
        return {"run_date": day, "carbs_per_hour_g": carbs, "gi_rating": gi,
                "id": ident}

    def test_sorted_oldest_first_and_skips_missing_carbs(self):
        rows = [self.row("2026-12-05", 50, ident=2),
                self.row("2026-11-28", 40, "mild", 1),
                self.row("2026-12-12", None, ident=3)]
        self.assertEqual(charts.fueling_data(rows),
                         [(date(2026, 11, 28), 40.0, "mild"),
                          (date(2026, 12, 5), 50.0, "none")])

    def test_empty(self):
        self.assertEqual(charts.fueling_data([]), [])


class DrawFuelingTests(unittest.TestCase):
    def test_empty_state_and_points_draw_without_error(self):
        fig = Figure()
        chart_draw.draw_fueling(fig, [], 50)
        self.assertEqual(len(fig.axes), 1)
        chart_draw.draw_fueling(fig, [(date(2026, 12, 5), 48.0, "none")], 50)
        chart_draw.draw_fueling(
            fig, [(date(2026, 12, 5), 48.0, "none"),
                  (date(2026, 12, 12), 52.0, "mild"),
                  (date(2026, 12, 19), 55.0, "severe")], 50)
        labels = [t.get_text() for t in fig.axes[0].get_legend().get_texts()]
        self.assertIn("Stomach fine", labels)
        self.assertIn("Severe trouble", labels)

    def test_theme_switch_and_restore(self):
        original = chart_draw.SURFACE
        chart_draw.set_theme("web-dark")
        self.assertEqual(chart_draw.SURFACE, "#171b21")
        chart_draw.set_theme(None)
        self.assertEqual(chart_draw.SURFACE, original)


class PageTests(WebCase):
    def test_page_lists_all_four_charts_in_both_themes(self):
        page = self.text(self.client.get("/charts"))
        self.assertNotIn("will be built", page)
        for name in ("mileage", "pace", "predicted", "fueling"):
            self.assertIn(f"/charts/{name}.png?theme=light", page)
            self.assertIn(f"/charts/{name}.png?theme=dark", page)
        self.assertIn("prefers-color-scheme: dark", page)

    def test_images_are_pngs_in_both_themes_even_with_no_data(self):
        for name in ("mileage", "pace", "predicted", "fueling"):
            for theme in ("light", "dark"):
                response = self.client.get(f"/charts/{name}.png?theme={theme}")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.mimetype, "image/png")
                self.assertTrue(response.data.startswith(PNG))

    def test_dark_and_light_differ(self):
        light = self.client.get("/charts/mileage.png?theme=light").data
        dark = self.client.get("/charts/mileage.png?theme=dark").data
        self.assertNotEqual(light, dark)

    def test_unknown_chart_and_bad_theme(self):
        self.assertEqual(self.client.get("/charts/nope.png").status_code, 404)
        self.assertEqual(
            self.client.get("/charts/pace.png?theme=<script>").status_code, 200)

    def test_drawing_leaves_tkinter_colours_alone(self):
        before = chart_draw.SURFACE
        self.client.get("/charts/pace.png?theme=dark")
        self.assertEqual(chart_draw.SURFACE, before)


class WithDataTests(WebCase):
    def setUp(self):
        super().setUp()
        db.add_best_time("Marathon", fitness.DISTANCES["Marathon"], 18000,
                         "2026-10-18", db_path=self.path)
        plan_store.generate_and_apply(today=date(2026, 11, 16),
                                      db_path=self.path)
        self.run = db.add_run_log("2026-11-18", "long", 8.0, 5400, 150, None,
                                  db_path=self.path)
        row = next(r for r in self.logs() if r["id"] == self.run)
        fuellog.save_fuel_log(self.run, fuellog.validate_fuel_entry(
            row, "3", "25", "", "30", "24", True, "mild", "", "", ""),
            self.path)

    def test_tables_show_the_data(self):
        page = self.text(self.client.get("/charts"))
        self.assertIn("View as table", page)
        self.assertIn("Nov 16 \u2013 22", page)
        self.assertIn("2026-11-18", page)
        self.assertIn("Mild", page)
        self.assertIn("Predicted half", page)

    def test_images_render_with_data(self):
        for name in ("mileage", "pace", "predicted", "fueling"):
            data = self.client.get(f"/charts/{name}.png?theme=dark").data
            self.assertTrue(data.startswith(PNG))
            self.assertGreater(len(data), 5000)


if __name__ == "__main__":
    unittest.main()


class InteractiveChartTests(WebCase):
    """The page now draws charts in the browser from JSON specs."""

    def setUp(self):
        super().setUp()
        db.add_best_time("Marathon", fitness.DISTANCES["Marathon"], 18000,
                         "2026-10-18", db_path=self.path)
        plan_store.generate_and_apply(today=date(2026, 11, 16),
                                      db_path=self.path)
        for i, (day, kind) in enumerate([("2026-11-17", "easy"),
                                         ("2026-11-19", "easy"),
                                         ("2026-11-21", "long")]):
            self.run = db.add_run_log(day, kind, 5.0 + i, 3000 + i * 100,
                                      150, None, db_path=self.path)

    def specs(self):
        import json
        import re
        page = self.text(self.client.get("/charts"))
        found = re.findall(
            r'<script type="application/json">(.*?)</script>', page, re.S)
        return page, [json.loads(x.replace("\\u0027", "'")) for x in found]

    def test_page_has_four_specs_script_and_dialog(self):
        page, specs = self.specs()
        self.assertEqual([s["id"] for s in specs],
                         ["mileage", "pace", "predicted", "fueling"])
        self.assertIn("charts.js", page)
        self.assertIn('id="chart-dialog"', page)
        self.assertEqual(page.count("data-expand"), 4)

    def test_mileage_spec_has_hover_lines_and_stats(self):
        _, specs = self.specs()
        mileage = specs[0]
        self.assertEqual(mileage["kind"], "bars")
        first = mileage["groups"][0]
        self.assertIn("Planned:", first["lines"][0])
        self.assertTrue(first["title"].startswith("Week of "))
        self.assertIn("Weeks in plan", [row[0] for row in mileage["stats"]])

    def test_pace_spec_points_describe_each_run(self):
        _, specs = self.specs()
        pace = specs[1]
        steady = next(s for s in pace["series"] if s["key"] == "steady")
        self.assertEqual(len(steady["points"]), 3)
        point = steady["points"][0]
        self.assertEqual(point["title"], "Tue Nov 17, 2026")
        self.assertIn("5 mi in 50:00", point["lines"][0])
        self.assertTrue(pace["yinvert"])

    def test_predicted_spec_compares_with_goal(self):
        _, specs = self.specs()
        predicted = specs[2]
        self.assertEqual(predicted["yfmt"], "time")
        self.assertTrue(predicted["refs"])
        self.assertTrue(any("goal" in line.lower()
                            for line in predicted["series"][0]["points"][0]["lines"]))

    def test_empty_charts_carry_their_message(self):
        import chart_spec
        self.assertTrue(chart_spec.mileage_spec([])["empty"])
        self.assertEqual(chart_spec.fueling_spec([])["series"], [])
        spec = chart_spec.pace_spec({"steady": [], "hard": [], "steady_average": []},
                                    [], None)
        self.assertEqual(spec["series"], [])

    def test_png_fallback_still_in_page_for_no_javascript(self):
        page = self.text(self.client.get("/charts"))
        self.assertIn("<noscript>", page)
        self.assertIn("/charts/pace.png?theme=dark", page)

    def test_static_script_is_served(self):
        response = self.client.get("/static/charts.js")
        self.assertEqual(response.status_code, 200)
        response.close()
