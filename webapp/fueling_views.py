"""
webapp/fueling_views.py - The Fueling pages.

One page shows three things: the recommended fueling for your upcoming long
runs, a form to log what you actually ate and drank, and the history. The
checking and the maths are fuellog.py and fueling.py ; this file only connects them to forms and pages.
"""

from flask import (Blueprint, abort, flash, redirect, render_template,
                   request, url_for)

import db
import fueling
import fuellog
import runlog
from webapp.helpers import db_path, today
from webapp.viewmodels import fueling_view

bp = Blueprint("fueling", __name__, url_prefix="/fueling")

GI_CHOICES = list(fuellog.GI_LEVELS.items())     # [(key, label), ...]

FIELDS = ("gels", "gel_carbs", "drink", "first", "fluids", "product",
          "notes", "change")


def _form_values(source):
    values = {name: source.get(name, "") for name in FIELDS}
    values["run"] = source.get("run", "")
    values["gi"] = source.get("gi", "none")
    values["electro"] = bool(source.get("electro"))
    return values


def _clean(run, values):
    return fuellog.validate_fuel_entry(
        run, values["gels"], values["gel_carbs"], values["drink"],
        values["first"], values["fluids"], values["electro"], values["gi"],
        values["product"], values["notes"], values["change"])


def _pick_run(run_text, view):
    """The run row for the chosen run id, only if it is in the allowed list."""
    allowed = {c["id"] for c in view["run_choices"]}
    try:
        run_id = int(run_text)
    except ValueError:
        return None
    if run_id not in allowed:
        return None
    return next((r for r in db.get_run_logs(db_path=db_path())
                 if r["id"] == run_id), None)


def _preview(values, view):
    run = _pick_run(values["run"], view)
    if run is None:
        return ""
    return fuellog.preview_text(run, values["gels"], values["gel_carbs"],
                                values["drink"], values["first"])


def _blank_log_form(view):
    """The 'log fueling' form as it starts out."""
    return _form_values({
        "gel_carbs": str(fuellog.DEFAULT_GEL_CARBS),
        "run": str(view["run_choices"][0]["id"])
        if view["run_choices"] else ""})


def _goal_form(view, source=None):
    """What the goal box shows: the saved goal, or what was just typed."""
    if source is None:
        return {"goal": str(view["goal"]["value"]),
                "mode": view["goal"]["mode"]}
    return {"goal": source.get("goal", ""),
            "mode": source.get("mode", fueling.DEFAULT_MODE)}


@bp.route("/goal", methods=["POST"])
def save_goal():
    """Save the fueling goal. Wrong input comes back with a message and what
    was typed; the saved goal stays as it was."""
    view = fueling_view(db_path(), today())
    try:
        goal, mode = fueling.validate_goal(request.form.get("goal", ""),
                                           request.form.get("mode", ""))
    except ValueError as problem:
        return render_template(
            "fueling.html", page="Fueling", h=view, gi_choices=GI_CHOICES,
            v=_blank_log_form(view), error="", preview="",
            goal_error=str(problem), gf=_goal_form(view, request.form),
            ov=None, open_date="")
    db.save_fuel_goal(goal, mode, db_path())
    flash(f"Fueling goal saved: {goal} g/h. Your upcoming plans use it.", "ok")
    return redirect(url_for("fueling.fueling_page") + "#goal")


@bp.route("/override", methods=["POST"])
def save_override():
    """
    Set (or clear) the fueling amount for ONE upcoming run. The run is named
    by its date and must be a run that needs fuel; anything else is refused.
    """
    view = fueling_view(db_path(), today())
    run_date = request.form.get("date", "")
    if fueling.workout_for_override(run_date, today(), db_path()) is None:
        flash("That run isn't in your fueling plan any more, so its amount "
              "wasn't changed.", "error")
        return redirect(url_for("fueling.fueling_page") + "#plan")
    if request.form.get("reset"):
        db.delete_fuel_override(run_date, db_path())
        flash(f"The run on {run_date} is back to the plan's own amount.", "ok")
        return redirect(url_for("fueling.fueling_page", open=run_date)
                        + "#plan")
    amount_text = request.form.get("amount", "")
    try:
        amount = fueling.validate_override(amount_text)
    except ValueError as problem:
        return render_template(
            "fueling.html", page="Fueling", h=view, gi_choices=GI_CHOICES,
            v=_blank_log_form(view), error="", preview="", goal_error="",
            gf=_goal_form(view),
            ov={"date": run_date, "text": amount_text,
                "message": str(problem)},
            open_date=run_date)
    db.delete_old_fuel_overrides(today().isoformat(), db_path())
    db.set_fuel_override(run_date, amount, db_path())
    flash(f"Saved: the run on {run_date} uses {amount} g/h.", "ok")
    return redirect(url_for("fueling.fueling_page", open=run_date) + "#plan")


