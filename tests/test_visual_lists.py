"""Tests for the visual clean-up of the lists (improvement items 8, 9, 10):

  Step 1 (#8)  the Dashboard shows the week once: day tiles you can tap, and
               details for the one chosen day.
  Step 2 (#9)  every kind of workout has its own color and tag in the lists.
  Step 3 (#10) the Log Workout form lines up and hides what does not apply.
"""

import os
import re
import unittest
from datetime import date
from unittest import mock

import dashboard
import db
import plan_store
import planedit
import runlog
import weather_adjust
from tests.test_linking import LinkCase, MON, TUE, WED, SAT, SUN
from tests.test_web_log import WebCase
from webapp.viewmodels import dashboard_view, long_date


def chips(page):
    return re.findall(r'<button type="button" class="chip[^"]*"[^>]*>', page)


def panels(page):
    return re.findall(r'<div class="day-detail[^"]*" id="day-([\d-]+)"[^>]*>', page)


class DashboardWeekTests(LinkCase):
    def dash(self):
        return self.text(self.client.get("/"))

    def panel(self, page, iso):
        """The text of one day's detail panel."""
        start = page.index(f'id="day-{iso}"')
        nxt = page.find('class="day-detail', start)
        return page[start:nxt] if nxt != -1 else page[start:]

    def test_the_week_is_shown_once_as_tiles(self):
        page = self.dash()
        self.assertEqual(len(chips(page)), 7)
        self.assertEqual(len(panels(page)), 7)

    def test_the_duplicate_week_table_is_gone(self):
        page = self.dash()
        self.assertNotIn("<th>What you did</th>", page)
        self.assertNotIn("hide-phone", page)

    def test_only_todays_details_are_open_at_first(self):
        page = self.dash()
        open_panels = [iso for iso, tag in re.findall(
            r'<div class="day-detail[^"]*" id="day-([\d-]+)"([^>]*)>', page)
            if "hidden" not in tag]
        self.assertEqual(open_panels, [WED])
        pressed = re.findall(
            r'data-day="([\d-]+)"\s+aria-pressed="true"', page)
        self.assertEqual(pressed, [WED])

    def test_todays_panel_says_what_is_planned(self):
        panel = self.panel(self.dash(), WED)
        self.assertIn("Wednesday, Nov 18", panel)
        self.assertIn("(today)", panel)
        self.assertIn("Easy run", panel)
        self.assertIn("2.5 mi", panel)
        self.assertIn("target", panel)
        self.assertIn("Not done yet.", panel)

    def test_a_missed_day_says_nothing_was_logged(self):
        panel = self.panel(self.dash(), MON)
        self.assertIn("Missed", panel)
        self.assertIn("Nothing logged for this day.", panel)

    def test_a_done_day_links_to_the_run(self):
        run_id = self.log(MON, "easy", 2.5, 27)
        plan_store.link_logs_to_workouts(self.path)
        panel = self.panel(self.dash(), MON)
        self.assertIn("Done", panel)
        self.assertIn("You did:", panel)
        self.assertIn(f"/log?run={run_id}#run-{run_id}", panel)
        self.assertIn("2.50 mi @", panel)

    def test_other_workouts_that_day_are_listed_too(self):
        self.log(MON, "easy", 2.5, 27)
        walk = db.add_run_log(MON, "cross", 0, 1500, notes="Evening Walk",
                              db_path=self.path)
        plan_store.link_logs_to_workouts(self.path)
        panel = self.panel(self.dash(), MON)
        self.assertIn("Also that day:", panel)
        self.assertIn(f"run={walk}", panel)
        self.assertIn("Cross-training", panel)

    def test_rest_day_panel(self):
        panel = self.panel(self.dash(), SUN)
        self.assertIn("Rest day", panel)
        self.assertNotIn("Not done yet", panel)

    def test_tiles_are_buttons_with_spoken_labels(self):
        self.log(MON, "easy", 2.5, 27)
        plan_store.link_logs_to_workouts(self.path)
        page = self.dash()
        monday = next(c for c in chips(page) if f'data-day="{MON}"' in c)
        self.assertIn('aria-label="Monday, Nov 16: Easy run, 2.5 miles, Done"',
                      monday)
        self.assertIn(f'aria-controls="day-{MON}"', monday)
        self.assertNotIn("✓", monday.split(">")[0])

    def test_every_tile_points_at_a_real_panel(self):
        page = self.dash()
        for target in re.findall(r'aria-controls="(day-[\d-]+)"', page):
            self.assertIn(f'id="{target}"', page)

    def test_tiles_keep_their_workout_colors(self):
        page = self.dash()
        by_day = {m.group(2): m.group(1) for m in re.finditer(
            r'class="chip (t-\w+)[^"]*" data-day="([\d-]+)"', page)}
        self.assertEqual(by_day[MON], "t-easy")
        self.assertEqual(by_day[TUE], "t-cross")
        self.assertEqual(by_day[SUN], "t-rest")


