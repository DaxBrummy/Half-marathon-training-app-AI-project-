"""
charts.py - Turns your saved data into the numbers each chart plots.

This file has NO drawing code and no matplotlib. It only answers questions like
"how many miles did I plan and run each week?" and returns plain Python lists.
Keeping it separate means it can be tested without opening a window.
(The drawing lives in chart_draw.py and the page in webapp/chart_views.py.)

Three datasets:
  * weekly_mileage    - planned vs actual miles for each plan week
  * pace_data         - the pace of each logged run, plus a rolling average
  * pace_view         - the same, zoomed: which runs the Pace trend chart draws,
                        which are outliers, and how far its axis goes
  * predicted_history - your predicted half-marathon time after each best time
"""

import math
import statistics
from datetime import date, timedelta

import db
import results
import goals
import fitness
import fueling

# Only these count as "miles run". Cross-training and strength may have a
# distance of 0 or none; they shouldn't inflate mileage.
RUN_TYPES = ("easy", "long", "tempo", "intervals", "race")
# Pace charts skip intervals: their average pace includes warm-up, recovery
# jogs and cool-down, so it says little about fitness.
STEADY_TYPES = ("easy", "long")
HARD_PACE_TYPES = ("tempo", "race")
MIN_PACE_MILES = 1.0      # ignore tiny runs; their pace is mostly noise
ROLLING_RUNS = 4          # rolling average window for easy/long pace

# The Pace trend chart zooms in on where most of your runs are, so a slow walk
# or a GPS glitch does not squash everything else flat. The chart is never
# slower than 15:30 per mile (seconds per mile below). There is NO limit on
# the fast side: as you get quicker, the top of the chart moves up with you.
# The one exception is a pace nobody can run (faster than 4:00 per mile), which
# is a GPS or typing mistake.
PACE_SLOW_LIMIT = 930
PACE_IMPOSSIBLE = 240
# Inside that, an easy or long run far SLOWER than the others (a walk, a
# stop-start run) is an "outlier" and is left off the chart (it is listed under
# it instead). "Far" is the usual box-plot rule: more than 1.5 spreads past the
# middle half of your runs, where the spread is at least a minute so a very
# steady runner is not over-trimmed. Fast runs are never outliers for this.
FENCE_MULTIPLE = 1.5
MIN_FENCE_SPREAD = 60
MIN_RUNS_FOR_FENCES = 8   # fewer runs than this: only the two limits apply
PACE_PAD_FRACTION = 0.10  # breathing room above and below the runs
PACE_MIN_PAD = 20
PACE_MIN_SPAN = 180       # never zoom tighter than 3 minutes
PACE_ROUND_TO = 30        # the axis starts and ends on a 30-second mark


def weekly_mileage(weeks, workouts, run_logs, today=None):
    """
    One dict per plan week:
      {"week_number", "start", "planned", "actual", "is_current", "is_future"}
    planned = miles of the run workouts planned that week (so hand edits and
    swaps are included); actual = miles you logged that week.
    """
    today_iso = (today or date.today()).isoformat()
    rows = []
    for week in weeks:
        start = week["start_date"]
        end = (date.fromisoformat(start) + timedelta(days=6)).isoformat()
        planned = sum(w["distance_miles"] or 0 for w in workouts
                      if start <= w["date"] <= end
                      and w["workout_type"] in RUN_TYPES)
        actual = sum(r["distance_miles"] or 0 for r in run_logs
                     if start <= r["date"] <= end
                     and r["workout_type"] in RUN_TYPES)
        rows.append({
            "week_number": week["week_number"],
            "start": start,
            "planned": round(planned, 1),
            "actual": round(actual, 1),
            "is_current": start <= today_iso <= end,
            "is_future": start > today_iso,
        })
    return rows


def rolling_average(values, window=ROLLING_RUNS):
    """Average of each value and the ones before it (up to `window` values)."""
    out = []
    for i in range(len(values)):
        chunk = values[max(0, i - window + 1): i + 1]
        out.append(sum(chunk) / len(chunk))
    return out