@bp.route("/override/<run_date>/remove", methods=["POST"])
def remove_stale_override(run_date):
    """Forget a saved amount whose run is gone (the stale-amount list)."""
    db.delete_fuel_override(run_date, db_path())
    flash(f"The saved amount for {run_date} was removed.", "ok")
    return redirect(url_for("fueling.fueling_page") + "#plan")


@bp.route("", methods=["GET", "POST"])
def fueling_page():
    view = fueling_view(db_path(), today())
    error = ""
    if request.method == "POST":
        values = _form_values(request.form)
        run = _pick_run(values["run"], view)
        if run is None:
            error = ("Pick the run this fueling log is for. If the list is "
                     "empty, log a long run (or any run of 75+ minutes) on "
                     "the Training Log page first.")
        else:
            try:
                cleaned = _clean(run, values)
                fuellog.save_fuel_log(run["id"], cleaned, db_path())
            except ValueError as problem:
                error = str(problem)
            else:
                flash("Saved. Thanks, this helps tune your fueling plan.",
                      "ok")
                # Keep gel size and product for the next entry.
                return redirect(url_for(
                    "fueling.fueling_page", gel_carbs=values["gel_carbs"],
                    product=values["product"]) + "#log")
    else:
        values = _form_values({
            "gel_carbs": request.args.get("gel_carbs",
                                          str(fuellog.DEFAULT_GEL_CARBS)),
            "product": request.args.get("product", ""),
            "run": str(view["run_choices"][0]["id"])
            if view["run_choices"] else ""})
    return render_template("fueling.html", page="Fueling", v=values,
                           error=error, h=view, gi_choices=GI_CHOICES,
                           preview=_preview(values, view), goal_error="",
                           gf=_goal_form(view), ov=None,
                           open_date=request.args.get("open", ""))


def _find_log(log_id):
    return next((f for f in db.get_fueling_logs(db_path())
                 if f["id"] == log_id), None)


@bp.route("/edit/<int:log_id>", methods=["GET", "POST"])
def edit(log_id):
    log = _find_log(log_id)
    if log is None:
        flash("That fueling log no longer exists.", "error")
        return redirect(url_for("fueling.fueling_page"))
    view = fueling_view(db_path(), today(), editing_log_id=log_id)
    run = next((r for r in db.get_run_logs(db_path=db_path())
                if r["id"] == log["run_log_id"]), None)
    error = ""
    if request.method == "POST":
        values = _form_values(request.form)
        values["run"] = str(log["run_log_id"])       # the run can't change
        try:
            cleaned = _clean(run, values)
            fuellog.save_fuel_log(log["run_log_id"], cleaned, db_path())
        except ValueError as problem:
            error = str(problem)
        else:
            flash("Changes saved.", "ok")
            return redirect(url_for("fueling.fueling_page") + "#history")
    else:
        values = _form_values({
            "run": str(log["run_log_id"]),
            "gels": str(log["gels_taken"] or ""),
            "gel_carbs": f"{log['carbs_per_gel_g']:g}" if log["carbs_per_gel_g"]
            else str(fuellog.DEFAULT_GEL_CARBS),
            "drink": f"{log['drink_carbs_g']:g}" if log["drink_carbs_g"] else "",
            "first": "" if log["first_fuel_minute"] is None
            else str(log["first_fuel_minute"]),
            "fluids": "" if log["fluids_oz"] is None else f"{log['fluids_oz']:g}",
            "electro": log["used_electrolytes"], "gi": log["gi_rating"],
            "product": log["product"] or "", "notes": log["notes"] or "",
            "change": log["change_note"] or ""})
    run_label = next((c["label"] for c in view["run_choices"]
                      if c["id"] == log["run_log_id"]), "")
    return render_template("fueling_edit.html", page="Fueling", v=values,
                           error=error, gi_choices=GI_CHOICES,
                           run_label=run_label, seconds=log["run_duration_seconds"],
                           preview=_preview(values, view))


@bp.route("/delete/<int:log_id>", methods=["GET", "POST"])
def delete(log_id):
    log = _find_log(log_id)
    if log is None:
        flash("That fueling log no longer exists.", "error")
        return redirect(url_for("fueling.fueling_page"))
    if request.method == "POST":
        db.delete_fueling_log(log_id, db_path())
        flash("Fueling log deleted.", "ok")
        return redirect(url_for("fueling.fueling_page") + "#history")
    return render_template(
        "confirm.html", page="Fueling", title="Delete fueling log",
        message=f"Delete the fueling log for the run on {log['run_date']}? "
                "The run itself stays in your workout history.",
        action=url_for("fueling.delete", log_id=log_id),
        button="Delete fueling log", cancel=url_for("fueling.fueling_page"))