class DashboardNoPlanTests(WebCase):
    def test_no_plan_means_no_week_tiles(self):
        page = self.text(self.client.get("/"))
        self.assertEqual(chips(page), [])
        self.assertEqual(panels(page), [])

    def test_the_view_has_nothing_selected(self):
        data = dashboard.build_dashboard(today=date(2026, 11, 18),
                                         db_path=self.path)
        view = dashboard_view(data)
        self.assertEqual(view["week_rows"], [])
        self.assertEqual(view["week_selected"], "")


class DashboardViewModelTests(LinkCase):
    def view(self, today=date(2026, 11, 18)):
        data = dashboard.build_dashboard(today=today, db_path=self.path)
        return dashboard_view(data)

    def test_long_date(self):
        self.assertEqual(long_date(date(2026, 11, 8)), "Sunday, Nov 8")
        self.assertEqual(long_date(date(2026, 11, 18)), "Wednesday, Nov 18")

    def test_rows_carry_the_details_for_the_panel(self):
        rows = {r["iso"]: r for r in self.view()["week_rows"]}
        wed = rows[WED]
        self.assertEqual(wed["long_day"], "Wednesday, Nov 18")
        self.assertEqual(wed["plain_label"], "Easy run")
        self.assertTrue(wed["pace"])
        self.assertTrue(wed["description"])
        self.assertIsNotNone(wed["workout_id"])
        self.assertEqual(rows[SUN]["plain_label"], "Rest day")
        self.assertEqual(rows[SUN]["pace"], "")

    def test_the_selected_day_is_today(self):
        self.assertEqual(self.view()["week_selected"], WED)
        self.assertEqual(self.view(date(2026, 11, 21))["week_selected"], SAT)

    def test_extras_are_kept_on_the_row(self):
        self.log(WED, "easy", 2.5, 27)
        db.add_run_log(WED, "cross", 0, 900, notes="Walk", db_path=self.path)
        plan_store.link_logs_to_workouts(self.path)
        row = next(r for r in self.view()["week_rows"] if r["iso"] == WED)
        self.assertEqual(len(row["extras"]), 1)
        self.assertEqual(row["extras"][0]["type_key"], "cross")



STYLE = os.path.join(os.path.dirname(__file__), "..", "webapp", "static",
                     "style.css")
KINDS = list(planedit.PLAN_TYPES)          # every kind of workout, plus rest


def css():
    with open(STYLE, encoding="utf-8") as f:
        return f.read()


def block(text, opener):
    """The text of the first {...} block that starts at `opener`."""
    start = text.index(opener)
    depth, i = 0, text.index("{", start)
    first = i
    while True:
        depth += text[i] == "{"
        depth -= text[i] == "}"
        if depth == 0:
            return text[first:i + 1]
        i += 1


class KindColorTests(unittest.TestCase):
    """Every kind of workout has one color, in light and dark mode."""

    def tokens(self, text):
        return dict(re.findall(r"--t-(\w+):\s*(#[0-9a-fA-F]{6})", text))

    def light_and_dark(self):
        text = css()
        light = self.tokens(block(text, ":root {"))
        dark = self.tokens(block(text, "@media (prefers-color-scheme: dark)"))
        return light, dark

    def test_every_running_and_other_kind_has_a_token(self):
        light, dark = self.light_and_dark()
        for kind in runlog.WORKOUT_TYPES:
            self.assertIn(kind, light, f"{kind} has no light color")
            self.assertIn(kind, dark, f"{kind} has no dark color")

    def test_colors_are_all_different(self):
        light, dark = self.light_and_dark()
        for name, palette in (("light", light), ("dark", dark)):
            self.assertEqual(len(set(palette.values())), len(palette), name)

    def test_every_kind_including_rest_has_a_class(self):
        text = css()
        for kind in KINDS:
            self.assertRegex(text, rf"\.t-{kind}\b[^{{}}]*\{{\s*--c:", kind)

    def test_red_is_kept_for_missed(self):
        light, dark = self.light_and_dark()
        for palette in (light, dark):
            self.assertNotIn("#e34948", palette.values())
            self.assertNotIn("#e66767", palette.values())


