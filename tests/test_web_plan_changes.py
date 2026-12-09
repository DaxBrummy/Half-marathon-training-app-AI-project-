"""Tests for the Plan Changes web page, the dashboard notice and Revert."""

import unittest
from datetime import date

import db
import fitness
import plan_store
from tests.test_web_log import TODAY, WebCase


class ChangeCase(WebCase):
    def setUp(self):
        super().setUp()
        # A plan built from a slower marathon; a much faster 10K then makes
        # the app rebuild the paces on its own.
        db.add_best_time("Marathon", fitness.DISTANCES["Marathon"], 18000,
                         "2026-10-18", db_path=self.path)
        plan_store.generate_and_apply(today=date(2026, 11, 16),
                                      db_path=self.path)

    def faster_10k(self):
        db.add_best_time("10K", fitness.DISTANCES["10K"], 2700, "2026-11-17",
                         db_path=self.path)

    def changes(self):
        return db.get_plan_changes(self.path)


class PageTests(ChangeCase):
    def test_empty_state(self):
        page = self.text(self.client.get("/plan-changes"))
        self.assertIn("No automatic changes yet", page)
        self.assertNotIn("Earlier suggestions", page)

    def test_a_change_made_on_its_own_is_logged_with_before_and_after(self):
        self.faster_10k()
        page = self.text(self.client.get("/plan-changes"))
        self.assertIn("New fitness", page)
        self.assertIn("Training paces updated", page)
        self.assertIn("Before", page)
        self.assertIn("After", page)
        self.assertIn("Revert this change", page)
        self.assertEqual(len(self.changes()), 1)

    def test_old_address_still_works(self):
        response = self.client.get("/proposals")
        self.assertEqual(response.status_code, 301)
        self.assertTrue(response.headers["Location"].endswith("/plan-changes"))

    def test_nav_says_plan_changes(self):
        page = self.text(self.client.get("/plan"))
        self.assertIn("Plan Changes", page)
        self.assertNotIn("Proposals", page)

    def test_old_answered_suggestions_are_still_listed(self):
        pid = db.add_proposal("new_best_time", "x",
                              '{"key": "old:1", "title": "Old pace idea"}',
                              "{}", db_path=self.path)
        db.resolve_proposal(pid, approved=True, db_path=self.path)
        page = self.text(self.client.get("/plan-changes"))
        self.assertIn("Earlier suggestions you answered", page)
        self.assertIn("Old pace idea", page)


class DashboardNoticeTests(ChangeCase):
    def test_no_notice_when_nothing_changed(self):
        page = self.text(self.client.get("/"))
        self.assertNotIn("Your plan has changed", page)
        self.assertNotIn("nav-badge", page)

    def test_dashboard_says_the_plan_changed_and_links_to_the_log(self):
        self.faster_10k()
        page = self.text(self.client.get("/"))
        self.assertIn("Your plan has changed", page)
        self.assertIn("Training paces updated", page)
        self.assertIn('href="/plan-changes"', page)
        self.assertIn('class="nav-badge"', page)
        self.assertIn("Your plan changed on its own.", page)
        self.assertNotIn("Approve", page)

    def test_opening_the_log_clears_the_notice(self):
        self.faster_10k()
        self.client.get("/")
        self.client.get("/plan-changes")
        page = self.text(self.client.get("/"))
        self.assertNotIn("Your plan has changed", page)
        self.assertNotIn("nav-badge", page)

    def test_new_tag_shows_on_first_visit_only(self):
        self.faster_10k()
        first = self.text(self.client.get("/plan-changes"))
        self.assertIn(">New<", first)
        second = self.text(self.client.get("/plan-changes"))
        self.assertNotIn(">New<", second)


class RevertTests(ChangeCase):
    def setUp(self):
        super().setUp()
        self.faster_10k()
        self.client.get("/")                       # the change is made here
        self.cid = self.changes()[0]["id"]

    def test_confirm_page_explains_what_revert_does(self):
        page = self.text(self.client.get(f"/plan-changes/{self.cid}/revert"))
        self.assertIn("Revert this plan change?", page)
        self.assertIn("This change will not be made again", page)
        self.assertEqual(self.changes()[0]["status"], "applied")

    def test_revert_restores_the_plan_and_logs_it(self):
        before = db.get_profile(self.path)["plan_vdot"]
        page = self.text(self.post(f"/plan-changes/{self.cid}/revert"))
        self.assertIn("Reverted", page)
        self.assertEqual(self.changes()[0]["status"], "reverted")
        self.assertLess(db.get_profile(self.path)["plan_vdot"], before)
        self.assertNotIn("Revert this change", page)

    def test_a_reverted_change_does_not_come_back(self):
        self.post(f"/plan-changes/{self.cid}/revert")
        self.client.get("/")
        self.client.get("/plan")
        self.assertEqual(len(self.changes()), 1)
        self.assertEqual(self.changes()[0]["status"], "reverted")

    def test_reverting_needs_a_post_with_csrf(self):
        self.assertEqual(self.client.post(
            f"/plan-changes/{self.cid}/revert").status_code, 400)
        self.assertEqual(self.changes()[0]["status"], "applied")

    def test_unknown_or_already_reverted_changes_give_a_friendly_message(self):
        page = self.text(self.client.get("/plan-changes/999/revert",
                                         follow_redirects=True))
        self.assertIn("no longer in the log", page)
        self.post(f"/plan-changes/{self.cid}/revert")
        page = self.text(self.client.get(f"/plan-changes/{self.cid}/revert",
                                         follow_redirects=True))
        self.assertIn("already reverted", page)


if __name__ == "__main__":
    unittest.main()
