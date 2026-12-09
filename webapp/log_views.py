"""
webapp/log_views.py - The Training Log pages: browse past runs, add one by
hand, edit it, delete it.

The checking of what you typed is done by runlog.validate_run_entry (plain Python,
no web code). It raises ValueError with a friendly message;
we show that message above the form and keep what you typed.
"""

import secrets

from flask import (Blueprint, flash, redirect, render_template, request,
                   url_for)

import activity_import
import db
import fuellog
import plan_store
import run_browser
import runlog
from webapp.helpers import db_path, today
from webapp.viewmodels import log_history_view, strava_view

bp = Blueprint("log", __name__, url_prefix="/log")

TYPE_CHOICES = list(runlog.WORKOUT_TYPES.items())      # [(key, label), ...]


def _form_values(source):
    return {"date": source.get("date", ""), "type": source.get("type", "easy"),
            "distance": source.get("distance", ""),
            "time": source.get("time", ""), "hr": source.get("hr", ""),
            "temp": source.get("temp", ""),
            "notes": source.get("notes", "")}


def _clean(values):
    return runlog.validate_run_entry(
        values["date"], values["type"], values["distance"], values["time"],
        values["hr"], values["notes"], today=today(),
        temp_text=values["temp"])


def _save_run(cleaned):
    """Save one checked run and return (the message to show, the run's id)."""
    run_id = db.add_run_log(**cleaned, db_path=db_path())
    # Count it for that day's planned workout (if the plan has one and this
    # is the closest run to it), so the plan shows the day as done.
    plan_store.link_logs_to_workouts(db_path())
    message = "Saved. Nice work!"
    if cleaned["workout_type"] == "race":
        message += " Race runs count toward your fitness score."
    if fuellog.is_fuelable(cleaned):
        message += (" This was a long one: add what you ate and drank on "
                    "the Fueling page.")
    return message, run_id


@bp.route("/quick", methods=["POST"])
def quick():
    """Log today's run from the dashboard. If something is wrong, open the
    full form with what was typed so it can be fixed."""
    values = _form_values(dict(request.form, date=today().isoformat()))
    try:
        cleaned = _clean(values)
    except ValueError as problem:
        flash(str(problem), "error")
        return redirect(url_for("log.log_page", date=values["date"],
                                type=values["type"],
                                distance=values["distance"],
                                time=values["time"], temp=values["temp"]))
    flash(_save_run(cleaned)[0], "ok")
    return redirect(url_for("main.dashboard_page"))


def _int_arg(name, default=None):
    value = request.args.get(name, "")
    return int(value) if value.isdigit() else default


@bp.route("", methods=["GET", "POST"])
def log_page():
    """Your past runs (filter, search, sort, totals) with "Add a run" tucked
    away at the top. ?run=7 jumps to run 7 (the Plan page links here)."""
    error = ""
    adding = False                       # open the "Add a run" box?
    if request.method == "POST":
        values = _form_values(request.form)
        try:
            cleaned = _clean(values)
        except ValueError as problem:
            error = str(problem)
            adding = True
        else:
            message, run_id = _save_run(cleaned)
            flash(message, "ok")
            return redirect(url_for("log.log_page", run=run_id)
                            + f"#run-{run_id}")
    else:
        prefilled = any(request.args.get(k) for k in
                        ("type", "distance", "time", "temp"))
        adding = prefilled or request.args.get("add") == "1"
        values = _form_values({"date": request.args.get("date",
                                                        today().isoformat()),
                               "type": request.args.get("type", "easy"),
                               "distance": request.args.get("distance", ""),
                               "time": request.args.get("time", ""),
                               "temp": request.args.get("temp", "")})
    history = log_history_view(
        db_path(), today(), filters=run_browser.parse_filters(request.args),
        page=_int_arg("page", 1), focus=_int_arg("run"))
    if history["focus_missing"]:
        flash("That run is no longer in your log.", "info")
    return render_template("log.html", page="Training Log", v=values,
                           error=error, types=TYPE_CHOICES, h=history,
                           adding=adding or bool(error),
                           strava=strava_view(db_path()))


MAX_IMPORT_LINES = 800
TYPE_BY_NAME = {**{key: key for key in runlog.WORKOUT_TYPES},
                **{label.lower(): key
                   for key, label in runlog.WORKOUT_TYPES.items()}}


