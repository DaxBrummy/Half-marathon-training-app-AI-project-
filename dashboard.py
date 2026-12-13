"""
dashboard.py - Gathers everything the Dashboard screen shows (no GUI code).

One function, build_dashboard(), reads the database and returns a plain dict
describing "where you are today": the countdown to race day, today's workout,
this week's days and totals, the predicted finish time against your goal, and
how many automatic plan changes you have not looked at yet.

The plan can be in one of four states, which the screen words differently:
    "no_plan"      the plan hasn't been generated yet
    "before_plan"  the plan exists but week 1 hasn't started
    "active"       training is under way
    "after_race"   race day has passed

Units (same as the rest of the app): miles, seconds, seconds per mile.
"""

from datetime import date, timedelta

import db
import results
import runlog
import scoring
import fitness
import goals
import plan_generator
import plan_store
import planedit
import score_data


# ---------------------------------------------------------------------------
# Wording helpers
# ---------------------------------------------------------------------------
def countdown_text(days_left):
    """'162 days to go', 'Tomorrow!', 'Race day!' or 'Race complete'."""
    if days_left > 1:
        return f"{days_left} days to go"
    if days_left == 1:
        return "Tomorrow!"
    if days_left == 0:
        return "Race day!"
    return "Race complete"


def gap_text(summary):
    """
    How the predicted half marathon compares with the goal, in words.
    `summary` comes from fitness.fitness_summary().
    """
    if not summary["has_data"]:
        return "Add a race result on the Best Times tab to see a prediction."
    gap = summary["gap_seconds"]
    if gap is None:
        return "Set a goal time on the Goals page to see the gap."
    if gap > 0:
        return f"{fitness.format_time(gap)} to find"
    if gap < 0:
        return f"Ahead of goal by {fitness.format_time(-gap)}"
    return "Right on goal"


def workout_headline(workout):
    """'Easy run - 3.5 mi', 'Rest day', 'Strength' for a planned workout."""
    kind = planedit.PLAN_TYPES.get(workout["workout_type"],
                                   workout["workout_type"])
    if workout["distance_miles"]:
        return f"{kind} - {workout['distance_miles']:.1f} mi"
    return kind


# ---------------------------------------------------------------------------
# Weekly score tiles
# ---------------------------------------------------------------------------
def score_tiles(today, db_path):
    """The weekly-score tiles ("This week so far" and "Last week") and a
    one-line note, or None when there is nothing to score yet. See
    scoring.py for how a week is scored."""
    scores = score_data.Scores(db_path, today)
    tiles = []
    now = scores.week(scoring.monday(today.isoformat()))
    if now is not None:
        tiles.append({"label": "Week score so far", "value": now["score"],
                      "sub": now["band_short"], "pct": None,
                      "band": now["band"], "hover": now["detail"]})
    last = scores.last_finished()
    if last is not None and last[1] is not None:
        monday, week = last
        tiles.append({
            "label": "Last week's score", "value": week["score"],
            "sub": f"{planedit.week_range(monday)} \u00b7 {week['band_short']}",
            "pct": None, "band": week["band"], "hover": week["detail"]})
    note = scores.streak_note()
    if not tiles and not note:
        return None
    return {"tiles": tiles, "note": note}


# ---------------------------------------------------------------------------
# Building the dashboard
# ---------------------------------------------------------------------------
def _plan_state(weeks, today, race_date):
    if not weeks:
        return "no_plan"
    if race_date is not None and today > race_date:
        return "after_race"
    if today < date.fromisoformat(weeks[0]["start_date"]):
        return "before_plan"
    return "active"


def _current_week(weeks, state, today):
    """The plan week to show: this week, or the nearest one."""
    if not weeks:
        return None
    if state == "before_plan":
        return weeks[0]
    if state == "after_race":
        return weeks[-1]
    return weeks[planedit.week_index_for_today(weeks, today)]


