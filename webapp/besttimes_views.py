"""
webapp/besttimes_views.py - The Best Times page: add and delete race results,
and see the fitness score, predicted half-marathon time and training paces
they produce (all worked out by fitness.py).
"""

from datetime import date

from flask import (Blueprint, flash, redirect, render_template, request,
                   url_for)

import db
import results
import fitness
import goals
import weather_adjust
from webapp.helpers import db_path, today
from webapp.viewmodels import best_times_view

bp = Blueprint("besttimes", __name__, url_prefix="/best-times")


def _remember_fitness():
    """Store the current fitness score on the profile, as the desktop app did."""
    target = goals.view_target(db_path(), today())
    summary = fitness.fitness_summary(
        results.fitness_results(db_path(), today()), target["goal_seconds"],
        target["miles"])
    db.update_vdot(summary.get("vdot"), db_path())


def _check(values):
    """Validate the add form. Returns (label, miles, seconds, day, temp_f) or
    raises ValueError."""
    label = values["distance"]
    if label not in fitness.DISTANCES:
        raise ValueError("Choose a distance.")
    miles = fitness.DISTANCES[label]
    seconds = fitness.parse_time(values["time"])
    fitness.validate_result(seconds, miles)
    try:
        day = date.fromisoformat(values["date"].strip())
    except ValueError:
        raise ValueError("Enter the date like 2026-10-18.") from None
    if day > today():
        raise ValueError("A result can't be dated in the future.")
    return label, miles, seconds, day, weather_adjust.parse_temperature(
        values["temp"])


@bp.route("", methods=["GET", "POST"])
def best_times_page():
    error = ""
    values = {"distance": "Marathon", "time": "", "date": today().isoformat(),
              "temp": "", "notes": ""}
    if request.method == "POST":
        values = {key: request.form.get(key, "") for key in values}
        try:
            label, miles, seconds, day, temp_f = _check(values)
        except ValueError as problem:
            error = str(problem)
        else:
            db.add_best_time(label, miles, seconds, day.isoformat(),
                             notes=values["notes"].strip() or None,
                             db_path=db_path(), temp_f=temp_f)
            _remember_fitness()
            flash(f"Added {label} in {fitness.format_time(seconds)}.", "ok")
            return redirect(url_for("besttimes.best_times_page"))
    return render_template("best_times.html", page="Best Times", v=values,
                           error=error, d=best_times_view(db_path(), today()))


@bp.route("/delete/<int:result_id>", methods=["GET", "POST"])
def delete(result_id):
    result = next((r for r in db.get_best_times(db_path())
                   if r["id"] == result_id), None)
    if result is None:
        flash("That result no longer exists.", "error")
        return redirect(url_for("besttimes.best_times_page"))
    if request.method == "POST":
        db.delete_best_time(result_id, db_path())
        _remember_fitness()
        flash("Result deleted.", "ok")
        return redirect(url_for("besttimes.best_times_page"))
    return render_template(
        "confirm.html", page="Best Times", title="Delete result",
        message=f"Delete the {result['distance_label']} result of "
                f"{fitness.format_time(result['time_seconds'])} on "
                f"{result['date']}? Your fitness score and plan suggestions "
                f"will update.",
        action=url_for("besttimes.delete", result_id=result_id),
        button="Delete result", cancel=url_for("besttimes.best_times_page"))
