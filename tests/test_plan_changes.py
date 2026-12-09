"""
Tests for plan_changes.py: the app changes the plan on its own, logs each
change, and can revert it.

Run with:   python -m unittest tests.test_plan_changes -v
"""

import json
import os
import tempfile
import unittest
from datetime import date, timedelta
from unittest import mock

import db
import fitness
import plan_changes as pc
import plan_store
import proposals

MARATHON = fitness.DISTANCES["Marathon"]
TEN_K = fitness.DISTANCES["10K"]
PLAN_START = date(2026, 11, 16)
DAY = date(2026, 12, 2)


class Base(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        db.init_db(self.path)
        db.save_profile("SLC Half", "2027-04-24", 7200, "2026-11-16",
                        db_path=self.path)
        db.add_best_time("Marathon", MARATHON, 18000, "2026-10-18",
                         db_path=self.path)
        plan_store.generate_and_apply(today=PLAN_START, db_path=self.path)

    def tearDown(self):
        os.remove(self.path)

    def workouts(self):
        return db.get_workouts(db_path=self.path)

    def state(self):
        """The plan as comparable plain data (ids and all)."""
        return ([(w["id"], w["date"], w["workout_type"], w["distance_miles"],
                  w["target_pace_secs"], w["is_edited"])
                 for w in self.workouts()],
                [(w["week_number"], w["pace_gain"], w["base_vdot"])
                 for w in db.get_plan_weeks(self.path)],
                db.get_profile(self.path)["plan_vdot"])

    def faster_10k(self, seconds=3300, when="2026-12-01"):
        db.add_best_time("10K", TEN_K, seconds, when, db_path=self.path)

    def log(self, day, kind="easy", miles=3.0, seconds=2000):
        return db.add_run_log(day, kind, miles, seconds, db_path=self.path)

    def changes(self):
        return db.get_plan_changes(self.path)


class AutomaticChangeTests(Base):
    def test_nothing_happens_when_nothing_is_due(self):
        before = self.state()
        self.assertEqual(pc.apply_automatic_changes(PLAN_START, self.path), 0)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.changes(), [])

    def test_new_fitness_rebuilds_the_plan_without_asking(self):
        self.faster_10k()
        future = {w["date"]: w["target_pace_secs"] for w in self.workouts()
                  if w["date"] >= "2026-12-14" and w["workout_type"] == "easy"}
        self.assertEqual(pc.apply_automatic_changes(DAY, self.path), 1)
        change = self.changes()[0]
        self.assertEqual(change["status"], "applied")
        self.assertEqual(change["trigger_type"], "new_best_time")
        self.assertIn("rebuilt", change["result"])
        self.assertTrue(change["can_revert"])
        now = {w["date"]: w["target_pace_secs"] for w in self.workouts()
               if w["date"] in future}
        self.assertTrue(all(now[d] <= future[d] for d in future))
        self.assertTrue(any(now[d] < future[d] for d in future))

    def test_the_same_change_is_never_made_twice(self):
        self.faster_10k()
        pc.apply_automatic_changes(DAY, self.path)
        self.assertEqual(pc.apply_automatic_changes(DAY, self.path), 0)
        self.assertEqual(len(self.changes()), 1)

    def test_hand_edited_days_survive_a_rebuild(self):
        edited = next(w for w in self.workouts()
                      if w["date"] >= "2026-12-14"
                      and w["workout_type"] == "easy")
        db.update_workout(edited["id"], distance_miles=1.5, db_path=self.path)
        self.faster_10k()
        pc.apply_automatic_changes(DAY, self.path)
        by_date = {w["date"]: w for w in self.workouts()}
        self.assertEqual(by_date[edited["date"]]["distance_miles"], 1.5)

    def test_missed_runs_ease_the_next_days_and_flag_them_edited(self):
        self.log("2026-11-23", "easy", 3.0)           # one run of four
        before = {w["id"]: w for w in self.workouts()}
        self.assertEqual(pc.apply_automatic_changes(date(2026, 11, 30),
                                                    self.path), 1)
        after = {w["id"]: w for w in self.workouts()}
        changed = [i for i in after if after[i] != before[i]]
        self.assertEqual(len(changed), 1)
        self.assertEqual(after[changed[0]]["distance_miles"], 5.0)
        self.assertEqual(after[changed[0]]["is_edited"], 1)
        self.assertEqual(self.changes()[0]["trigger_type"], "missed_workouts")

    def test_two_changes_can_follow_each_other_in_one_check(self):
        self.log("2026-11-23", "easy", 3.0)
        self.faster_10k(when="2026-11-29")
        made = pc.apply_automatic_changes(date(2026, 11, 30), self.path)
        self.assertEqual(made, 2)
        kinds = [c["trigger_type"] for c in reversed(self.changes())]
        self.assertEqual(kinds, ["new_best_time", "missed_workouts"])

    def test_a_change_that_cannot_be_made_is_skipped_quietly(self):
        self.faster_10k()
        with mock.patch.object(plan_store, "generate_and_apply",
                               side_effect=ValueError("not now")):
            self.assertEqual(pc.apply_automatic_changes(DAY, self.path), 0)
        self.assertEqual(self.changes(), [])
        # ...and it is tried again later.
        self.assertEqual(pc.apply_automatic_changes(DAY, self.path), 1)

    def test_answers_from_the_old_approve_reject_system_are_respected(self):
        self.faster_10k()
        key = proposals.detect(DAY, self.path)[0]["key"]
        pid = db.add_proposal("new_best_time", "x",
                              json.dumps({"key": key, "title": "t",
                                          "lines": []}), "{}",
                              db_path=self.path)
        db.resolve_proposal(pid, approved=False, db_path=self.path)
        self.assertEqual(pc.apply_automatic_changes(DAY, self.path), 0)

    def test_old_waiting_proposals_are_cleared(self):
        db.add_proposal("new_best_time", "x", db_path=self.path)
        pc.apply_automatic_changes(DAY, self.path)
        self.assertEqual(db.get_proposals("pending", self.path), [])

    def test_unseen_changes_clear_when_marked_seen(self):
        self.faster_10k()
        pc.apply_automatic_changes(DAY, self.path)
        self.assertEqual(len(pc.unseen_changes(self.path)), 1)
        db.mark_plan_changes_seen(self.path)
        self.assertEqual(pc.unseen_changes(self.path), [])


