"""
planedit.py - Rules for the Plan screen (no GUI code in here).

Covers:
  * checking an edited workout (type, distance, pace, description)
  * working out each day's status: done, missed, today, upcoming
  * weekly totals (planned vs. actual)
  * choosing which week to show when the screen opens

Units (same as the rest of the app): miles, seconds, seconds per mile.
"""

from datetime import date, timedelta

import fitness
import plan_generator
import runlog

# Everything you can plan, including rest days (which can't be logged).
PLAN_TYPES = dict(runlog.WORKOUT_TYPES)
PLAN_TYPES["rest"] = "Rest day"

# Types with no running distance or pace.
NON_RUN_TYPES = ("cross", "strength", "rest")

MAX_PLANNED_MILES = 50

DEFAULT_DESCRIPTIONS = {
    "easy": "Easy run, conversational pace.",
    "long": "Long run, steady and relaxed.",
    "tempo": "Tempo run at a comfortably hard effort.",
    "intervals": "Intervals: hard repeats with easy jogs between.",
    "race": "Race day!",
    "cross": "Cross-training: 30-45 min easy bike, swim or elliptical.",
    "strength": "Strength: 25-30 min of glutes, hips, core and single-leg work.",
    "rest": "Rest day.",
}


def default_description(type_key):
    return DEFAULT_DESCRIPTIONS[type_key]


# ---------------------------------------------------------------------------
# Editing a workout
# ---------------------------------------------------------------------------
def validate_workout_edit(type_key, distance_text, pace_text,
                          description_text, old_type=None,
                          old_description=None):
    """
    Check the edit form. Returns a dict of fields ready for the database:
        workout_type, distance_miles, target_pace_secs, description
    Raises ValueError with a friendly message if something is wrong.

    Cross-training, strength and rest days have no distance or pace, so any
    text in those boxes is ignored for them.

    If you change the type but leave the old description untouched, the old
    text would no longer fit (a "tempo" described as an "easy run"), so it is
    swapped for a default description of the new type.
    """
    if type_key not in PLAN_TYPES:
        raise ValueError("Choose a workout type.")

    if type_key in NON_RUN_TYPES:
        miles, pace = None, None
    else:
        distance_text = distance_text.strip()
        try:
            miles = float(distance_text)
        except ValueError:
            raise ValueError("Distance must be a number of miles, like 5.5.")
        if miles <= 0:
            raise ValueError("Distance must be greater than zero.")
        if miles > MAX_PLANNED_MILES:
            raise ValueError(
                f"Distance over {MAX_PLANNED_MILES} miles looks like a typo.")

        pace_text = pace_text.strip()
        if pace_text == "":
            pace = None
        else:
            try:
                pace = fitness.parse_time(pace_text)
            except ValueError:
                raise ValueError("Enter pace as M:SS per mile, like 9:09.")
            if not 180 <= pace <= 1500:
                raise ValueError("Pace should be between 3:00 and 25:00 "
                                 "per mile.")

    description = description_text.strip()
    type_changed = old_type is not None and type_key != old_type
    unchanged_text = description == (old_description or "").strip()
    if not description or (type_changed and unchanged_text):
        description = default_description(type_key)

    return {"workout_type": type_key, "distance_miles": miles,
            "target_pace_secs": pace, "description": description}


# ---------------------------------------------------------------------------
# Status and totals
# ---------------------------------------------------------------------------
def workout_status(workout, completed_ids, today):
    """
    One of: 'rest', 'done', 'missed', 'today', 'upcoming'.
    `completed_ids` is the set of planned-workout ids that have a logged run
    attached; `today` is a date.
    """
    if workout["workout_type"] == "rest":
        return "rest"
    if workout["id"] in completed_ids:
        return "done"
    today_iso = today.isoformat()
    if workout["date"] < today_iso:
        return "missed"
    if workout["date"] == today_iso:
        return "today"
    return "upcoming"


STATUS_TEXT = {"done": "\u2713 Done", "missed": "Missed", "today": "Today",
               "upcoming": "", "rest": ""}


def describe_actual(log):
    """'3.10 mi @ 11:17' for a run, or just the time for a gym session."""
    if log["distance_miles"]:
        return (f"{log['distance_miles']:.2f} mi @ "
                f"{runlog.pace_text(log['distance_miles'], log['duration_seconds'])}")
    return fitness.format_time(log["duration_seconds"])


