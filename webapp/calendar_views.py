"""
webapp/calendar_views.py - Add planned runs to your calendar.

Downloads a standard .ics file (one week at a time, or a subscription feed of
the whole future plan). The Monday reminder on the dashboard asks you to add
each new week; downloading or skipping the week clears it.
"""

from datetime import date, datetime, timedelta

from flask import (Blueprint, Response, flash, redirect, render_template,
                   request, url_for)

import db
import ics
import planedit
from webapp.helpers import db_path, today

bp = Blueprint("calendar", __name__, url_prefix="/calendar")


def monday_of(day):
    return day - timedelta(days=day.weekday())


def _week_workouts(start, today_date, path):
    """Planned, non-rest workouts of the week starting `start` that are not
    in the past."""
    first = max(start, today_date)
    rows = db.get_workouts(first.isoformat(),
                           (start + timedelta(days=6)).isoformat(),
                           db_path=path)
    return [w for w in rows if w["workout_type"] != "rest"]


def reminder_for(path, today_date):
    """What the dashboard's Monday reminder should say, or None."""
    settings = db.get_calendar_settings(path)
    if not settings["reminder"]:
        return None
    monday = monday_of(today_date)
    if settings["week"] and settings["week"] >= monday.isoformat():
        return None
    workouts = _week_workouts(monday, today_date, path)
    if not workouts:
        return None
    return {"start": monday.isoformat(),
            "label": planedit.week_range(monday.isoformat()),
            "count": len(workouts)}


def _mark_week(start, path):
    settings = db.get_calendar_settings(path)
    if not settings["week"] or settings["week"] < start.isoformat():
        db.save_calendar_settings(path, week=start.isoformat())


def _calendar_response(text, filename, attachment):
    headers = {}
    if attachment:
        headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    return Response(text, mimetype="text/calendar", headers=headers)


@bp.route("")
def calendar_page():
    path, now = db_path(), today()
    settings = db.get_calendar_settings(path)
    monday = monday_of(now)
    weeks = []
    for plan_week in db.get_plan_weeks(path):
        start = date.fromisoformat(plan_week["start_date"])
        if start + timedelta(days=6) < now:
            continue
        count = len(_week_workouts(start, now, path))
        if count:
            weeks.append({"start": start.isoformat(), "count": count,
                          "label": planedit.week_range(start.isoformat()),
                          "this_week": start == monday,
                          "added": bool(settings["week"]
                                        and settings["week"] >= start.isoformat())})
    host = request.host
    return render_template(
        "calendar.html", page="Calendar", weeks=weeks, s=settings,
        feed_http=f"{request.scheme}://{host}/calendar/feed.ics",
        feed_webcal=f"webcal://{host}/calendar/feed.ics")


@bp.route("/week.ics")
def week_file():
    try:
        start = monday_of(date.fromisoformat(request.args.get("start", "")))
    except ValueError:
        flash("Choose a week first.", "error")
        return redirect(url_for("calendar.calendar_page"))
    path = db_path()
    workouts = _week_workouts(start, today(), path)
    if not workouts:
        flash("There are no planned runs left in that week.", "error")
        return redirect(url_for("calendar.calendar_page"))
    settings = db.get_calendar_settings(path)
    _mark_week(start, path)
    text = ics.calendar_text(workouts, settings["time"], datetime.utcnow())
    return _calendar_response(text, f"run-planner-week-{start.isoformat()}.ics",
                              attachment=True)


@bp.route("/feed.ics")
def feed():
    """Every upcoming planned workout, for calendar apps that subscribe."""
    path = db_path()
    workouts = [w for w in db.get_workouts(today().isoformat(), "9999-12-31",
                                           db_path=path)
                if w["workout_type"] != "rest"]
    settings = db.get_calendar_settings(path)
    text = ics.calendar_text(workouts, settings["time"], datetime.utcnow())
    return _calendar_response(text, "run-planner.ics", attachment=False)


@bp.route("/settings", methods=["POST"])
def settings():
    try:
        hour, minute = ics.parse_start_time(request.form.get("time", ""))
    except ValueError as problem:
        flash(str(problem), "error")
        return redirect(url_for("calendar.calendar_page"))
    db.save_calendar_settings(db_path(), time=f"{hour:02d}:{minute:02d}",
                              reminder=bool(request.form.get("reminder")))
    flash("Calendar settings saved.", "ok")
    return redirect(url_for("calendar.calendar_page"))


@bp.route("/skip", methods=["POST"])
def skip():
    _mark_week(monday_of(today()), db_path())
    return redirect(url_for("main.dashboard_page"))
