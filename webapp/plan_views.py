"""
webapp/plan_views.py - The Plan pages: view a week, edit a day, swap two
days, make a rest day, set up a week, and build/rebuild the plan.

How forms work here (no JavaScript needed):
  * A page with a form is shown by a GET route.
  * Pressing the form's button sends a POST to a route that checks what you
    typed (using the planedit.py checks), saves
    it, then REDIRECTS back to the plan. Redirecting after a POST means
    pressing your browser's reload button can't submit the form twice.
  * flash("...") stores a one-time message that the next page displays.
  * If the check fails, the form is shown again with what you typed and the
    reason, and nothing is saved.
"""

from datetime import date, timedelta

from flask import (Blueprint, flash, redirect, render_template, request,
                   url_for)

import db
import goals
import plan_store
import planedit
import timeoff
from webapp.helpers import db_path, today, week_number_for
from webapp.viewmodels import plan_week_view, short_date

bp = Blueprint("plan", __name__, url_prefix="/plan")

LABEL_TO_KEY = {label: key for key, label in planedit.PLAN_TYPES.items()}


def _back_to_week(week_number):
    return redirect(url_for("plan.plan_page", week=week_number))


def _find_workout(workout_id):
    for workout in db.get_workouts(db_path=db_path()):
        if workout["id"] == workout_id:
            return workout
    return None


def _week_of(workout):
    return week_number_for(db.get_plan_weeks(db_path()), workout["date"])


# ---------------------------------------------------------------------------
# The plan itself
# ---------------------------------------------------------------------------
@bp.route("")
def plan_page():
    raw = request.args.get("week", "").strip()
    week_number = int(raw) if raw.isdigit() else (raw or None)
    view = plan_week_view(db_path(), week_number, today())
    return render_template("plan.html", page="Plan", v=view,
                           follow=_follow_info())


def _follow_info():
    """One line about what this plan is for, plus any short-notice note."""
    target = goals.view_target(db_path(), today())
    info = {"kind": target["kind"], "name": target["name"], "note": "",
            "line": ""}
    if target["goal"] is None:
        return info
    if target["kind"] == "maintain":
        settings = plan_store.plan_settings(target, today(), db_path())
        source = {"goal": "your target", "recent": "your recent running",
                  "default": "a starting default"}[settings["source"]]
        info["line"] = (f"Maintaining fitness: about "
                        f"{settings['weekly_miles']:g} miles a week, from "
                        f"{source}. One quality run, a long run and easy "
                        "miles each week.")
        return info
    when = target["race_date"].strftime("%b %d, %Y").replace(" 0", " ")
    info["line"] = f"Training for {target['name']} ({target['label']}, {when})."
    if plan_store.plan_is_short_notice(target, today(), db_path()):
        info["note"] = (
            f"This race is closer than a full {target['label']} build "
            "needs, so this is a short-notice plan: steady weeks at your "
            "current mileage, a lighter week, then race week.")
    return info


@bp.route("/generate", methods=["POST"])
def generate():
    try:
        weeks = plan_store.generate_and_apply(today=today(),
                                              db_path=db_path())
    except plan_store.SwitchNeedsConfirmation:
        return redirect(url_for("plan.switch"))
    except ValueError as error:
        flash(str(error), "error")
        return redirect(url_for("plan.plan_page"))
    flash(f"Your {weeks}-week plan is ready.", "ok")
    return redirect(url_for("plan.plan_page"))


@bp.route("/rebuild", methods=["GET", "POST"])
def rebuild():
    if request.method == "POST":
        return generate()
    return render_template(
        "confirm.html", page="Plan", title="Rebuild future plan",
        message=("This rebuilds every FUTURE workout using your latest "
                 "fitness, so paces will update. Kept exactly as they are: "
                 "past days, completed workouts, any day you changed "
                 "(marked *), and your weekly setup choices."),
        action=url_for("plan.rebuild"), button="Rebuild future plan",
        cancel=url_for("plan.plan_page"))


@bp.route("/switch", methods=["GET", "POST"])
def switch():
    """Ask before the plan moves from one live goal to another."""
    mismatch = plan_store.plan_mismatch(today(), db_path())
    if not plan_store.switch_needs_confirmation(mismatch, today()):
        flash("Your plan already follows your priority goal.", "ok")
        return redirect(url_for("plan.plan_page"))
    target, old = mismatch["target"], mismatch["old"]
    if request.method == "POST":
        try:
            plan_store.generate_and_apply(today(), db_path(), confirmed=True)
        except ValueError as error:
            flash(str(error), "error")
            return redirect(url_for("plan.plan_page"))
        flash(f"Your plan now follows \"{target['name']}\". You can undo "
              "this for the next two weeks.", "ok")
        return redirect(url_for("plan.plan_page"))
    when = (target["race_date"].strftime("%b %d, %Y").replace(" 0", " ")
            if target["race_date"] else "")
    return render_template(
        "confirm.html", page="Plan", title="Switch your training plan?",
        message=(f"\"{target['name']}\""
                 + (f" ({target['label']}, {when})" if when else "")
                 + f" is now your priority goal, but your plan still follows "
                 f"\"{old['name']}\"."),
        points=[
            "A new plan is built for the new goal from your current fitness.",
            "Everything you already ran stays in your history, and you can "
            "still browse the old plan's weeks.",
            "The old plan's future workouts and weekly setups are put away.",
            "Afterwards an Undo button brings the old plan back, for two "
            "weeks.",
            f"If you choose Keep, nothing changes and \"{old['name']}\" "
            "stays your plan (you can switch any time from this page)."],
        action=url_for("plan.switch"), button="Switch plan",
        cancel=url_for("plan.plan_page"), cancel_label="Keep my current plan")