def build_dashboard(today=None, db_path=db.DB_PATH):
    """
    Collect everything the Dashboard shows. `today` can be passed in for
    testing; otherwise the real date is used.
    """
    today = today or date.today()
    today_iso = today.isoformat()
    target = goals.view_target(db_path, today)
    race_date = target["race_date"]
    if race_date is not None:
        days_left = (race_date - today).days
        race = {"name": target["name"], "date": race_date,
                "days_left": days_left, "weeks_left": max(days_left, 0) // 7,
                "countdown": countdown_text(days_left)}
    else:
        race = {"name": target["name"], "date": None, "days_left": None,
                "weeks_left": None, "countdown": ""}

    weeks = db.get_plan_weeks(db_path)
    state = _plan_state(weeks, today, race_date)
    week = _current_week(weeks, state, today)

    summary = fitness.fitness_summary(results.fitness_results(db_path, today),
                                      target["goal_seconds"], target["miles"])
    result = {
        "state": state,
        "today": today,
        "target": target,
        "race": race,
        "goal_seconds": target["goal_seconds"],
        "fitness": summary,
        "gap_text": gap_text(summary),
        "unseen_changes": len([c for c in db.get_plan_changes(db_path)
                               if not c["seen"] and c["status"] == "applied"]),
        "week": None, "week_days": [], "week_stats": None,
        "today_items": [], "extra_logs_today": [],
        "next_workout": None, "last_log": None, "scores": None,
    }

    # Make sure each logged run is counted for its day's planned workout
    # (this also repairs runs logged before the plan was edited).
    plan_store.link_logs_to_workouts(db_path)
    logs = db.get_run_logs(db_path=db_path)
    result["last_log"] = _last_counted_log(logs)
    result["scores"] = score_tiles(today, db_path)
    if week is None:
        return result

    # --- this week's days --------------------------------------------------
    start = date.fromisoformat(week["start_date"])
    end = start + timedelta(days=6)
    workouts = db.get_workouts(start.isoformat(), end.isoformat(),
                               db_path=db_path)
    week_logs = db.get_run_logs(start.isoformat(), end.isoformat(),
                                db_path=db_path)
    log_for_workout = {log["workout_id"]: log for log in week_logs
                       if log["workout_id"] is not None}
    completed = set(log_for_workout)
    by_date = {w["date"]: w for w in workouts}

    days = []
    for offset in range(7):
        day = start + timedelta(days=offset)
        workout = by_date.get(day.isoformat())
        status = (planedit.workout_status(workout, completed, today)
                  if workout else None)
        linked = log_for_workout.get(workout["id"]) if workout else None
        # Other runs that day (not the one counted for the plan), longest first.
        extras = sorted((l for l in week_logs
                         if l["date"] == day.isoformat()
                         and (linked is None or l["id"] != linked["id"])
                         and l["workout_id"] is None),
                        key=lambda l: -(l["distance_miles"] or 0))
        days.append({"date": day, "workout": workout, "status": status,
                     "log": linked, "extras": extras})

    result["week"] = {
        "week_number": week["week_number"], "total_weeks": len(weeks),
        "phase": week["phase"], "phase_name": planedit.phase_name(week["phase"]), "start": start, "end": end,
        "is_cutback": plan_generator.is_cutback_week(week["week_number"],
                                                     week["phase"]),
        "setup_text": planedit.week_setup_text(week),
    }
    result["week_days"] = days
    result["week_stats"] = planedit.week_summary(workouts, week_logs, today)

    # --- today -----------------------------------------------------------------
    if state == "active":
        result["today_items"] = [d for d in days if d["date"] == today
                                 and d["workout"] is not None]
        result["extra_logs_today"] = [
            log for log in week_logs
            if log["date"] == today_iso and log["workout_id"] is None]
        # (the same runs, but only the ones NOT counted for today's workout)

    # --- what comes next -----------------------------------------------------------
    # The first real (non-rest) workout that isn't done yet: later today if
    # it's still to do, otherwise tomorrow or beyond.
    all_completed = {log["workout_id"] for log in logs
                     if log["workout_id"] is not None}
    first_day = today_iso if state == "before_plan" else \
        (today + timedelta(days=1)).isoformat()
    for workout in db.get_workouts(start_date=first_day, db_path=db_path):
        if workout["workout_type"] != "rest" \
                and workout["id"] not in all_completed:
            result["next_workout"] = workout
            break
    return result


# ---------------------------------------------------------------------------
# Wording for the screen's cards (kept here so it can be tested)
# ---------------------------------------------------------------------------
def _short_date(iso):
    return f"{date.fromisoformat(iso):%a %b %d}"


def next_text(data):
    """'Up next: Easy run - 3.0 mi on Thu Nov 19', or '' if nothing is left."""
    workout = data["next_workout"]
    if workout is None:
        return ""
    return (f"Up next: {workout_headline(workout)} on "
            f"{_short_date(workout['date'])}")


