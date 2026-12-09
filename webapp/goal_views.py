"""
webapp/goal_views.py - The Goals page: what you are training for.

Add race goals (any distance) and "maintain my fitness" goals, change them as
your plans change, and see which one your training plan follows right now.
goals.py holds the rules; this file is just the screens and forms.
"""

from datetime import date

from flask import (Blueprint, flash, redirect, render_template, request,
                   url_for)

import db
import fitness
import goals
import plan_store
from webapp.helpers import db_path, today

bp = Blueprint("goals", __name__, url_prefix="/goals")

FORM_KEYS = ("kind", "name", "distance", "custom_miles", "date", "time",
             "weekly", "downhill")


def _blank_form(kind="race"):
    return {"kind": kind, "name": "", "distance": "Marathon",
            "custom_miles": "", "date": "", "time": "", "weekly": "",
            "downhill": ""}


def _form_from_goal(goal):
    """Fill the form with an existing goal's values (for editing)."""
    form = _blank_form(goal["kind"])
    form["name"] = goal["name"]
    if goal["kind"] == "maintain":
        form["weekly"] = (f"{goal['target_weekly_miles']:g}"
                          if goal["target_weekly_miles"] else "")
        return form
    label = goal["distance_label"]
    if label in goals.GOAL_DISTANCES:
        form["distance"] = label
    else:
        form["distance"] = goals.CUSTOM
        form["custom_miles"] = f"{goal['distance_miles']:g}"
    form["date"] = goal["race_date"]
    form["time"] = (fitness.format_time(goal["goal_time_seconds"])
                    if goal["goal_time_seconds"] else "")
    form["downhill"] = "1" if goal["downhill"] else ""
    return form


def _read_form():
    form = {key: request.form.get(key, "").strip() for key in FORM_KEYS}
    form["downhill"] = "1" if request.form.get("downhill") else ""
    return form


def _check(form, allow_past=False):
    return goals.validate_goal_entry(
        form["kind"], form["name"], form["distance"], form["custom_miles"],
        form["date"], form["time"], form["weekly"], bool(form["downhill"]),
        today(), allow_past=allow_past)


def _goal_rows(all_goals, roles):
    """What the list shows for each goal."""
    rows = []
    now = today()
    for goal in all_goals:
        role = roles.get(goal["id"])
        if goal["kind"] == "race":
            days = (date.fromisoformat(goal["race_date"]) - now).days
            what = goal["distance_label"] \
                if goal["distance_label"] not in (None, goals.CUSTOM) \
                else goals.distance_name(goal["distance_miles"])
            when = date.fromisoformat(goal["race_date"]).strftime(
                "%a %b %d, %Y").replace(" 0", " ")
            countdown = (f"{days} days" if days > 1 else
                         "tomorrow" if days == 1 else
                         "today" if days == 0 else "finished")
            time = (fitness.format_time(goal["goal_time_seconds"])
                    if goal["goal_time_seconds"] else "no goal time")
        else:
            what = "Maintain fitness"
            when = "ongoing"
            countdown = ""
            weekly = goal["target_weekly_miles"]
            time = f"{weekly:g} mi/week" if weekly else "mileage from your recent running"
        rows.append({
            "id": goal["id"], "name": goal["name"], "kind": goal["kind"],
            "what": what, "when": when, "countdown": countdown, "time": time,
            "role": role, "role_text": goals.ROLE_TEXT.get(role, ""),
            "is_priority": role == goals.PRIORITY,
            "archived": goal["status"] == "archived",
        })
    return rows


def _maintain_hint():
    logs = db.get_run_logs(db_path=db_path())
    weeks = goals.recent_weekly_miles(logs, today())
    suggested = goals.suggest_weekly_miles(logs, today())
    if suggested is None:
        return {"suggested": None,
                "text": "Log a couple of weeks of runs and a weekly mileage "
                        "will be suggested from them. Until then "
                        f"{goals.DEFAULT_MAINTAIN_MILES:g} miles a week is "
                        "used."}
    detail = ", ".join(f"{miles:.0f}" for _, miles in weeks)
    return {"suggested": suggested,
            "text": f"Your last {len(weeks)} full weeks were {detail} miles, "
                    f"so about {suggested:g} miles a week keeps you where "
                    "you are."}


