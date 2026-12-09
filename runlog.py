"""
runlog.py - Checking and organising logged workouts (no GUI code in here).

The Training Log page collects text typed by a person ("6.2", "55:30", ...).
This file turns that text into clean values, or raises ValueError with a
friendly message when something is wrong. Keeping it separate from the screen
means it can be tested without opening a window.

Units (same as the rest of the app): distance in MILES, time in SECONDS.
"""

from datetime import date, timedelta

import fitness
import weather_adjust

# Workout type keys are stored in the database, so they are kept stable and
# lowercase. The labels are what you see on screen. The planned workouts that
# the plan generator creates use these same keys, which is what lets
# a logged run be matched to the planned one.
WORKOUT_TYPES = {
    "easy": "Easy run",
    "long": "Long run",
    "tempo": "Tempo run",
    "intervals": "Intervals",
    "race": "Race",
    "cross": "Cross-training",
    "strength": "Strength",
}

# For these, distance can be left blank (a bike ride or gym session still
# counts as a workout, it just isn't running miles).
NO_DISTANCE_TYPES = {"cross", "strength"}

MIN_HR, MAX_HR = 30, 230
MAX_MILES = 100


def validate_run_entry(date_text, workout_type, distance_text, time_text,
                       hr_text="", notes_text="", today=None, temp_text=""):
    """
    Check one workout typed into the form.

    Returns a dict ready to hand to db.add_run_log():
        date, workout_type, distance_miles, duration_seconds, avg_hr, notes,
        temp_f (degrees F, or None when left blank)
    Raises ValueError (with a message you can show in a pop-up) if anything
    is wrong. `today` can be passed in for testing.
    """
    today = today or date.today()

    if workout_type not in WORKOUT_TYPES:
        raise ValueError("Choose a workout type.")
    if workout_type == "strength":
        # A gym session has no distance, pace or weather. The form hides
        # those boxes, so anything still in them is left over: drop it.
        distance_text, temp_text = "", ""

    # --- date ---
    try:
        workout_date = date.fromisoformat(date_text.strip())
    except ValueError:
        raise ValueError("Enter the date like 2026-11-16.")
    if workout_date > today:
        raise ValueError("A workout can't be dated in the future.")

    # --- distance ---
    distance_text = distance_text.strip()
    if distance_text == "":
        if workout_type not in NO_DISTANCE_TYPES:
            raise ValueError("Enter the distance in miles.")
        miles = 0.0
    else:
        try:
            miles = float(distance_text)
        except ValueError:
            raise ValueError("Distance must be a number of miles, like 6.2.")
        if miles < 0:
            raise ValueError("Distance can't be negative.")
        if miles == 0 and workout_type not in NO_DISTANCE_TYPES:
            raise ValueError("Distance must be greater than zero.")
        if miles > MAX_MILES:
            raise ValueError(f"Distance over {MAX_MILES} miles looks like a typo.")

    # --- time (parse_time gives its own friendly error message) ---
    duration = fitness.parse_time(time_text)
    if miles > 0:
        fitness.validate_result(duration, miles)   # catches pace typos

    # --- heart rate (optional) ---
    hr_text = hr_text.strip()
    if hr_text == "":
        avg_hr = None
    else:
        try:
            avg_hr = int(hr_text)
        except ValueError:
            raise ValueError("Average heart rate must be a whole number.")
        if not MIN_HR <= avg_hr <= MAX_HR:
            raise ValueError(
                f"Average heart rate should be between {MIN_HR} and {MAX_HR}.")

    # --- temperature (optional): used to adjust fitness for hot or cold days (see weather_adjust.py) ---
    temp_f = weather_adjust.parse_temperature(temp_text)

    return {
        "date": workout_date.isoformat(),
        "workout_type": workout_type,
        "distance_miles": miles,
        "duration_seconds": duration,
        "avg_hr": avg_hr,
        "notes": notes_text.strip() or None,
        "temp_f": temp_f,
    }


def pace_text(distance_miles, duration_seconds):
    """'9:09' for a run, or an em dash when there is no distance."""
    if not distance_miles or distance_miles <= 0:
        return "\u2014"
    return fitness.format_pace(duration_seconds / distance_miles)


RUN_TYPES = ("easy", "long", "tempo", "intervals", "race")


def fits_workout(workout, log):
    """Can this logged workout count as that planned workout? A planned run
    day accepts ANY kind of run (a tempo planned but you ran easy still counts
    as your run for the day). A planned cross-training or strength day accepts
    ANY workout recorded that day (a ride, a gym session, even a run), so it is
    not marked "missed" just because the log says something a little
    different. (When there are several, closeness() prefers the same kind.)
    Rest days accept nothing."""
    if workout["workout_type"] == "rest" or workout["date"] != log["date"]:
        return False
    if workout["workout_type"] in RUN_TYPES:
        return log["workout_type"] in RUN_TYPES
    return True


def closeness(workout, log):
    """How close a logged run is to a planned workout (smaller is closer):
    the same kind of run first, then the smaller difference in miles, then
    the earlier entry."""
    planned = workout["distance_miles"]
    gap = abs((log["distance_miles"] or 0) - planned) if planned else 0.0
    return (log["workout_type"] != workout["workout_type"],
            round(gap, 2), log.get("id") or 0)


def best_log_for_workout(workout, logs):
    """Of the logged runs that fit this planned workout, the closest one
    (or None). `logs` are rows from the database."""
    fitting = [log for log in logs if fits_workout(workout, log)]
    if not fitting:
        return None
    return min(fitting, key=lambda log: closeness(workout, log))


def week_start(day):
    """The Monday of the week containing `day` (weeks run Monday-Sunday)."""
    return day - timedelta(days=day.weekday())


def week_summary(logs, today=None):
    """
    Totals for the current Monday-Sunday week.
    Returns (miles, number_of_workouts, monday, sunday) where monday and
    sunday are date objects.
    """
    today = today or date.today()
    monday = week_start(today)
    sunday = monday + timedelta(days=6)
    miles, count = 0.0, 0
    for log in logs:
        if monday.isoformat() <= log["date"] <= sunday.isoformat():
            miles += log["distance_miles"]
            count += 1
    return miles, count, monday, sunday