def today_card(data):
    """
    Text for the "Today" card as a dict:
      headline  big text      status  short badge ('Done', 'To do', ...)
      tag       colour key: done / today / rest / info
      detail    smaller text under the headline
      also      note about extra runs logged today ('' if none)
      next      the 'Up next' line
    """
    state, today = data["state"], data["today"]
    card = {"headline": "", "status": "", "tag": "info", "detail": "",
            "also": "", "next": next_text(data)}

    if state == "no_plan":
        has_goal = bool(data["target"]["goal"])
        card.update(headline=("No training plan yet" if has_goal
                              else "Welcome! What are you training for?"),
                    needs_goal=not has_goal,
                    detail=("Open the Plan tab and click \"Generate my plan\" "
                            "to build your schedule." if has_goal
                            else "Add your first goal (a race, or just "
                                 "maintaining fitness) and I'll build your "
                                 "training plan."))
        return card
    if state == "before_plan":
        start = data["week"]["start"]
        wait = (start - today).days
        card.update(
            headline=f"Your plan starts {start:%A, %b %d}",
            detail=(f"That's in {wait} day{'s' if wait != 1 else ''}. "
                    "Get some rest and have your gear ready."))
        return card
    if state == "after_race":
        card.update(headline="Race complete!",
                    detail="Great work. Log how it went, and enjoy the "
                           "recovery.")
        return card

    items = data["today_items"]
    if not items:
        card.update(headline="Nothing planned today",
                    detail="You can add a workout on the Plan tab.")
    else:
        item = items[0]
        workout, status, log = item["workout"], item["status"], item["log"]
        card["headline"] = workout_headline(workout)
        parts = [workout["description"] or ""]
        if workout["target_pace_secs"]:
            parts.append(f"Target pace: "
                         f"{fitness.format_pace(workout['target_pace_secs'])}"
                         "/mi.")
        card["detail"] = " ".join(p for p in parts if p)
        if status == "done":
            card.update(status="✓ Done", tag="done")
            card["detail"] = f"{_did_text(log)}  " + card["detail"]
        elif status == "rest":
            card.update(status="Rest", tag="rest")
        else:
            card.update(status="To do", tag="today")
    # (Other workouts logged today, such as a second run or a walk, are not
    # listed here: only the one counted for the plan is. See the Training Log.)
    return card


def _did_text(log):
    """'You ran 3.10 mi @ 9:30.' / 'You did Strength: 45:00.'"""
    if log["workout_type"] in runlog.RUN_TYPES:
        return f"You ran {planedit.describe_actual(log)}."
    name = runlog.WORKOUT_TYPES.get(log["workout_type"], "a workout")
    return f"You did {name.lower()}: {planedit.describe_actual(log)}."


def outlook_lines(data):
    """
    Rows for the "Race outlook" card as (label, value) pairs. With no race
    result yet there is a single explanatory row.
    """
    summary = data["fitness"]
    if not summary["has_data"]:
        return [("", "Add a race result on the Best Times tab to see your "
                     "predicted finish time.")]
    source = summary["source"]
    label = data["target"]["label"]
    name = "half" if label == "Half Marathon" else label.lower()
    rows = [("Predicted " + name,
             f"{fitness.format_time(summary['predicted_seconds'])}"
             f"  ({fitness.format_pace(summary['predicted_pace'])}/mi)")]
    if summary["goal_seconds"]:
        rows.append(("Goal", f"{fitness.format_time(summary['goal_seconds'])}"
                             f"  ({fitness.format_pace(summary['goal_pace'])}/mi)"))
        rows.append(("Gap", data["gap_text"]))
    rows.append(("Fitness score", f"{summary['vdot']:.1f} (VDOT)"))
    rows.append(("Based on", f"{source['distance_label']} "
                             f"{results.time_phrase(source)}"))
    return rows


def week_totals_text(data):
    """'Planned 12.0 mi | Logged 2.5 mi | Done 1 of 4' (empty with no plan)."""
    stats = data["week_stats"]
    if stats is None:
        return ""
    return (f"Planned {stats['planned_miles']:.1f} mi   |   "
            f"Logged {stats['actual_miles']:.1f} mi   |   "
            f"Done {stats['workouts_done']} of {stats['workouts_total']}")


def changes_text(data):
    """Wording for the new-plan-changes line, '' when there are none."""
    count = data["unseen_changes"]
    if count == 0:
        return ""
    if count == 1:
        return "Your plan changed on its own."
    return f"Your plan changed on its own {count} times."


def _last_counted_log(logs):
    """The most recent workout worth showing on the home page: one counted
    for a planned workout, or a run on a day nothing was counted. The extra
    workouts Strava brings in (a second run, a walk, a ride on a rest day) live
    in the Training Log, not here. `logs` are newest first."""
    counted_days = {l["date"] for l in logs if l["workout_id"] is not None}
    for log in logs:
        if log["workout_id"] is not None:
            return log
        if log["date"] not in counted_days and (
                log["workout_type"] in runlog.RUN_TYPES):
            return log
    return None


def last_run_text(data):
    """'Last run: Tue Nov 17, 3.00 mi @ 12:44' or a hint to log one."""
    log = data["last_log"]
    if log is None:
        return "No workouts logged yet."
    return (f"Last logged: {_short_date(log['date'])}, "
            f"{planedit.describe_actual(log)}")
