"""Tests for run_browser.py (filter, sort, total) and the Training Log page's
browsing features: filters, paging, jumping to one run, links from the Plan."""

import unittest
from datetime import date

import db
import plan_store
import run_browser as rb
from tests.test_web_log import TODAY, WebCase


def log(id, day, kind="easy", miles=3.0, seconds=1800, notes=""):
    return {"id": id, "date": day, "workout_type": kind,
            "distance_miles": miles, "duration_seconds": seconds,
            "notes": notes}


LOGS = [log(1, "2026-11-17", "easy", 3, 1800, "felt good"),
        log(2, "2026-11-16", "long", 10, 6000, "hills at the end"),
        log(3, "2026-11-02", "tempo", 5, 2400, ""),
        log(4, "2026-10-01", "cross", None, 3000, "bike"),
        log(5, "2025-12-20", "race", 6.2, 2900, "Turkey Trot")]


class FilterTests(unittest.TestCase):
    def ids(self, **over):
        f = rb.parse_filters(over)
        return [l["id"] for l in rb.sort_logs(
            rb.filter_logs(LOGS, f, TODAY), f["sort"])]

    def test_defaults_show_everything_newest_first(self):
        self.assertEqual(self.ids(), [1, 2, 3, 4, 5])

    def test_unknown_values_fall_back_to_defaults(self):
        f = rb.parse_filters({"kind": "banana", "period": "x", "sort": "?"})
        self.assertTrue(rb.is_default(f))

    def test_filter_by_type(self):
        self.assertEqual(self.ids(kind="long"), [2])

    def test_filter_by_period(self):
        self.assertEqual(self.ids(period="week"), [1, 2])        # Nov 16 on
        self.assertEqual(self.ids(period="30"), [1, 2, 3])
        self.assertEqual(self.ids(period="month"), [1, 2, 3])
        self.assertEqual(self.ids(period="year"), [1, 2, 3, 4])

    def test_search_notes_type_and_date(self):
        self.assertEqual(self.ids(q="HILLS"), [2])
        self.assertEqual(self.ids(q="turkey trot"), [5])
        self.assertEqual(self.ids(q="tempo"), [3])
        self.assertEqual(self.ids(q="2026-10"), [4])
        self.assertEqual(self.ids(q="hills good"), [])           # all words

    def test_sorting(self):
        self.assertEqual(self.ids(sort="oldest"), [5, 4, 3, 2, 1])
        self.assertEqual(self.ids(sort="longest"), [2, 5, 3, 1, 4])
        # fastest pace first: the 7:48 race, the 8:00 tempo, then the two
        # 10:00 runs (newer first), and the run with no distance last
        self.assertEqual(self.ids(sort="fastest"), [5, 3, 1, 2, 4])
        self.assertEqual(self.ids(sort="fastest")[-1], 4)        # no distance

    def test_totals_count_running_only(self):
        t = rb.totals(LOGS)
        self.assertEqual((t["runs"], round(t["miles"], 1)), (4, 24.2))
        self.assertEqual(rb.totals([])["pace"], None)

    def test_tiles(self):
        tiles = dict(rb.period_tiles(LOGS, TODAY))
        self.assertEqual(tiles["This week"]["runs"], 2)
        self.assertEqual(tiles["Last 30 days"]["runs"], 3)
        self.assertEqual(tiles["This year"]["runs"], 3)
        self.assertEqual(tiles["All time"]["runs"], 4)

    def test_paging(self):
        many = [log(i, "2026-01-01") for i in range(1, 46)]
        self.assertEqual(rb.page_count(45), 3)
        self.assertEqual(len(rb.page_slice(many, 3)[0]), 5)
        self.assertEqual(rb.page_slice(many, 99)[1], 3)          # clamped
        self.assertEqual(rb.page_slice(many, 0)[1], 1)
        self.assertEqual(rb.page_of(many, 21), 2)
        self.assertIsNone(rb.page_of(many, 999))