class RevertTests(Base):
    def test_revert_puts_the_plan_back_exactly(self):
        before = self.state()
        self.faster_10k()
        pc.apply_automatic_changes(DAY, self.path)
        self.assertNotEqual(self.state(), before)
        message = pc.revert(self.changes()[0]["id"], self.path)
        self.assertIn("Reverted", message)
        self.assertEqual(self.state(), before)
        change = self.changes()[0]
        self.assertEqual(change["status"], "reverted")
        self.assertFalse(change["can_revert"])

    def test_a_reverted_change_is_not_made_again(self):
        self.faster_10k()
        pc.apply_automatic_changes(DAY, self.path)
        pc.revert(self.changes()[0]["id"], self.path)
        before = self.state()
        self.assertEqual(pc.apply_automatic_changes(DAY, self.path), 0)
        self.assertEqual(self.state(), before)

    def test_a_further_improvement_after_a_revert_is_a_new_change(self):
        self.faster_10k()
        pc.apply_automatic_changes(DAY, self.path)
        pc.revert(self.changes()[0]["id"], self.path)
        self.faster_10k(3000, "2026-12-10")
        self.assertEqual(pc.apply_automatic_changes(date(2026, 12, 11),
                                                    self.path), 1)

    def test_reverting_also_undoes_later_changes_built_on_it(self):
        before = self.state()
        self.faster_10k()
        pc.apply_automatic_changes(DAY, self.path)
        self.faster_10k(3000, "2026-12-10")
        pc.apply_automatic_changes(date(2026, 12, 11), self.path)
        first = self.changes()[-1]
        info = pc.revert_info(first["id"], self.path)
        self.assertEqual(len(info["also"]), 1)
        message = pc.revert(first["id"], self.path)
        self.assertIn("1 later change", message)
        self.assertEqual(self.state(), before)
        self.assertEqual({c["status"] for c in self.changes()}, {"reverted"})

    def test_reverting_the_latest_leaves_earlier_changes_alone(self):
        self.faster_10k()
        pc.apply_automatic_changes(DAY, self.path)
        after_first = self.state()
        self.faster_10k(3000, "2026-12-10")
        pc.apply_automatic_changes(date(2026, 12, 11), self.path)
        pc.revert(self.changes()[0]["id"], self.path)
        self.assertEqual(self.state(), after_first)
        self.assertEqual([c["status"] for c in self.changes()],
                         ["reverted", "applied"])

    def test_logged_runs_are_kept_and_stay_linked(self):
        monday = PLAN_START + timedelta(days=7)
        planned = next(w for w in self.workouts()
                       if w["date"] == "2026-11-24")
        log_id = self.log("2026-11-24", planned["workout_type"],
                          planned["distance_miles"] or 3.0)
        plan_store.link_logs_to_workouts(self.path)
        self.faster_10k(when="2026-11-29")
        pc.apply_automatic_changes(date(2026, 11, 30), self.path)
        change = [c for c in self.changes()
                  if c["trigger_type"] == "new_best_time"][0]
        pc.revert(change["id"], self.path)
        logs = db.get_run_logs(db_path=self.path)
        self.assertEqual([r["id"] for r in logs], [log_id])
        self.assertIsNotNone(logs[0]["workout_id"])

    def test_cannot_revert_twice_or_an_unknown_change(self):
        self.faster_10k()
        pc.apply_automatic_changes(DAY, self.path)
        cid = self.changes()[0]["id"]
        pc.revert(cid, self.path)
        with self.assertRaises(ValueError):
            pc.revert(cid, self.path)
        with self.assertRaises(ValueError):
            pc.revert(9999, self.path)

    def test_only_the_newest_changes_keep_their_stored_plan(self):
        snap = db.capture_plan_state(self.path)
        for i in range(db.KEEP_CHANGE_SNAPSHOTS + 3):
            db.add_plan_change(f"k{i}", "new_best_time", "t", "r", "{}", "{}",
                               "", snap, self.path)
        db.trim_plan_change_snapshots(db_path=self.path)
        flags = [c["can_revert"] for c in self.changes()]
        self.assertEqual(sum(flags), db.KEEP_CHANGE_SNAPSHOTS)
        oldest = self.changes()[-1]
        with self.assertRaises(ValueError):
            pc.revert(oldest["id"], self.path)


class ParseTests(Base):
    def test_parse_unpacks_the_lines_and_dates(self):
        self.faster_10k()
        pc.apply_automatic_changes(DAY, self.path)
        row = pc.parse(self.changes()[0])
        self.assertEqual(row["label"], "New fitness")
        self.assertTrue(row["before_lines"])
        self.assertTrue(row["after_lines"])
        self.assertEqual(len(row["created"]), 10)
        self.assertFalse(row["seen"])


if __name__ == "__main__":
    unittest.main()