def week_summary(workouts, logs, today):
    """
    Totals for one plan week.
      workouts  the week's planned workouts
      logs      all runs logged on the week's dates (planned or not)
    Returns a dict: planned_miles, actual_miles, workouts_total,
    workouts_done, workouts_missed.
    """
    completed = {log["workout_id"] for log in logs
                 if log["workout_id"] is not None}
    planned_miles = sum(w["distance_miles"] or 0 for w in workouts
                        if w["workout_type"] in ("easy", "long", "tempo",
                                                 "intervals", "race"))
    actual_miles = sum(log["distance_miles"] or 0 for log in logs)
    total = done = missed = 0
    for workout in workouts:
        status = workout_status(workout, completed, today)
        if status == "rest":
            continue
        total += 1
        if status == "done":
            done += 1
        elif status == "missed":
            missed += 1
    return {"planned_miles": planned_miles, "actual_miles": actual_miles,
            "workouts_total": total, "workouts_done": done,
            "workouts_missed": missed}


# ---------------------------------------------------------------------------
# Choosing a week
# ---------------------------------------------------------------------------
def week_index_for_today(weeks, today):
    """
    Index (into the weeks list) of the week containing `today`. Before the
    plan starts this is the first week; after it ends, the last.
    """
    for index, week in enumerate(weeks):
        start = date.fromisoformat(week["start_date"])
        if start <= today < start + timedelta(days=7):
            return index
    first = date.fromisoformat(weeks[0]["start_date"])
    return 0 if today < first else len(weeks) - 1


def week_range(start_iso):
    """'Dec 7 - 13' or 'Nov 30 - Dec 6' for the Monday-Sunday week."""
    start = date.fromisoformat(start_iso)
    end = start + timedelta(days=6)
    first = f"{start:%b} {start.day}"
    last = (f"{end.day}" if end.month == start.month
            else f"{end:%b} {end.day}")
    return f"{first} \u2013 {last}"


PHASE_NAMES = {"recovery": "easing in"}


def phase_name(phase):
    """Display name of a phase. 'recovery' is stored in the database but
    shown as 'easing in', which says what those first weeks are for."""
    return PHASE_NAMES.get(phase, phase)


def week_label(week):
    """Text for the week drop-down, e.g. 'Dec 7 - 13 - base, cutback'."""
    cutback = plan_generator.is_cutback_week(week["week_number"],
                                             week["phase"])
    extra = ", cutback" if cutback else ""
    return f"{week_range(week['start_date'])} \u00b7 {phase_name(week['phase'])}{extra}"


# ---------------------------------------------------------------------------
# Weekly setup (long run day and number of run days)
# ---------------------------------------------------------------------------
DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
             "Saturday", "Sunday"]
RUN_DAYS_LABELS = ["Automatic", "4 days", "5 days", "6 days"]


def parse_week_setup_choice(day_label, run_days_label):
    """
    Turn the two drop-down labels into (long_day, run_days):
    ('Saturday', 'Automatic') -> (5, None); ('Sunday', '5 days') -> (6, 5).
    Raises ValueError if nothing has been chosen.
    """
    if day_label not in DAY_NAMES:
        raise ValueError("Choose a long run day.")
    if run_days_label not in RUN_DAYS_LABELS:
        raise ValueError("Choose how many days to run.")
    long_day = DAY_NAMES.index(day_label)
    run_days = None if run_days_label == "Automatic" \
        else int(run_days_label.split()[0])
    return long_day, run_days


def preview_line(day):
    """One line of the weekly setup preview, e.g. 'Sat Dec 05  Long  6.0 mi'."""
    when = date.fromisoformat(day["date"])
    kind = PLAN_TYPES.get(day["workout_type"], day["workout_type"])
    miles = f"{day['distance_miles']:.1f} mi" if day["distance_miles"] else ""
    note = "   (kept: you changed or finished this day)" if day["kept"] else ""
    return f"{when:%a %b %d}   {kind:<15} {miles:>8}{note}"


def week_setup_text(week):
    """Short summary for the Plan screen, e.g. 'Long run: Sat | 4 run days'."""
    long_day = week.get("long_run_day")
    day = DAY_NAMES[long_day][:3] if long_day is not None else "?"
    return f"Long run: {day}  |  {week.get('run_days') or '?'} run days"
