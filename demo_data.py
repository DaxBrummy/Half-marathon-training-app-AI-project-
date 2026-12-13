"""
demo_data.py - Make-believe data for the public demo of the Run Planner.

The real app keeps your runs, your health data and your Strava keys in one
database file on your own computer. A demo on the internet must never touch
that file. This module builds a BRAND NEW database from scratch with an
invented runner: nothing in it comes from your real data, and no Strava
connection exists in it.

THE STORY THE DEMO TELLS
  * A runner is training for the "Sample City Half Marathon" with a 2:05 goal.
  * The plan started 8 weeks ago. The first six weeks are close to the plan
    (weekly scores around 90 to 105).
  * The last two finished weeks were big: about 55% more miles than planned
    and about 10% faster. That averages above 130, so the two-week rule
    (scoring.py) rebuilt the plan with paces about 3% faster. The change is
    already in the Plan Changes log with its Revert button.
  * The current week is partly done, so "Week score so far" shows too.
  * The fueling goal (70 g/h, working up gradually) and a few fueling logs
    show the Fueling page.

Everything is dated from today, so the demo always looks current. The random
numbers use a fixed seed, so it looks the same every time it is built.
"""

import os
import random
from datetime import date, timedelta
from pathlib import Path

import db
import fitness
import plan_changes
import plan_store
import runlog
import scoring

RACE_NAME = "Sample City Half Marathon"
GOAL_SECONDS = 2 * 3600 + 5 * 60          # 2:05:00
WEEKS_BEFORE_NOW = 8                      # finished weeks of history
RACE_WEEKS_AFTER_START = 23               # the race is in the 24th plan week
SEED = 191

# How each finished week went, oldest first: (miles factor, pace factor).
# 1.0 means "exactly the plan". A pace factor under 1 is faster than planned.
# The last two are the big weeks that trigger the score rule.
WEEK_SHAPES = [
    (1.00, 1.00), (0.95, 1.01), (1.04, 0.99), (0.90, 1.02),
    (1.02, 0.98), (1.00, 1.00), (1.55, 0.90), (1.55, 0.90),
]
# Planned runs that were skipped, as (week number from the oldest, run number
# in that week). It keeps the older weeks looking like real life.
SKIPPED = {(3, 1), (5, 2)}

NOTES = ["Felt smooth.", "A bit windy.", "Legs were heavy early on.",
         "Great morning for it.", "Took it easy on the hills.", ""]
HEART_RATE = {"easy": 142, "long": 148, "tempo": 162, "intervals": 168,
              "race": 170}


class NotADemoPath(ValueError):
    """Raised when asked to build the demo in a place that is not a demo file."""


def monday_of(day):
    return day - timedelta(days=day.weekday())


def _check_path(db_path):
    """Never build over the real database: the demo file must be named for it
    and must not be the app's own database file."""
    path = Path(db_path).resolve()
    if path == Path(db.DB_PATH).resolve() or "demo" not in path.name.lower():
        raise NotADemoPath(
            f"{path} does not look like a demo database file; refusing to "
            "erase it.")
    return path


def build_demo_db(db_path, today=None):
    """
    Create (or re-create) the demo database at `db_path`, erasing anything
    already there. Returns a small dict describing what was made.
    The path must have "demo" in its file name and must not be the real
    database (see _check_path).
    """
    path = _check_path(db_path)
    today = today or date.today()
    for suffix in ("", "-journal", "-wal", "-shm"):
        try:
            os.remove(str(path) + suffix)
        except FileNotFoundError:
            pass
    path.parent.mkdir(parents=True, exist_ok=True)
    db_path = str(path)
    rng = random.Random(SEED)

    this_monday = monday_of(today)
    start = this_monday - timedelta(weeks=WEEKS_BEFORE_NOW)
    race_day = start + timedelta(weeks=RACE_WEEKS_AFTER_START, days=5)

    db.init_db(db_path)
    db.save_profile(RACE_NAME, race_day.isoformat(), GOAL_SECONDS,
                    start.isoformat(), db_path=db_path)
    # Results from before the plan began (fitness score about 34).
    db.add_best_time("10K", 6.2137, 58 * 60, (start - timedelta(days=40)).isoformat(),
                     notes="Sample result", db_path=db_path)
    db.add_best_time("5K", 3.10686, 28 * 60 + 40,
                     (start - timedelta(days=75)).isoformat(),
                     notes="Sample result", db_path=db_path)
    plan_store.generate_and_apply(today=start, db_path=db_path)

    logged = _log_runs(db_path, start, today, rng)
    _log_fueling(db_path, rng)
    db.save_fuel_goal(70, "gradual", db_path=db_path)

    # Carry out the plan change the two big weeks call for, as if on the
    # Monday after them, so the log and the new paces are there from the
    # first page view.
    changes = plan_changes.apply_automatic_changes(this_monday, db_path)
    return {"path": db_path, "plan_start": start.isoformat(),
            "race_date": race_day.isoformat(), "runs": logged,
            "changes": changes}