def _page(form=None, error="", editing=None):
    all_goals = sorted(
        db.get_goals(db_path()),
        key=lambda g: (g["kind"] != "race", g["race_date"] or "", g["id"]))
    roles = goals.classify(all_goals, today())
    rows = _goal_rows(all_goals, roles)
    target = goals.view_target(db_path(), today())
    active = [r for r in rows if not r["archived"]]
    archived = [r for r in rows if r["archived"]]
    return render_template(
        "goals.html", page="Goals", rows=active, archived=archived,
        form=form or _blank_form(), error=error, editing=editing,
        target=target, hint=_maintain_hint(),
        distances=list(goals.GOAL_DISTANCES) + [goals.CUSTOM],
        window=goals.TUNE_UP_WINDOW_DAYS)


@bp.route("", methods=["GET"])
def goals_page():
    kind = request.args.get("kind")
    form = _blank_form(kind if kind in ("race", "maintain") else "race")
    return _page(form)


def _after_change(role_before_ids, goal_id):
    """Re-plan if the change reaches the plan, and say what happened."""
    roles_now = goals.classify(db.get_goals(db_path()), today())
    reaches = {goals.PRIORITY, goals.TUNE_UP_ADJUSTS}
    changed = (roles_now.get(goal_id) in reaches
               or role_before_ids.get(goal_id) in reaches)
    outcome = plan_store.follow_goals(today(), db_path(),
                                      changed=goal_id if changed else None)
    if outcome:
        flash(*outcome)


def _finish():
    """Back to the Goals page, unless the plan now needs a decision about
    switching goals: then go straight to that question."""
    mismatch = plan_store.plan_mismatch(today(), db_path())
    if plan_store.switch_needs_confirmation(mismatch, today()):
        return redirect(url_for("plan.switch"))
    return redirect(url_for("goals.goals_page"))


@bp.route("/add", methods=["POST"])
def add():
    form = _read_form()
    try:
        fields = _check(form)
    except ValueError as problem:
        return _page(form, str(problem)), 400
    before = goals.classify(db.get_goals(db_path()), today())
    goal_id = db.add_goal(
        fields["name"], fields["kind"], fields["distance_label"],
        fields["distance_miles"], fields["race_date"],
        fields["goal_time_seconds"], fields["target_weekly_miles"],
        fields["downhill"], db_path=db_path())
    flash(f"Added \"{fields['name']}\".", "ok")
    _after_change(before, goal_id)
    return _finish()


def _get_or_404(goal_id):
    goal = db.get_goal(goal_id, db_path())
    if goal is None:
        flash("That goal no longer exists.", "error")
    return goal


@bp.route("/<int:goal_id>/edit", methods=["GET", "POST"])
def edit(goal_id):
    goal = _get_or_404(goal_id)
    if goal is None:
        return redirect(url_for("goals.goals_page"))
    if request.method == "GET":
        return _page(_form_from_goal(goal), editing=goal)
    form = _read_form()
    form["kind"] = goal["kind"]               # a goal can't change kind
    try:
        fields = _check(form, allow_past=True)
    except ValueError as problem:
        return _page(form, str(problem), editing=goal), 400
    before = goals.classify(db.get_goals(db_path()), today())
    db.update_goal(goal_id, db_path=db_path(), **fields)
    flash(f"Saved \"{fields['name']}\".", "ok")
    _after_change(before, goal_id)
    return _finish()


@bp.route("/<int:goal_id>/archive", methods=["POST"])
def archive(goal_id):
    return _set_status(goal_id, "archived", "Archived")


@bp.route("/<int:goal_id>/restore", methods=["POST"])
def restore(goal_id):
    return _set_status(goal_id, "active", "Restored")


def _set_status(goal_id, status, word):
    goal = _get_or_404(goal_id)
    if goal is not None:
        before = goals.classify(db.get_goals(db_path()), today())
        db.update_goal(goal_id, db_path=db_path(), status=status)
        flash(f"{word} \"{goal['name']}\".", "ok")
        _after_change(before, goal_id)
    return _finish()


@bp.route("/<int:goal_id>/delete", methods=["GET", "POST"])
def delete(goal_id):
    goal = _get_or_404(goal_id)
    if goal is None:
        return redirect(url_for("goals.goals_page"))
    if request.method == "POST":
        before = goals.classify(db.get_goals(db_path()), today())
        db.delete_goal(goal_id, db_path())
        flash(f"Deleted \"{goal['name']}\".", "ok")
        _after_change(before, goal_id)
        return _finish()
    return render_template(
        "confirm.html", page="Goals", title="Delete this goal?",
        message=(f"\"{goal['name']}\" will be removed. Workouts you already "
                 "did stay in your history. (Archiving instead keeps the "
                 "goal on file without it affecting your plan.)"),
        action=url_for("goals.delete", goal_id=goal_id), button="Delete goal",
        cancel=url_for("goals.goals_page"))