class PlanPageColorTests(LinkCase):
    def plan(self):
        return self.text(self.client.get("/plan"))

    def row_kinds(self, page):
        return re.findall(
            r'<tr class="t-(\w+) \w+(?: is-today)?">\s*<td class="nowrap c-day">'
            r'(?:<span[^>]*>[^<]*</span> )?(\w+)', page)

    def test_each_plan_day_has_its_kinds_class(self):
        kinds = dict((day, kind) for kind, day in self.row_kinds(self.plan()))
        self.assertEqual(kinds, {"Mon": "easy", "Tue": "cross", "Wed": "easy",
                                 "Thu": "strength", "Fri": "easy",
                                 "Sat": "long", "Sun": "rest"})

    def test_the_workout_name_is_a_tag(self):
        page = self.plan()
        self.assertEqual(page.count('<strong class="type-tag">'), 7)
        self.assertIn('<strong class="type-tag">Easy run</strong>', page)
        self.assertIn('<strong class="type-tag">Rest day</strong>', page)

    def test_an_edited_day_keeps_its_star_inside_the_tag(self):
        wed = self.planned(WED)
        db.update_workout(wed["id"], distance_miles=3.0, db_path=self.path)
        self.assertIn('<strong class="type-tag">Easy run *</strong>',
                      self.plan())

    def test_view_rows_carry_the_kind(self):
        from webapp.viewmodels import plan_week_view
        view = plan_week_view(self.path, None, date(2026, 11, 18))
        kinds = {r["day"]: r["type_key"] for r in view["rows"]}
        self.assertEqual(kinds["Tue"], "cross")
        self.assertEqual(kinds["Sun"], "rest")

    def test_a_logged_day_with_no_plan_takes_the_logged_kind(self):
        from webapp.viewmodels import plan_week_view
        # a week before the plan starts: only logged workouts show
        db.add_run_log("2026-11-10", "strength", 0, 1800, db_path=self.path)
        db.add_run_log("2026-11-11", "tempo", 3.0, 1700, db_path=self.path)
        view = plan_week_view(self.path, None, date(2026, 11, 12))
        if view["is_history"]:
            kinds = {r["day"]: r["type_key"] for r in view["rows"]}
            self.assertEqual(kinds.get("Tue"), "strength")
            self.assertEqual(kinds.get("Wed"), "tempo")


class OtherListColorTests(LinkCase):
    def test_todays_card_wears_todays_kind(self):
        page = self.text(self.client.get("/"))
        self.assertRegex(page, r'<section class="card today t-easy"')

    def test_training_log_items_have_their_kind(self):
        self.log(MON, "tempo", 3.0, 27)
        db.add_run_log(TUE, "strength", 0, 1800, db_path=self.path)
        db.add_run_log(TUE, "cross", 0, 1800, db_path=self.path)
        page = self.text(self.client.get("/log"))
        for kind in ("tempo", "strength", "cross"):
            self.assertRegex(page, rf'<li class="activity t-{kind}')

    def test_weekly_review_tags_the_planned_workout(self):
        page = self.text(self.client.get("/review"))
        self.assertIn('<strong class="type-tag t-easy">Easy run</strong>', page)
        self.assertIn('<strong class="type-tag t-cross">Cross-training</strong>',
                      page)
        self.assertIn('<strong class="type-tag t-strength">Strength</strong>',
                      page)

    def test_weekly_review_items_have_their_kind(self):
        self.log(MON, "easy", 2.5, 27)
        db.add_run_log(TUE, "cross", 0, 1800, db_path=self.path)
        plan_store.link_logs_to_workouts(self.path)
        page = self.text(self.client.get("/review?week=2026-11-16"))
        self.assertRegex(page, r'<li class="did-item t-easy')
        self.assertRegex(page, r'<li class="did-item t-cross')