def _expected(workout, easy):
    """The pace the whole planned workout should average (scoring.py)."""
    return scoring.expected_pace(workout, easy) or workout["target_pace_secs"]


def _log_runs(db_path, start, today, rng):
    """Log the runner's weeks. Returns how many runs were logged."""
    workouts = db.get_workouts(db_path=db_path)
    easy = scoring.EasyPaces(workouts, fitness.training_paces(
        db.get_profile(db_path)["plan_vdot"])["easy"])
    runs = [w for w in workouts
            if w["workout_type"] in runlog.RUN_TYPES
            and (w["distance_miles"] or 0) > 0]
    gym = [w for w in workouts if w["workout_type"] in ("strength", "cross")]
    count = 0
    for week_index in range(WEEKS_BEFORE_NOW + 1):
        week_start = start + timedelta(weeks=week_index)
        week_runs = [w for w in runs
                     if week_start.isoformat() <= w["date"]
                     <= (week_start + timedelta(days=6)).isoformat()]
        finished = week_index < WEEKS_BEFORE_NOW
        miles_factor, pace_factor = (WEEK_SHAPES[week_index] if finished
                                     else (1.0, 1.0))
        for number, workout in enumerate(week_runs):
            day = date.fromisoformat(workout["date"])
            if not finished and day >= today:
                continue                        # the rest of this week is ahead
            if (week_index, number) in SKIPPED:
                continue
            kind = workout["workout_type"]
            miles = workout["distance_miles"] * miles_factor \
                * rng.uniform(0.97, 1.03)
            miles = round(miles, 2)
            if kind in ("tempo", "intervals"):
                # The hard sessions are run as planned, a touch slower on
                # average once the warm-up is counted. Keeping them steady
                # also keeps the fitness estimate from tempo runs steady, so
                # only the weekly scores move the plan in this demo.
                pace = workout["target_pace_secs"] * rng.uniform(1.0, 1.04)
            else:
                planned_pace = _expected(workout,
                                         easy.for_day(workout["date"]))
                pace = planned_pace * pace_factor * rng.uniform(0.99, 1.01)
            heart = HEART_RATE.get(kind, 145) + rng.randint(-3, 3)
            db.add_run_log(
                workout["date"], kind, miles, int(round(miles * pace)),
                avg_hr=heart, notes=rng.choice(NOTES) or None,
                workout_id=workout["id"], db_path=db_path)
            count += 1
        # Strength and cross-training days: mostly done, about one in five missed.
        for workout in gym:
            day = date.fromisoformat(workout["date"])
            if not (week_start <= day <= week_start + timedelta(days=6)):
                continue
            if (not finished and day >= today) or rng.random() < 0.2:
                continue
            minutes = rng.choice((30, 35, 40, 45))
            db.add_run_log(workout["date"], workout["workout_type"], 0.0,
                           minutes * 60, notes=None,
                           workout_id=workout["id"], db_path=db_path)
    return count


def _log_fueling(db_path, rng):
    """Fueling details on the last few long runs."""
    longs = [r for r in db.get_run_logs(db_path=db_path)
             if r["workout_type"] == "long"
             and (r["duration_seconds"] or 0) >= 55 * 60]
    ratings = ["none", "none", "mild", "none"]
    for index, run in enumerate(longs[-4:]):
        hours = run["duration_seconds"] / 3600
        carbs = (50, 55, 60, 60)[index]
        gels = max(1, round(carbs * hours / 25))
        db.add_fueling_log(
            run["id"], carbs_per_hour_g=carbs, gels_taken=gels,
            first_fuel_minute=20, fluids_oz=round(10 * hours),
            used_electrolytes=index > 1, gi_rating=ratings[index],
            product="Sample gel (25 g)", carbs_per_gel_g=25,
            notes=None, db_path=db_path)


if __name__ == "__main__":
    import sys
    target = sys.argv[1] if len(sys.argv) > 1 else "run_planner_demo.db"
    print(build_demo_db(target))