def pace_runs(run_logs, types):
    """The runs a pace chart plots for these workout types, oldest first, as
    dicts: {"date", "pace" (sec/mile), "miles", "seconds", "hr", "type"}.
    One place decides which runs count, for the chart and its hover details."""
    runs = sorted((r for r in run_logs
                   if r["workout_type"] in types
                   and (r["distance_miles"] or 0) >= MIN_PACE_MILES
                   and r["duration_seconds"]),
                  key=lambda r: (r["date"], r["id"]))
    return [{"id": r["id"], "date": date.fromisoformat(r["date"]),
             "pace": r["duration_seconds"] / r["distance_miles"],
             "miles": r["distance_miles"], "seconds": r["duration_seconds"],
             "hr": r.get("avg_hr") if hasattr(r, "get") else r["avg_hr"], "type": r["workout_type"]} for r in runs]


def pace_data(run_logs):
    """
    Pace (seconds per mile) of each logged run, oldest first:
      {"steady": [(date, pace)], "hard": [(date, pace)],
       "steady_average": [(date, pace)]}
    steady = easy and long runs; hard = tempo runs and races.
    """
    def points(types):
        return [(r["date"], r["pace"]) for r in pace_runs(run_logs, types)]

    steady = points(STEADY_TYPES)
    averages = rolling_average([pace for _, pace in steady])
    return {
        "steady": steady,
        "hard": points(HARD_PACE_TYPES),
        "steady_average": [(d, a) for (d, _), a in zip(steady, averages)],
    }


def _quartiles(values):
    """(lower quartile, upper quartile) of a list of numbers."""
    ordered = sorted(values)
    low, _middle, high = statistics.quantiles(ordered, n=4, method="inclusive")
    return low, high


def _pace_text(seconds):
    return fitness.format_pace(seconds)


def pace_window(paces, judged=None):
    """
    Decide which paces the Pace trend chart draws and how far up and down
    its axis goes. `paces` is a list of seconds per mile (any order).
    `judged` (optional) is a True/False for each pace: only the True ones take
    part in rule 2 below. The chart passes the easy and long runs, because a
    tempo run or a race is allowed to be any speed.

    Returns {"low", "high", "keep", "why"}:
      low, high  the fast and slow ends of the axis (None if nothing is kept)
      keep       a True/False for each pace: draw it?
      why        for each pace left off, a short reason (else "")

    The rules, in order:
      1. Nothing slower than 15:30 is drawn, and nothing faster than 4:00 (not
         a real pace). Fast runs are otherwise never held back, so the axis
         stretches up as you get quicker. If most of your runs are slower than
         15:30, because that is where you are now, the 15:30 rule is dropped and
         the chart follows you instead.
      2. With 8 or more (judged) runs left, one far slower than the others (see
         FENCE_MULTIPLE) is an outlier and is not drawn.
      3. The axis then fits what is left, with some room, on 30-second marks,
         never tighter than 3 minutes and never slower than 15:30.
    """
    count = len(paces)
    why = [""] * count
    keep = [True] * count
    limit_slow = count > 0 and 2 * sum(p <= PACE_SLOW_LIMIT for p in paces) >= count
    for i, p in enumerate(paces):
        if p < PACE_IMPOSSIBLE:
            keep[i] = False
            why[i] = (f"faster than {_pace_text(PACE_IMPOSSIBLE)} /mi "
                      "(not a real pace: a GPS or typing mistake?)")
        elif limit_slow and p > PACE_SLOW_LIMIT:
            keep[i] = False
            why[i] = f"slower than {_pace_text(PACE_SLOW_LIMIT)} /mi"
    judged = [True] * count if judged is None else list(judged)
    pool = [p for p, k, j in zip(paces, keep, judged) if k and j]
    if len(pool) >= MIN_RUNS_FOR_FENCES:
        q1, q3 = _quartiles(pool)
        slow_fence = q3 + FENCE_MULTIPLE * max(q3 - q1, MIN_FENCE_SPREAD)
        for i, p in enumerate(paces):
            if keep[i] and judged[i] and p > slow_fence:
                keep[i], why[i] = False, "much slower than your other runs"
    pool = [p for p, k in zip(paces, keep) if k]
    if not pool:
        return {"low": None, "high": None, "keep": keep, "why": why}

    fastest, slowest = min(pool), max(pool)
    pad = max(PACE_PAD_FRACTION * (slowest - fastest), PACE_MIN_PAD)
    low = max(math.floor((fastest - pad) / PACE_ROUND_TO) * PACE_ROUND_TO, 0)
    high = math.ceil((slowest + pad) / PACE_ROUND_TO) * PACE_ROUND_TO
    top = PACE_SLOW_LIMIT if limit_slow else float("inf")
    high = min(high, top)
    while high - low < PACE_MIN_SPAN:           # a tiny spread: widen evenly
        if low - PACE_ROUND_TO >= 0:
            low -= PACE_ROUND_TO
        if high - low < PACE_MIN_SPAN and high + PACE_ROUND_TO <= top:
            high += PACE_ROUND_TO
        if low - PACE_ROUND_TO < 0 and high + PACE_ROUND_TO > top:
            break
    return {"low": low, "high": high, "keep": keep, "why": why}