# --- Step 3 (#10): the Log Workout form ------------------------------------

def form_part(page):
    """Just the seven fields (the grid) of the Training Log's add form."""
    start = page.index('class="run-fields"')
    return page[start:page.index('<p class="muted small temp-hint', start)]


class RunFormTests(WebCase):
    def test_the_form_is_one_grid_of_same_shaped_fields(self):
        page = self.text(self.client.get("/log?add=1"))
        fields = form_part(page)
        # date, type, distance, time, heart rate, temperature, pace
        self.assertEqual(fields.count('<div class="field'), 7)
        for label in ("Date", "Type", "Distance", "Time", "Avg heart rate",
                      "Temperature", "Pace"):
            self.assertIn(label, fields)
        self.assertIn('type="date"', fields)

    def test_short_labels_stay_on_one_line(self):
        text = css()
        self.assertRegex(block(text, ".run-fields .field label"),
                         r"white-space:\s*nowrap")
        self.assertRegex(block(text, ".run-fields input, .run-fields select"),
                         r"width:\s*100%")

    def test_dates_look_like_the_other_boxes(self):
        selector = css().split("select, input[type=\"text\"]", 1)[1].split("{")[0]
        self.assertIn('input[type="date"]', selector)

    def test_pace_starts_empty_not_with_a_stray_dash(self):
        page = self.text(self.client.get("/log?add=1"))
        self.assertRegex(page, r'<output id="pace"[^>]*data-empty="[^"]+"[^>]*></output>')
        self.assertNotIn("\u2014</output>", page)
        with open(os.path.join(os.path.dirname(STYLE), "..", "templates",
                               "_pace_script.html"), encoding="utf-8") as f:
            script = f.read()
        self.assertNotIn("\u2014", script)
        self.assertIn('out.textContent = ""', script)
        self.assertIn("attr(data-empty)", block(css(), ".pace-out:empty::before"))

    def test_an_ordinary_run_asks_for_everything(self):
        page = self.text(self.client.get("/log?add=1"))
        self.assertIn('data-run-form data-kind="easy"', page)
        fields = form_part(page)
        self.assertEqual(fields.count("hide-strength"), 3)   # distance, temp, pace

    def test_a_strength_form_is_drawn_without_distance_pace_or_weather(self):
        page = self.text(self.client.get("/log?type=strength"))
        self.assertIn('data-run-form data-kind="strength"', page)
        self.assertIn('data-run-form-hint data-kind="strength"', page)
        self.assertIn("Duration", form_part(page))

    def test_the_css_hides_what_strength_does_not_need(self):
        text = css()
        self.assertRegex(text, r'\[data-kind="strength"\] \.hide-strength[^{]*\{\s*display:\s*none')
        self.assertRegex(text, r'\.hide-strength\[data-kind="strength"\]')
        self.assertRegex(block(text, ".only-strength {"), r"display:\s*none")
        self.assertRegex(block(text, '[data-kind="strength"] .only-strength'),
                         r"display:\s*inline")
        self.assertRegex(block(text, '[data-kind="strength"] .not-strength'),
                         r"display:\s*none")

    def test_editing_a_strength_workout_opens_it_as_strength(self):
        run_id = db.add_run_log("2026-11-17", "strength", 0, 1800,
                                db_path=self.path)
        page = self.text(self.client.get(f"/log/edit/{run_id}"))
        self.assertIn('data-run-form data-kind="strength"', page)

    def test_the_script_is_served_and_loaded_where_the_form_is(self):
        script = self.client.get("/static/runform.js")
        self.assertEqual(script.status_code, 200)
        body = script.get_data(as_text=True)
        script.close()
        self.assertIn('"strength"', body)
        self.assertIn("data-kind", body)
        run_id = db.add_run_log("2026-11-17", "easy", 3.0, 1800,
                                db_path=self.path)
        for url in ("/log", f"/log/edit/{run_id}"):
            self.assertIn("/static/runform.js", self.text(self.client.get(url)), url)

    def test_strength_saves_with_just_a_duration(self):
        page = self.text(self.post("/log", self.run_form(
            type="strength", distance="", time="35:00", hr="", notes="")))
        self.assertIn("Saved. Nice work!", page)
        saved = self.logs()[0]
        self.assertEqual((saved["workout_type"], saved["distance_miles"],
                          saved["duration_seconds"]), ("strength", 0, 2100))

    def test_a_distance_or_temperature_left_in_a_strength_form_is_dropped(self):
        self.post("/log", self.run_form(type="strength", distance="3.1",
                                        time="35:00", temp="90", hr="", notes=""))
        saved = self.logs()[0]
        self.assertEqual(saved["distance_miles"], 0)
        self.assertIsNone(saved["temp_f"])

    def test_cross_training_still_takes_a_distance(self):
        self.post("/log", self.run_form(type="cross", distance="12.4",
                                        time="50:00", hr="", notes=""))
        self.assertEqual(self.logs()[0]["distance_miles"], 12.4)

    def test_a_strength_run_still_needs_a_duration(self):
        page = self.text(self.post("/log", self.run_form(
            type="strength", distance="", time="", hr="", notes="")))
        self.assertNotIn("Saved.", page)
        self.assertEqual(self.logs(), [])


