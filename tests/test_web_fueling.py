"""Tests for the Fueling web page."""

import unittest
from datetime import date

import db
import fitness
import fuellog
import plan_store
from tests.test_web_log import TODAY, WebCase


def fuel_form(run_id, **overrides):
    data = {"run": str(run_id), "gels": "3", "gel_carbs": "25", "drink": "",
            "first": "30", "fluids": "30", "electro": "1", "gi": "none",
            "product": "Maurten", "notes": "", "change": ""}
    data.update(overrides)
    return data


class FuelingCase(WebCase):
    def add_run(self, day="2026-11-14", kind="long", miles=8.0, secs=5400):
        return db.add_run_log(day, kind, miles, secs, None, None,
                              db_path=self.path)

    def fuel_logs(self):
        return db.get_fueling_logs(self.path)


class PageTests(FuelingCase):
    def test_empty_page(self):
        page = self.text(self.client.get("/fueling"))
        self.assertIn("No fueling logged yet", page)
        self.assertIn("Nothing to fuel yet", page)
        self.assertIn("No upcoming runs of 75+ minutes", page)

    def test_nav_is_live(self):
        self.assertNotIn("will be built", self.text(self.client.get("/fueling")))

    def test_run_dropdown_lists_fuelable_runs_only(self):
        self.add_run()
        self.add_run("2026-11-15", "easy", 3.0, 1800)
        page = self.text(self.client.get("/fueling"))
        self.assertIn('data-seconds="5400"', page)
        self.assertNotIn('data-seconds="1800"', page)

    def test_plan_panel_shows_upcoming_long_runs(self):
        db.add_best_time("Marathon", fitness.DISTANCES["Marathon"], 18000,
                         "2026-10-18", db_path=self.path)
        plan_store.generate_and_apply(db_path=self.path,
                                      today=date(2026, 11, 16))
        # Move 'today' far enough along that long runs need fuel.
        self.app.config["TODAY"] = date(2027, 3, 1)
        page = self.text(self.client.get("/fueling"))
        self.assertIn("Recommended plan", page)
        self.assertIn("g carbs/hour", page)
        self.assertIn("General guidance, not medical advice", page)


class SaveTests(FuelingCase):
    def test_save_new_log(self):
        run = self.add_run()
        page = self.text(self.post("/fueling", fuel_form(run)))
        self.assertIn("Saved. Thanks", page)
        logs = self.fuel_logs()
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["gels_taken"], 3)
        self.assertEqual(logs[0]["carbs_per_hour_g"], 50.0)   # 75 g / 1.5 h
        self.assertEqual(logs[0]["product"], "Maurten")
        self.assertTrue(logs[0]["used_electrolytes"])

    def test_gel_size_and_product_kept_for_next_entry(self):
        first = self.add_run()
        self.add_run("2026-11-13")
        page = self.text(self.post("/fueling", fuel_form(
            first, gel_carbs="22", product="Maurten")))
        self.assertIn('value="22"', page)
        self.assertIn('value="Maurten"', page)

    def test_run_disappears_from_dropdown_once_logged(self):
        run = self.add_run()
        page = self.text(self.post("/fueling", fuel_form(run)))
        self.assertIn("Nothing to fuel yet", page)

    def test_bad_input_shows_error_and_keeps_values(self):
        run = self.add_run()
        page = self.text(self.post("/fueling", fuel_form(run, gels="abc")))
        self.assertIn("Gels taken must be a whole number", page)
        self.assertIn('value="Maurten"', page)
        self.assertEqual(self.fuel_logs(), [])

    def test_typo_in_carbs_rejected(self):
        run = self.add_run()
        page = self.text(self.post("/fueling", fuel_form(run, gels="9",
                                                          gel_carbs="90")))
        self.assertIn("looks like a typo", page)

    def test_no_run_chosen(self):
        page = self.text(self.post("/fueling", fuel_form("")))
        self.assertIn("Pick the run", page)

    def test_cannot_fuel_a_short_run_by_forging_the_id(self):
        short = self.add_run("2026-11-15", "easy", 3.0, 1800)
        page = self.text(self.post("/fueling", fuel_form(short)))
        self.assertIn("Pick the run", page)
        self.assertEqual(self.fuel_logs(), [])

    def test_water_only_is_allowed(self):
        run = self.add_run()
        self.post("/fueling", fuel_form(run, gels="", gel_carbs="", first="",
                                        electro=""))
        self.assertEqual(self.fuel_logs()[0]["gels_taken"], 0)
        self.assertIn("water only", self.text(self.client.get("/fueling")))

    def test_preview_after_error_is_filled(self):
        run = self.add_run()
        page = self.text(self.post("/fueling", fuel_form(run, fluids="x")))
        self.assertIn("50 g carbs/hour", page)

    def test_csrf_required(self):
        run = self.add_run()
        response = self.client.post("/fueling", data=fuel_form(run))
        self.assertEqual(response.status_code, 400)