def pace_view(run_logs):
    """
    What the Pace trend chart shows, from the logged runs:
      {"steady": [run], "hard": [run],     the runs drawn (oldest first)
       "outliers": [run + "why"],          the runs left off (newest first)
       "low", "high"}                      the axis ends, seconds per mile
    where each run is a dict from pace_runs().
    """
    steady = pace_runs(run_logs, STEADY_TYPES)
    hard = pace_runs(run_logs, HARD_PACE_TYPES)
    runs = steady + hard
    window = pace_window([r["pace"] for r in runs],
                         judged=[True] * len(steady) + [False] * len(hard))
    shown, outliers = set(), []
    for index, run in enumerate(runs):
        if window["keep"][index]:
            shown.add(index)
        else:
            outliers.append(dict(run, why=window["why"][index]))
    outliers.sort(key=lambda r: (r["date"], r["id"]), reverse=True)
    return {
        "steady": [r for i, r in enumerate(steady) if i in shown],
        "hard": [r for i, r in enumerate(hard, start=len(steady)) if i in shown],
        "outliers": outliers,
        "low": window["low"], "high": window["high"],
    }


def windowed_pace_data(run_logs):
    """pace_data() for the drawn runs only, plus the axis ends and how many
    runs were left off: the picture version of the chart uses this."""
    view = pace_view(run_logs)
    steady = [(r["date"], r["pace"]) for r in view["steady"]]
    averages = rolling_average([pace for _, pace in steady])
    return {
        "steady": steady,
        "hard": [(r["date"], r["pace"]) for r in view["hard"]],
        "steady_average": [(d, a) for (d, _), a in zip(steady, averages)],
        "low": view["low"], "high": view["high"],
        "outliers": len(view["outliers"]),
    }


def predicted_history(best_times, race_miles=None):
    """
    Predicted half-marathon time (seconds) as it stood after each date that
    you added a result, oldest first: [(date, seconds)].

    On each date we use only the results from that date or earlier and pick
    the best fitness source the same way the Best Times screen does, so the
    last point always matches what the app shows as your current prediction.
    """
    history = []
    for day in sorted({r["date"] for r in best_times}):
        known = [r for r in best_times if r["date"] <= day]
        vdot, source = fitness.best_fitness_source(known)
        if source is None:
            continue
        seconds = fitness.predict_time(
            source["time_seconds"], source["distance_miles"],
            race_miles or fitness.HALF_MARATHON_MILES)
        history.append((date.fromisoformat(day), seconds))
    return history


def fueling_data(fuel_logs):
    """
    Carbs per hour for each fueled run, oldest first:
    [(date, carbs_per_hour, gi_rating)]. Logs without a carbs figure
    (water only, or no gels/drink recorded) are left out.
    """
    rows = sorted((f for f in fuel_logs if f["carbs_per_hour_g"] is not None),
                  key=lambda f: (f["run_date"], f["id"]))
    return [(date.fromisoformat(f["run_date"]), float(f["carbs_per_hour_g"]),
             f["gi_rating"]) for f in rows]


def load_all(db_path, today=None):
    """Everything the Charts screen needs, read from the database."""
    target = goals.view_target(db_path, today)
    weeks = db.get_plan_weeks(db_path)
    workouts = db.get_workouts(db_path=db_path)
    logs = db.get_run_logs(db_path=db_path)
    return {
        "goal_seconds": target["goal_seconds"],
        "race_date": target["race_date"],
        "race_miles": target["miles"],
        "race_label": target["label"],
        "mileage": weekly_mileage(weeks, workouts, logs, today),
        "pace": pace_data(logs),
        "predicted": predicted_history(results.fitness_results(db_path, today),
                                       target["miles"]),
        "fueling": fueling_data(db.get_fueling_logs(db_path)),
        "fuel_goal": fueling.current_settings(db_path)[0],
        "run_logs": logs,
    }