class QuickLogTests(LinkCase):
    def test_the_dashboards_quick_log_has_the_same_switch(self):
        self.app.config["TODAY"] = date(2026, 11, 18)
        page = self.text(self.client.get("/"))
        self.assertIn("Log today's run", page)
        self.assertRegex(page, r'<form class="quick-log"[^>]*data-run-form data-kind="easy"')
        self.assertIn('<label class="hide-strength">Miles', page)
        self.assertIn('<label class="hide-strength">Temp', page)
        self.assertIn('<span class="only-strength">Duration</span>', page)
        self.assertIn("/static/runform.js", page)

    def test_a_strength_day_opens_the_quick_log_as_strength(self):
        self.app.config["TODAY"] = date(2026, 11, 19)        # Thursday: strength
        page = self.text(self.client.get("/"))
        self.assertRegex(page, r'<form class="quick-log"[^>]*data-kind="strength"')

    def test_quick_logging_a_strength_session(self):
        self.app.config["TODAY"] = date(2026, 11, 19)
        self.post("/log/quick", {"type": "strength", "distance": "",
                                 "time": "30:00", "temp": ""})
        saved = self.logs()[0]
        self.assertEqual((saved["workout_type"], saved["duration_seconds"]),
                         ("strength", 1800))
        thursday = db.get_workouts("2026-11-19", "2026-11-19", self.path)[0]
        self.assertEqual(saved["workout_id"], thursday["id"])


class WeatherLimitTextTests(WebCase):
    """The pages say the weather limits that are really in use (a changed
    setting in weather_adjust.py used to leave "75 F / 45 F" behind)."""

    def pages(self):
        run_id = db.add_run_log("2026-11-17", "easy", 3.0, 1800,
                                db_path=self.path)
        return {url: self.text(self.client.get(url))
                for url in ("/log?add=1", f"/log/edit/{run_id}", "/best-times")}

    def test_the_texts_use_the_current_limits(self):
        with mock.patch.object(weather_adjust, "IDEAL_LOW_F", 50), \
                mock.patch.object(weather_adjust, "IDEAL_HIGH_F", 80):
            for url, page in self.pages().items():
                with self.subTest(url=url):
                    self.assertIn("hotter than 80 F", page)
                    self.assertIn("colder than 50 F", page)
                    self.assertNotIn("75 F", page)

    def test_no_page_still_has_the_old_limits_typed_in(self):
        root = os.path.join(os.path.dirname(STYLE), "..")
        for folder in ("templates",):
            for name in os.listdir(os.path.join(root, folder)):
                with open(os.path.join(root, folder, name), encoding="utf-8") as f:
                    text = f.read()
                with self.subTest(template=name):
                    self.assertNotRegex(text, r"\b(75|45) ?F\b")
        with open(os.path.join(root, "..", "proposals.py"), encoding="utf-8") as f:
            self.assertNotRegex(f.read(), r"hotter than 75 F")


if __name__ == "__main__":
    unittest.main()