def parse_import(text, today_date):
    """
    Read pasted lines like  2026-03-14, easy, 5.2, 48:30, 150, felt good
    (date, type, miles, time, then optional heart rate and notes; commas or
    tabs). A first line that starts with "date" is skipped. Returns
    (entries, problems): problems is a list of "Line 3: ..." messages, and
    when there are any nothing should be saved.
    """
    entries, problems = [], []
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(lines) > MAX_IMPORT_LINES:
        return [], [f"That is {len(lines)} lines. Paste at most "
                    f"{MAX_IMPORT_LINES} at a time."]
    for number, line in enumerate(lines, start=1):
        parts = [p.strip() for p in (line.split("\t") if "\t" in line
                                     else line.split(","))]
        if number == 1 and parts[0].lower().startswith("date"):
            continue
        if len(parts) < 4:
            problems.append(f"Line {number}: need date, type, miles and "
                            "time, separated by commas.")
            continue
        kind = TYPE_BY_NAME.get(parts[1].lower())
        if kind is None:
            problems.append(f"Line {number}: \"{parts[1]}\" isn't a "
                            "workout type (easy, long, tempo, intervals, "
                            "race, cross, strength).")
            continue
        hr = parts[4] if len(parts) > 4 else ""
        notes = ", ".join(parts[5:]) if len(parts) > 5 else ""
        try:
            entries.append(runlog.validate_run_entry(
                parts[0], kind, parts[2], parts[3], hr, notes,
                today=today_date))
        except ValueError as problem:
            problems.append(f"Line {number}: {problem}")
    return entries, problems


@bp.route("/import", methods=["GET", "POST"])
def import_runs():
    text, error = "", ""
    if request.method == "POST":
        text = request.form.get("runs", "")
        entries, problems = parse_import(text, today())
        if problems:
            error = "Nothing was saved. " + " ".join(problems[:8])
            if len(problems) > 8:
                error += f" (and {len(problems) - 8} more)"
        elif not entries:
            error = "Paste at least one run."
        else:
            have = {(l["date"], l["workout_type"], l["distance_miles"],
                     l["duration_seconds"])
                    for l in db.get_run_logs(db_path=db_path())}
            added = skipped = 0
            for entry in entries:
                key = (entry["date"], entry["workout_type"],
                       entry["distance_miles"], entry["duration_seconds"])
                if key in have:
                    skipped += 1
                    continue
                have.add(key)
                db.add_run_log(**entry, db_path=db_path())
                added += 1
            plan_store.link_logs_to_workouts(db_path())
            message = f"Added {added} run{'s' if added != 1 else ''}."
            if skipped:
                message += f" Skipped {skipped} already logged."
            message += (" Races you logged count toward your fitness "
                        "score, and your recent weeks set the mileage a "
                        "new plan starts from. Use Rebuild future plan on "
                        "the Plan tab to bring the plan up to date.")
            flash(message, "ok")
            return redirect(url_for("log.log_page"))
    return render_template("log_import.html", page="Training Log", text=text,
                           error=error, limit=MAX_IMPORT_LINES)


def _find_log(log_id):
    return next((l for l in db.get_run_logs(db_path=db_path())
                 if l["id"] == log_id), None)


@bp.route("/edit/<int:log_id>", methods=["GET", "POST"])
def edit(log_id):
    log = _find_log(log_id)
    if log is None:
        flash("That workout no longer exists.", "error")
        return redirect(url_for("log.log_page"))
    error = ""
    if request.method == "POST":
        values = _form_values(request.form)
        try:
            cleaned = _clean(values)
        except ValueError as problem:
            error = str(problem)
        else:
            if cleaned.get("temp_f") != log.get("temp_f"):
                # You set (or cleared) the temperature yourself: it is yours
                # now and the weather lookup leaves it alone.
                cleaned["temp_source"] = None
                if log.get("strava_id"):
                    cleaned["weather_status"] = "manual"
            db.update_run_log(log_id, db_path=db_path(), **cleaned)
            plan_store.link_logs_to_workouts(db_path())   # date or type may have changed
            # A corrected time changes carbs per hour on any fueling log.
            fuellog.recompute_carbs_for_run(log_id, db_path())
            flash("Changes saved.", "ok")
            return redirect(url_for("log.log_page", run=log_id)
                            + f"#run-{log_id}")
    else:
        values = _form_values({
            "date": log["date"], "type": log["workout_type"],
            "distance": f"{log['distance_miles']:g}" if log["distance_miles"] else "",
            "time": runlog.fitness.format_time(log["duration_seconds"]),
            "hr": "" if log["avg_hr"] is None else str(log["avg_hr"]),
            "temp": ("" if log.get("temp_f") is None
                     else f"{log['temp_f']:g}"),
            "notes": log["notes"] or ""})
    return render_template("log_edit.html", page="Training Log", v=values,
                           error=error, types=TYPE_CHOICES)


@bp.route("/delete/<int:log_id>", methods=["GET", "POST"])
def delete(log_id):
    log = _find_log(log_id)
    if log is None:
        flash("That workout no longer exists.", "error")
        return redirect(url_for("log.log_page"))
    if request.method == "POST":
        db.delete_run_log(log_id, db_path())
        plan_store.link_logs_to_workouts(db_path())   # another run may now be the closest
        flash("Workout deleted.", "ok")
        return redirect(url_for("log.log_page"))
    kind = runlog.WORKOUT_TYPES.get(log["workout_type"], log["workout_type"])
    return render_template(
        "confirm.html", page="Training Log", title="Delete workout",
        message=f"Delete the {kind.lower()} on {log['date']}? Any fueling log "
                f"attached to it will be deleted too.",
        action=url_for("log.delete", log_id=log_id), button="Delete workout",
        cancel=url_for("log.log_page"))