class LogBrowsingTests(WebCase):
    def add(self, day, kind="easy", miles="3", time="30:00", notes=""):
        self.post("/log", self.run_form(date=day, type=kind, distance=miles,
                                        time=time, notes=notes))
        return self.logs()[0]["id"]

    def test_filtering_on_the_page(self):
        self.add("2026-11-17", notes="felt good")
        self.add("2026-11-16", "long", "10", "1:40:00", "hills")
        page = self.text(self.client.get("/log?kind=long"))
        self.assertIn("1 workout", page)
        self.assertIn("hills", page)
        self.assertNotIn("felt good", page)
        self.assertIn("(filtered)", page)
        page = self.text(self.client.get("/log?q=nothing+like+this"))
        self.assertIn("No runs match those filters", page)

    def test_months_have_headings(self):
        self.add("2026-11-17")
        self.add("2026-10-30")
        page = self.text(self.client.get("/log"))
        self.assertIn("November 2026", page)
        self.assertIn("October 2026", page)

    def test_paging_keeps_the_filters(self):
        for n in range(1, 24):
            self.add(f"2026-10-{n:02d}")
        page = self.text(self.client.get("/log?kind=easy"))
        self.assertIn("Page 1 of 2", page)
        self.assertRegex(page, r'href="[^"]*(kind=easy&amp;page=2|page=2&amp;kind=easy)')
        second = self.text(self.client.get("/log?kind=easy&page=2"))
        self.assertIn("Page 2 of 2", second)
        self.assertEqual(second.count('class="activity'), 3)

    def test_jump_to_a_run_on_a_later_page(self):
        first = self.add("2026-01-05", notes="the old one")
        for n in range(1, 24):
            self.add(f"2026-10-{n:02d}")
        page = self.text(self.client.get(f"/log?run={first}&kind=long"))
        self.assertIn(f'id="run-{first}"', page)           # filters ignored
        self.assertIn("activity t-easy focus", page)
        self.assertIn("Page 2 of 2", page)

    def test_jump_to_a_missing_run_says_so(self):
        self.add("2026-11-17")
        page = self.text(self.client.get("/log?run=999"))
        self.assertIn("no longer in your log", page)

    def test_edit_returns_to_that_run(self):
        run = self.add("2026-11-17")
        response = self.post(f"/log/edit/{run}", self.run_form(
            distance="4"), follow=False)
        self.assertIn(f"/log?run={run}#run-{run}", response.headers["Location"])

    def test_extra_details_on_a_run(self):
        run = self.add("2026-11-17")
        db.update_run_log(run, db_path=self.path, strava_id=12345)
        page = self.text(self.client.get("/log"))
        self.assertIn("https://www.strava.com/activities/12345", page)
        self.assertIn("noopener", page)

    def test_plan_page_links_each_run_to_the_log(self):
        first = self.add("2026-11-17")
        page = self.text(self.client.get("/plan?week=2026-11-16"))
        self.assertIn(f"/log?run={first}#run-{first}", page)
        # the link really lands on that run
        landing = self.text(self.client.get(f"/log?run={first}"))
        self.assertIn(f'id="run-{first}"', landing)

    def test_plan_page_links_a_run_matched_to_a_planned_workout(self):
        import fitness
        db.add_best_time("Marathon", fitness.DISTANCES["Marathon"], 18000,
                         "2026-10-18", db_path=self.path)
        plan_store.generate_and_apply(today=date(2026, 11, 16),
                                      db_path=self.path)
        run = self.add("2026-11-16", miles="2.5", time="30:00")
        page = self.text(self.client.get("/plan"))
        self.assertIn(f"/log?run={run}#run-{run}", page)

    def test_also_runs_are_linked_too(self):
        a = self.add("2026-11-17", miles="5", time="50:00")
        b = self.add("2026-11-17", miles="2", time="20:00")
        page = self.text(self.client.get("/plan?week=2026-11-16"))
        self.assertIn(f"/log?run={a}#run-{a}", page)
        self.assertIn(f"/log?run={b}#run-{b}", page)


if __name__ == "__main__":
    unittest.main()
