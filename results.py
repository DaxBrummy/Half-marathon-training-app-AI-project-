"""
results.py - Every race result that can say something about your fitness.

Two places hold them: the Best Times page, and runs you logged as type
"Race" (so racing a 10K and logging it counts, with no second entry).
Fitness (VDOT) is worked out from the best of them, whatever its age, so
backfilling old races on either page raises or lowers your fitness score.

Recent tempo runs also count, a little: run_estimate.adjusted_results()
adds stand-in results (marked "adjusted") that blend your race fitness with
what your tempo runs show, so your predicted time and plan keep up with your
training between races.
"""

from datetime import date

import db
import run_estimate
import weather_adjust

RACE_RUN_LABEL = "Race (logged run)"


def _weather_adjusted(row):
    """
    A race result run in weather hotter than 75 F or colder than 45 F counts as the time it
    would have been in ideal conditions (see weather_adjust.py). The row
    keeps what really happened in "actual_seconds" and "temp_f" so screens
    can say so; "time_seconds" (what fitness is worked out from) is the
    adjusted time. Rows with no temperature are returned unchanged.
    """
    temp_f = row.get("temp_f")
    if not weather_adjust.is_adjusted(temp_f):
        return row
    adjusted = dict(row)
    adjusted["actual_seconds"] = row["time_seconds"]
    adjusted["time_seconds"] = round(
        weather_adjust.adjust_seconds(row["time_seconds"], temp_f))
    return adjusted


def time_phrase(row):
    """
    A result's time as screens should word it: '5:00:00', or for a result
    adjusted for the weather '5:12:00 at 88 F (counts as 4:48:00 in ideal
    weather)'.
    """
    import fitness
    actual = row.get("actual_seconds")
    if not actual:
        return fitness.format_time(row["time_seconds"])
    return (f"{fitness.format_time(actual)} at "
            f"{weather_adjust.temp_text(row.get('temp_f'))} (counts as "
            f"{fitness.format_time(row['time_seconds'])} in ideal weather)")


def real_results(db_path=db.DB_PATH):
    """Only actual race results: Best Times rows plus logged race runs.
    Times are adjusted for weather hotter than 75 F or colder than 45 F when a temperature was
    given (see _weather_adjusted)."""
    rows = list(db.get_best_times(db_path))
    for log in db.get_run_logs(db_path=db_path):
        if (log["workout_type"] == "race" and log["distance_miles"]
                and log["duration_seconds"]):
            rows.append({"id": None, "distance_label": RACE_RUN_LABEL,
                         "distance_miles": log["distance_miles"],
                         "time_seconds": log["duration_seconds"],
                         "date": log["date"], "notes": log["notes"],
                         "temp_f": log.get("temp_f")})
    return [_weather_adjusted(row) for row in rows]


def fitness_results(db_path=db.DB_PATH, today=None):
    """
    Everything fitness is worked out from, in the shape fitness.py reads
    (distance_label, distance_miles, time_seconds, date): your real results
    plus the tempo-run stand-ins described above. `today` defaults to the
    real date.
    """
    rows = real_results(db_path)
    logs = db.get_run_logs(db_path=db_path)
    return rows + run_estimate.adjusted_results(rows, logs,
                                                today or date.today())