class EditDeleteTests(FuelingCase):
    def setUp(self):
        super().setUp()
        self.run = self.add_run()
        self.post("/fueling", fuel_form(self.run))
        self.log = self.fuel_logs()[0]["id"]

    def test_edit_page_prefilled(self):
        page = self.text(self.client.get(f"/fueling/edit/{self.log}"))
        self.assertIn('name="gels" value="3"', page)
        self.assertIn("Long run", page)
        self.assertIn("checked", page)

    def test_edit_saves_changes(self):
        page = self.text(self.post(f"/fueling/edit/{self.log}",
                                   fuel_form(self.run, gels="2", gi="mild")))
        self.assertIn("Changes saved.", page)
        log = self.fuel_logs()[0]
        self.assertEqual((log["gels_taken"], log["gi_rating"]), (2, "mild"))
        self.assertEqual(log["carbs_per_hour_g"], round(50 / 1.5, 1))
        self.assertEqual(len(self.fuel_logs()), 1)

    def test_edit_cannot_switch_runs(self):
        other = self.add_run("2026-11-13")
        self.post(f"/fueling/edit/{self.log}", fuel_form(other))
        self.assertEqual(self.fuel_logs()[0]["run_log_id"], self.run)

    def test_edit_error(self):
        page = self.text(self.post(f"/fueling/edit/{self.log}",
                                   fuel_form(self.run, gels="-1")))
        self.assertIn("Gels taken should be between", page)

    def test_edit_missing_log(self):
        page = self.text(self.client.get("/fueling/edit/999", follow_redirects=True))
        self.assertIn("no longer exists", page)

    def test_delete_asks_first(self):
        page = self.text(self.client.get(f"/fueling/delete/{self.log}"))
        self.assertIn("Delete fueling log", page)
        self.assertEqual(len(self.fuel_logs()), 1)

    def test_delete_keeps_run(self):
        page = self.text(self.post(f"/fueling/delete/{self.log}"))
        self.assertIn("Fueling log deleted.", page)
        self.assertEqual(self.fuel_logs(), [])
        self.assertEqual(len(self.logs()), 1)
        # The run is available for fueling again.
        self.assertIn('data-seconds="5400"',
                      self.text(self.client.get("/fueling")))

    def test_history_row(self):
        page = self.text(self.client.get("/fueling"))
        self.assertIn("3 gels, electrolytes", page)
        self.assertIn("50 g", page)
        self.assertIn("1 fueled run", page)

    def test_editing_run_time_recomputes_carbs(self):
        # Log Workout edit page keeps carbs/hour honest.
        self.post(f"/log/edit/{self.run}", self.run_form(
            date="2026-11-14", type="long", distance="8", time="1:00:00"))
        self.assertEqual(self.fuel_logs()[0]["carbs_per_hour_g"], 75.0)


if __name__ == "__main__":
    unittest.main()