def _time_off_form(source=None):
    source = source or {}
    start = today()
    return {"kind": source.get("kind", "sick"),
            "start": source.get("start", start.isoformat()),
            "end": source.get("end", (start + timedelta(days=2)).isoformat())}


def _time_off_page(form, error=""):
    periods = [dict(p, text=timeoff.describe(p, today()))
               for p in db.get_time_off(db_path())
               if timeoff.last_affected(p) >= today()]
    return render_template("time_off.html", page="Plan", f=form, error=error,
                           kinds=timeoff.KINDS, periods=periods)


@bp.route("/time-off", methods=["GET", "POST"])
def time_off():
    """Mark days as sick / traveling / a break; the plan works around them."""
    if request.method == "GET":
        return _time_off_page(_time_off_form())
    form = _time_off_form({"kind": request.form.get("kind", ""),
                           "start": request.form.get("start", ""),
                           "end": request.form.get("end", "")})
    try:
        message = plan_store.add_time_off(form["kind"], form["start"],
                                          form["end"], today(), db_path())
    except ValueError as problem:
        return _time_off_page(form, str(problem)), 400
    flash(message, "ok")
    return redirect(url_for("plan.plan_page"))


@bp.route("/time-off/<int:period_id>/cancel", methods=["POST"])
def time_off_cancel(period_id):
    flash(plan_store.cancel_time_off(period_id, today(), db_path()), "ok")
    return redirect(url_for("plan.time_off"))


@bp.route("/undo", methods=["GET", "POST"])
def undo():
    """Bring back the plan as it was before the last change."""
    info = plan_store.undo_info(today(), db_path())
    if info is None:
        flash("There is nothing to undo.", "error")
        return redirect(url_for("plan.plan_page"))
    if request.method == "POST":
        plan_store.undo_plan(db_path())
        flash("Your previous plan is back.", "ok")
        return redirect(url_for("plan.plan_page"))
    return render_template(
        "confirm.html", page="Plan", title="Undo the plan change?",
        message=(f"Your plan was {info['summary']} on "
                 f"{info['date'].strftime('%b %d').replace(' 0', ' ')}. "
                 "Undo puts the plan back exactly as it was just before."),
        points=["Your logged runs are never touched.",
                "Plan edits you made since then (swapped days, rest days, "
                "weekly setups) are lost.",
                "Your goals stay as they are, so if another goal is now the "
                "priority you will be asked about switching again."],
        action=url_for("plan.undo"), button="Undo",
        cancel=url_for("plan.plan_page"), cancel_label="Keep the new plan")


@bp.route("/undo/dismiss", methods=["POST"])
def undo_dismiss():
    db.delete_plan_snapshot(db_path())
    return redirect(request.referrer or url_for("plan.plan_page"))


# ---------------------------------------------------------------------------
# One day: edit, swap, rest
# ---------------------------------------------------------------------------
def _edit_form_values(workout):
    import fitness
    return {
        "type": planedit.PLAN_TYPES.get(workout["workout_type"], ""),
        "distance": (f"{workout['distance_miles']:g}"
                     if workout["distance_miles"] else ""),
        "pace": (fitness.format_pace(workout["target_pace_secs"])
                 if workout["target_pace_secs"] else ""),
        "description": workout["description"] or "",
    }


@bp.route("/edit/<int:workout_id>", methods=["GET", "POST"])
def edit(workout_id):
    workout = _find_workout(workout_id)
    if workout is None:
        flash("That workout no longer exists.", "error")
        return redirect(url_for("plan.plan_page"))
    day = date.fromisoformat(workout["date"])
    values, error = _edit_form_values(workout), ""

    if request.method == "POST":
        values = {"type": request.form.get("type", ""),
                  "distance": request.form.get("distance", ""),
                  "pace": request.form.get("pace", ""),
                  "description": request.form.get("description", "")}
        try:
            fields = planedit.validate_workout_edit(
                LABEL_TO_KEY.get(values["type"], ""), values["distance"],
                values["pace"], values["description"],
                old_type=workout["workout_type"],
                old_description=workout["description"])
            plan_store.edit_workout(workout_id, fields, db_path())
        except ValueError as problem:
            error = str(problem)
        else:
            flash(f"Saved {day:%A, %b} {day.day}.", "ok")
            return _back_to_week(_week_of(workout))

    return render_template(
        "plan_edit.html", page="Plan", workout=workout, v=values,
        error=error, heading=f"Edit {day:%A, %b} {day.day}",
        types=list(planedit.PLAN_TYPES.values()),
        back=url_for("plan.plan_page", week=_week_of(workout)))


