"""
plan_changes.py - Changes the app makes to your plan on its own, with a log
and a Revert button. No web code.

THE IDEA
Your plan follows your fitness without waiting for you. Every page you open,
`apply_automatic_changes` asks proposals.detect what should change (new paces
after a better result, an easier week after missed runs, easier running when
your heart rate is up, new paces or an easier week after two weeks of
weekly scores outside the limits). Each one is carried out straight away, and before it
runs the whole plan is saved next to a log line saying what and why.

That saved copy is what makes Revert possible: reverting a change puts the
plan back exactly as it was before the change. Reverting also undoes any
LATER automatic changes (they were built on top of it), and the reverted
change never comes back by itself.

THE RULES
  * A change with a given key (for example "fitness:31.5") is made once, ever.
    A reverted change keeps its key, so it is not made again.
  * Changes you answered under the old approve/reject system (the proposals
    table) are respected: a rejected one is never made.
  * Only the newest KEEP_CHANGE_SNAPSHOTS changes can still be reverted.
  * Nothing here may break a page: anything that cannot be done right now
    (for example a goal switch that needs your confirmation) is skipped and
    tried again later.
"""

import json
from datetime import date

import db
import plan_store
import proposals

MAX_PER_CHECK = 4            # a check never chains more than this many changes


def _known_keys(db_path):
    """Keys that must not be made (again): changes already in the log
    (applied or reverted) and suggestions answered under the old system."""
    keys = {c["change_key"] for c in db.get_plan_changes(db_path)}
    for row in db.get_proposals(db_path=db_path):
        before = json.loads(row["before_json"] or "{}")
        if row["status"] != "pending" and before.get("key"):
            keys.add(before["key"])
    return keys


def _drop_old_pending(db_path):
    """Suggestions waiting under the old system are no longer needed: the
    app now makes those changes itself."""
    for row in db.get_proposals("pending", db_path):
        db.delete_proposal(row["id"], db_path)


def _carry_out(action, today, db_path):
    """Make one change. Returns a sentence saying what was done. Raises
    ValueError when it cannot be done right now."""
    kind = action.get("type")
    if kind == "update_paces":
        # snapshot=False: this log keeps its own copy, so the dashboard's
        # one-step Undo is not offered a second time.
        weeks = plan_store.generate_and_apply(today, db_path, snapshot=False)
        return (f"Your future plan ({weeks} weeks) was rebuilt with the new "
                "paces. Past, hand-edited and completed days were left "
                "alone.")
    if kind == "nudge_paces":
        # The weekly score asked for paces about 3% faster or slower: the
        # new offset is saved together with the rebuilt plan.
        weeks = plan_store.generate_and_apply(
            today, db_path, snapshot=False, score_offset=action["offset"])
        return (f"Your future plan ({weeks} weeks) was rebuilt with paces "
                "about 3% different. Past, hand-edited and completed days "
                "were left alone.")
    if kind == "edit_workouts":
        frozen = plan_store.frozen_dates(today, db_path)
        by_id = {w["id"]: w for w in db.get_workouts(db_path=db_path)}
        applied = 0
        for change in action["changes"]:
            workout = by_id.get(change["workout_id"])
            if workout is None or workout["date"] in frozen:
                continue
            plan_store.edit_workout(workout["id"], change["fields"], db_path)
            applied += 1
        if applied == 0:
            raise ValueError("Those days have already passed or were "
                             "changed by you.")
        return (f"{applied} workout{'s' if applied != 1 else ''} updated. "
                "You can still edit any day on the Plan tab.")
    raise ValueError("This change has nothing to apply.")


def apply_automatic_changes(today=None, db_path=db.DB_PATH):
    """
    Make every change that applies right now. Returns how many were made.
    A change can alter the plan the next one was worked out against (a
    rebuild replaces the workouts), so after each one the check starts again.
    """
    today = today or date.today()
    _drop_old_pending(db_path)
    made, skipped = 0, set()
    for _ in range(MAX_PER_CHECK):
        known = _known_keys(db_path) | skipped
        fresh = [c for c in proposals.detect(today, db_path)
                 if c["key"] not in known]
        if not fresh:
            break
        change = fresh[0]
        state = db.capture_plan_state(db_path)
        try:
            result = _carry_out(change["action"], today, db_path)
        except ValueError:
            skipped.add(change["key"])
            continue
        db.add_plan_change(
            change["key"], change["trigger_type"], change["title"],
            change["reason"], json.dumps({"lines": change["before_lines"]}),
            json.dumps({"lines": change["after_lines"]}), result, state,
            db_path)
        made += 1
    if made:
        db.trim_plan_change_snapshots(db_path=db_path)
    return made


# ---------------------------------------------------------------------------
# The log and Revert
# ---------------------------------------------------------------------------
def unseen_changes(db_path=db.DB_PATH):
    """Applied changes you have not looked at yet (newest first)."""
    return [c for c in db.get_plan_changes(db_path)
            if not c["seen"] and c["status"] == "applied"]


def _later_applied(change, db_path):
    """Applied changes made after `change` (they sit on top of it)."""
    return [c for c in db.get_plan_changes(db_path)
            if c["status"] == "applied"
            and (c["created_at"], c["id"]) > (change["created_at"],
                                              change["id"])]


def revert_info(change_id, db_path=db.DB_PATH):
    """What reverting would do: {"change", "also": [later changes that would
    be undone too]}. Raises ValueError when it cannot be reverted."""
    change = next((c for c in db.get_plan_changes(db_path)
                   if c["id"] == change_id), None)
    if change is None:
        raise ValueError("That change is no longer in the log.")
    if change["status"] == "reverted":
        raise ValueError("That change was already reverted.")
    if not change["can_revert"]:
        raise ValueError("That change is too old to revert: only the most "
                         f"recent {db.KEEP_CHANGE_SNAPSHOTS} are kept.")
    return {"change": change, "also": _later_applied(change, db_path)}


def revert(change_id, db_path=db.DB_PATH):
    """
    Put the plan back the way it was before this change, and mark it (and
    any later automatic changes) as reverted. Logged runs are untouched.
    Returns a sentence saying what happened.
    """
    info = revert_info(change_id, db_path)
    state = db.get_plan_change_snapshot(change_id, db_path)
    if state is None:
        raise ValueError("That change is too old to revert.")
    db.restore_plan_state(state, db_path)
    plan_store.link_logs_to_workouts(db_path)
    for change in [info["change"]] + info["also"]:
        db.mark_plan_change_reverted(change["id"], db_path)
    extra = len(info["also"])
    text = f"Reverted: \"{info['change']['title']}\"."
    if extra:
        text += (f" {extra} later change{'s' if extra != 1 else ''} made on "
                 "top of it " + ("were" if extra != 1 else "was")
                 + " undone too.")
    return text + " It won't be made again."


def parse(row):
    """A plan_changes row with its JSON unpacked, ready for the page."""
    before = json.loads(row["before_json"] or "{}")
    after = json.loads(row["after_json"] or "{}")
    return {
        "id": row["id"],
        "label": proposals.TRIGGER_LABELS.get(row["trigger_type"],
                                              row["trigger_type"]),
        "title": row["title"], "reason": row["reason"],
        "result": row["result"] or "",
        "status": row["status"], "can_revert": bool(row["can_revert"]),
        "seen": bool(row["seen"]),
        "created": (row["created_at"] or "")[:10],
        "reverted": (row["reverted_at"] or "")[:10],
        "before_lines": before.get("lines", []),
        "after_lines": after.get("lines", []),
    }