# ---------------------------------------------------------------------------
# Import from Strava / Garmin / Apple Health files
# ---------------------------------------------------------------------------
RANGES = [("3 months", 92), ("6 months", 183), ("1 year", 365),
          ("2 years", 730), ("Everything in the file", 0)]


def _logged_runs():
    return db.get_run_logs(db_path=db_path())


@bp.route("/import-file", methods=["GET", "POST"])
def import_file():
    error = ""
    form = {"unit": "miles", "zone": activity_import.DEFAULT_ZONE,
            "days": "365"}
    if request.method == "POST":
        form = {"unit": request.form.get("unit", "miles"),
                "zone": request.form.get("zone", "").strip()
                or activity_import.DEFAULT_ZONE,
                "days": request.form.get("days", "365")}
        upload = request.files.get("file")
        try:
            if upload is None or not upload.filename:
                raise activity_import.ImportProblem("Choose a file first.")
            days = int(form["days"]) if form["days"].isdigit() else 365
            result = activity_import.parse_upload(
                upload.filename, upload.read(),
                unit="kilometers" if form["unit"] == "kilometers" else "miles",
                zone=form["zone"], today=today(), days_back=days or None)
            if not result["runs"]:
                raise activity_import.ImportProblem(
                    "No runs were found in that file for that date range"
                    + (f" ({result['ignored']} other activities were "
                       "ignored)." if result["ignored"] else "."))
        except activity_import.ImportProblem as problem:
            error = str(problem)
        else:
            token = secrets.token_urlsafe(16)
            db.stage_import(token, today().isoformat(), result["source"],
                            result["runs"], db_path=db_path())
            for key in ("ignored", "unusable", "hidden"):
                if result[key]:
                    flash_key = {"ignored": "not runs (rides, walks...)",
                                 "unusable": "runs with missing or odd "
                                             "numbers",
                                 "hidden": "older runs not shown (choose a "
                                           "shorter range)"}[key]
                    flash(f"{result[key]} {flash_key} left out.", "info")
            return redirect(url_for("log.import_review", token=token))
    return render_template("log_import_file.html", page="Training Log",
                           error=error, f=form, ranges=RANGES)


def _review_rows(staged):
    logged = _logged_runs()
    rows = []
    for index, run in enumerate(staged["runs"]):
        run = dict(run, index=index,
                   duplicate=activity_import.is_duplicate(run, logged))
        run["pace"] = _pace(run)
        rows.append(run)
    return rows


def _pace(run):
    import fitness
    return fitness.format_pace(run["seconds"] / run["miles"])


@bp.route("/import-file/<token>", methods=["GET", "POST"])
def import_review(token):
    staged = db.get_staged_import(token, db_path())
    if staged is None:
        flash("That import has expired. Choose the file again.", "error")
        return redirect(url_for("log.import_file"))
    rows = _review_rows(staged)
    if request.method == "POST":
        added = 0
        have = _logged_runs()
        for row in rows:
            i = row["index"]
            if row["duplicate"] or request.form.get(f"skip_{i}"):
                continue
            kind = request.form.get(f"type_{i}", row["type"])
            if kind not in runlog.WORKOUT_TYPES:
                kind = row["type"]
            entry = {"date": row["date"], "workout_type": kind,
                     "distance_miles": row["miles"],
                     "duration_seconds": row["seconds"],
                     "avg_hr": row["hr"],
                     "temp_f": row.get("temp"),
                     "notes": (row["title"] or None)}
            if activity_import.is_duplicate(row, have):
                continue
            db.add_run_log(**entry, db_path=db_path())
            have.append({"date": row["date"],
                         "distance_miles": row["miles"]})
            added += 1
        db.delete_staged_import(token, db_path())
        plan_store.link_logs_to_workouts(db_path())
        message = f"Added {added} run{'s' if added != 1 else ''}."
        if added:
            message += (" Races count toward your fitness score, and your "
                        "recent weeks set the mileage a new plan starts "
                        "from. Use Rebuild future plan on the Plan tab to "
                        "bring the plan up to date.")
        flash(message, "ok")
        return redirect(url_for("log.log_page"))
    new = [r for r in rows if not r["duplicate"]]
    return render_template(
        "log_import_review.html", page="Training Log", rows=rows,
        source=staged["source"], types=TYPE_CHOICES, token=token,
        new_count=len(new), dup_count=len(rows) - len(new),
        new_miles=sum(r["miles"] for r in new))