@bp.route("/swap/<int:workout_id>", methods=["GET", "POST"])
def swap(workout_id):
    workout = _find_workout(workout_id)
    if workout is None:
        flash("That workout no longer exists.", "error")
        return redirect(url_for("plan.plan_page"))
    week_number = _week_of(workout)
    weeks = db.get_plan_weeks(db_path())
    week = next(w for w in weeks if w["week_number"] == week_number)
    start = week["start_date"]
    end = date.fromordinal(date.fromisoformat(start).toordinal() + 6)
    choices = []
    for other in db.get_workouts(start, end.isoformat(), db_path()):
        if other["id"] == workout_id:
            continue
        kind = planedit.PLAN_TYPES.get(other["workout_type"],
                                       other["workout_type"])
        choices.append({"id": other["id"],
                        "label": f"{short_date(date.fromisoformat(other['date']))}"
                                 f" – {kind}"})
    error = ""
    if request.method == "POST":
        other_id = request.form.get("other", type=int)
        if other_id not in {c["id"] for c in choices}:
            error = "Pick a day to swap with."
        else:
            try:
                plan_store.swap_workouts(workout_id, other_id, db_path())
            except ValueError as problem:
                error = str(problem)
            else:
                flash("Swapped. Both days are marked as changed by you.",
                      "ok")
                return _back_to_week(week_number)
    kind = planedit.PLAN_TYPES.get(workout["workout_type"],
                                   workout["workout_type"])
    return render_template(
        "plan_swap.html", page="Plan", choices=choices, error=error,
        heading=f"Swap {short_date(date.fromisoformat(workout['date']))} "
                f"({kind}) with…",
        back=url_for("plan.plan_page", week=week_number))


@bp.route("/rest/<int:workout_id>", methods=["GET", "POST"])
def rest(workout_id):
    workout = _find_workout(workout_id)
    if workout is None:
        flash("That workout no longer exists.", "error")
        return redirect(url_for("plan.plan_page"))
    week_number = _week_of(workout)
    if request.method == "POST":
        try:
            plan_store.make_rest_day(workout_id, db_path())
        except ValueError as problem:
            flash(str(problem), "error")
        else:
            flash("Made a rest day.", "ok")
        return _back_to_week(week_number)
    return render_template(
        "confirm.html", page="Plan", title="Make rest day",
        message="Turn this day into a rest day? You can edit it again "
                "later if you change your mind.",
        action=url_for("plan.rest", workout_id=workout_id),
        button="Make rest day",
        cancel=url_for("plan.plan_page", week=week_number))


# ---------------------------------------------------------------------------
# Weekly setup
# ---------------------------------------------------------------------------
@bp.route("/setup/<int:week_number>", methods=["GET", "POST"])
def setup(week_number):
    weeks = db.get_plan_weeks(db_path())
    week = next((w for w in weeks if w["week_number"] == week_number), None)
    if week is None:
        flash("That week isn't in the plan.", "error")
        return redirect(url_for("plan.plan_page"))

    saved = db.get_week_setups(db_path()).get(week_number)
    run_days = saved["run_days"] if saved else None
    values = {
        "day": planedit.DAY_NAMES[week["long_run_day"]
                                  if week["long_run_day"] is not None else 5],
        "days": "Automatic" if run_days is None else f"{run_days} days",
        "later": False,
    }
    error, preview, can_apply = "", [], False

    # GET shows the current preview; POST with "preview" or "apply" acts on it.
    if request.method == "POST":
        values = {"day": request.form.get("day", ""),
                  "days": request.form.get("days", ""),
                  "later": request.form.get("later") == "on"}
    try:
        long_day, run_days = planedit.parse_week_setup_choice(
            values["day"], values["days"])
        if request.method == "POST" and request.form.get("action") == "apply":
            result = plan_store.apply_week_setup(
                week_number, long_day, run_days, values["later"],
                today=today(), db_path=db_path())
            flash("Weekly setup applied.", "ok")
            for number, reason in result["weeks_skipped"]:
                skipped = next((w for w in db.get_plan_weeks(db_path())
                                if w["week_number"] == number), None)
                name = (planedit.week_range(skipped["start_date"])
                        if skipped else "A later week")
                flash(f"{name} was skipped: {reason}", "error")
            return _back_to_week(week_number)
        days = plan_store.preview_week_setup(
            week_number, long_day, run_days, values["later"],
            today=today(), db_path=db_path())
        preview = [planedit.preview_line(d) for d in days]
        can_apply = True
    except ValueError as problem:
        error = str(problem)

    return render_template(
        "plan_setup.html", page="Plan", week=week,
        week_text=planedit.week_range(week["start_date"]), v=values, error=error,
        preview=preview, can_apply=can_apply,
        day_names=planedit.DAY_NAMES, days_labels=planedit.RUN_DAYS_LABELS,
        back=url_for("plan.plan_page", week=week_number))
