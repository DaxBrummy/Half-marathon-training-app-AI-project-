"""
scoring.py - How well did I follow the plan? A score for each run and each week.

No database code and no web code: numbers go in, scores come out. That makes
it easy to test (tests/test_scoring.py) and easy to read.

THE SCORE OF ONE RUN (100 = exactly what the plan asked for)
  distance score = miles you ran / miles planned * 100
                   2.75 mi on a 2.5 mi plan -> 110.   2.25 mi -> 90.
  pace score     = 100 + how many percent FASTER than planned you ran
                   9:00 on a 10:00 plan (10% faster) -> 110.   11:00 -> 90.
  run score      = the average of the two.
Each part is held between 0 and 200, so one wild run cannot swing a week.

  * Hot or very cold days: your pace is first changed to what it would have
    been in ideal weather (weather_adjust.py), so you are not marked down for
    the temperature.
  * Tempo and interval days: the plan's pace is the pace of the HARD part
    only, but your log holds the whole run (warm-up and cool-down too). So the
    run is compared with the planned pace of the WHOLE session, worked out
    from its parts (expected_pace).

THE SCORE OF ONE WEEK
  distance score = ALL the running miles you did / ALL the miles planned
                   (an extra run, or a longer one, makes up for a missed run)
  pace score     = the average of your paces / the average of the planned
                   paces, over the runs that matched a planned run
  week score     = the average of the two.
Planned runs on days you marked as sick or away are left out of the plan.

THE TWO-WEEK RULE
  Staying between 75 and 150 in a week is fine. If the average of the last
  two finished weeks is above 130 or below 75, the plan should change
  (streak). proposals.py turns that into a plan change; this file only decides
  what the numbers say.
"""

import re
from datetime import date, timedelta

import fitness
import runlog
import weather_adjust

# Your target range for a week, and the two-week limits that trigger a change.
RANGE_LOW, RANGE_HIGH = 75, 150
TRIGGER_HIGH, TRIGGER_LOW = 130, 75
SCORE_CAP = 200                 # no part of a score goes above this (or below 0)
PACE_STEP = 0.03                # a rebuild makes paces about 3% faster/slower
FITNESS_MOVE = 0.3                # real fitness moved this much: forget the pace step
PACE_MARGIN = PACE_STEP * 100 / 2  # a pace step only when it moves your pace score closer to 100

# The plan's own words for the hard part of a session, e.g.
# "1 mi easy, 3 mi at tempo pace (...)" and "1 mi easy, 6 x 400 m at interval pace".
_TEMPO_MILES = re.compile(r"([\d.]+) mi at tempo pace")
_INTERVAL_REPS = re.compile(r"(\d+) x (\d+) m at interval pace")


def _clamp(value):
    return max(0.0, min(float(SCORE_CAP), value))


def _average(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


# ---------------------------------------------------------------------------
# One run
# ---------------------------------------------------------------------------
def distance_score(actual_miles, planned_miles):
    """100 when you ran what was planned; None when nothing was planned."""
    if not planned_miles or planned_miles <= 0:
        return None
    return _clamp(100.0 * (actual_miles or 0) / planned_miles)


def pace_score(actual_pace, planned_pace):
    """100 plus the percent you were faster than planned (paces in seconds
    per mile). None when either pace is not known."""
    if not actual_pace or not planned_pace or planned_pace <= 0:
        return None
    return _clamp(100.0 + 100.0 * (planned_pace - actual_pace) / planned_pace)


def expected_pace(workout, easy_pace):
    """
    The pace (seconds per mile) the WHOLE planned workout should average, or
    None when it cannot be worked out.
      easy, long, race  the plan's target pace as it is.
      tempo, intervals  the target is the hard part only, so mix it with easy
                        running for the rest of the session's miles.
    `easy_pace` is the plan's easy pace (what the warm-up and cool-down use).
    """
    target = workout.get("target_pace_secs")
    miles = workout.get("distance_miles")
    if not target or not miles:
        return None
    kind = workout["workout_type"]
    if kind not in ("tempo", "intervals"):
        return float(target)
    if not easy_pace:
        return None
    text = workout.get("description") or ""
    hard = _TEMPO_MILES.search(text)
    reps = _INTERVAL_REPS.search(text)
    if kind == "tempo" and hard:
        hard_miles = float(hard.group(1))
    elif kind == "intervals" and reps:
        hard_miles = int(reps.group(1)) * int(reps.group(2)) \
            / fitness.MILE_METERS
    else:
        return None            # a hand-edited description: do not guess
    if not 0 < hard_miles < miles:
        return None
    seconds = hard_miles * target + (miles - hard_miles) * easy_pace
    return seconds / miles


def real_pace(log):
    """Your pace for a logged run, as if the weather had been ideal, or None."""
    if not log.get("distance_miles") or not log.get("duration_seconds"):
        return None
    return weather_adjust.adjust_pace(
        log["duration_seconds"] / log["distance_miles"], log.get("temp_f"))


def run_score(workout, log, easy_pace):
    """
    Score one logged run against the planned workout it counted for.
    Returns {"score", "distance", "pace"} (pace is None when the plan has no
    pace for that day), or None when it cannot be scored: not a run, or the
    plan has no miles for the day.
    """
    if (workout is None or log is None
            or workout["workout_type"] not in runlog.RUN_TYPES
            or log["workout_type"] not in runlog.RUN_TYPES):
        return None
    distance = distance_score(log["distance_miles"], workout["distance_miles"])
    if distance is None:
        return None
    pace = pace_score(real_pace(log), expected_pace(workout, easy_pace))
    return {"score": _average([distance, pace]), "distance": distance,
            "pace": pace}


# ---------------------------------------------------------------------------
# Many runs at once (for pages)
# ---------------------------------------------------------------------------
def monday(day_text):
    """The Monday (ISO text) of the week holding an ISO date."""
    day = date.fromisoformat(day_text)
    return (day - timedelta(days=day.weekday())).isoformat()


class EasyPaces:
    """
    The easy pace each week's plan used. A week's easy and long runs carry it,
    so a week planned before a pace change keeps its own pace. A week without
    any easy or long run uses `fallback` (the plan's current easy pace).
    """

    def __init__(self, workouts, fallback):
        self.fallback = fallback
        found = {}
        for w in workouts:
            if (w["workout_type"] in ("easy", "long")
                    and w.get("target_pace_secs")):
                found.setdefault(monday(w["date"]), []).append(
                    w["target_pace_secs"])
        self.by_week = {week: sorted(paces)[len(paces) // 2]
                        for week, paces in found.items()}

    def for_day(self, day_text):
        return self.by_week.get(monday(day_text), self.fallback)


def scores_for_logs(workouts, logs, fallback_easy):
    """{run log id: run_score} for every logged run that counted for a
    planned run and can be scored."""
    by_id = {w["id"]: w for w in workouts}
    easy = EasyPaces(workouts, fallback_easy)
    scores = {}
    for log in logs:
        workout = by_id.get(log["workout_id"])
        if workout is None:
            continue
        result = run_score(workout, log, easy.for_day(workout["date"]))
        if result is not None:
            scores[log["id"]] = result
    return scores


# ---------------------------------------------------------------------------
# One week
# ---------------------------------------------------------------------------
def week_score(workouts, logs, easy_paces, excused=frozenset()):
    """
    Score one Monday-to-Sunday week.
      workouts  the planned workouts dated in that week
      logs      the logged workouts dated in that week
      easy_paces  an EasyPaces for the plan
    Returns {"score", "distance", "pace", "planned_miles", "actual_miles",
    "runs"} or None when the week planned no running miles (nothing to
    compare with). `runs` counts the runs that fed the pace score.
    """
    planned_runs = [w for w in workouts
                    if w["workout_type"] in runlog.RUN_TYPES
                    and (w["distance_miles"] or 0) > 0
                    and w["date"] not in excused]
    planned_miles = sum(w["distance_miles"] for w in planned_runs)
    if planned_miles <= 0:
        return None
    ran = [l for l in logs if l["workout_type"] in runlog.RUN_TYPES
           and (l["distance_miles"] or 0) > 0]
    actual_miles = sum(l["distance_miles"] for l in ran)

    by_workout = {l["workout_id"]: l for l in ran if l["workout_id"]}
    planned_paces, real_paces = [], []
    for w in planned_runs:
        log = by_workout.get(w["id"])
        if log is None:
            continue
        planned = expected_pace(w, easy_paces.for_day(w["date"]))
        real = real_pace(log)
        if planned and real:
            planned_paces.append(planned)
            real_paces.append(real)
    distance = distance_score(actual_miles, planned_miles)
    pace = pace_score(_average(real_paces), _average(planned_paces))
    return {"score": _average([distance, pace]), "distance": distance,
            "pace": pace, "planned_miles": planned_miles,
            "actual_miles": actual_miles, "runs": len(planned_paces)}


def week_scores(workouts, logs, fallback_easy, excused=frozenset()):
    """{Monday (ISO text): week_score} for every week that planned running."""
    easy = EasyPaces(workouts, fallback_easy)
    planned, ran = {}, {}
    for w in workouts:
        planned.setdefault(monday(w["date"]), []).append(w)
    for l in logs:
        ran.setdefault(monday(l["date"]), []).append(l)
    scores = {}
    for week, items in planned.items():
        result = week_score(items, ran.get(week, []), easy, excused)
        if result is not None:
            scores[week] = result
    return scores


# ---------------------------------------------------------------------------
# Reading a score
# ---------------------------------------------------------------------------
def show(score):
    """A score as the whole number shown on screen."""
    return str(int(round(score)))


def band(score):
    """'low' (under 75), 'range' (75 to 150) or 'high' (over 150)."""
    if score < RANGE_LOW:
        return "low"
    if score > RANGE_HIGH:
        return "high"
    return "range"


def streak(earlier, latest):
    """
    The two-week rule. `earlier` and `latest` are week_score results for two
    weeks in a row (either can be None). Returns None when nothing needs to
    change, otherwise {"average", "distance", "pace", "action"} where action is
      "faster"      two high weeks, and you really were faster (pace score
                    over 101.5): paces ~3% faster
      "miles_only"  two high weeks, but only because of extra miles: paces
                    cannot fix that, so nothing is rebuilt
      "slower"      two low weeks, mostly because you ran slower (pace score
                    under 98.5 and below your miles score): paces ~3% slower
      "ease"        two low weeks, mostly because of missing or short runs:
                    take the next week easier (the missed-workouts protocol)
    """
    if earlier is None or latest is None:
        return None
    average = (earlier["score"] + latest["score"]) / 2
    if TRIGGER_LOW <= average <= TRIGGER_HIGH:
        return None
    distance = (earlier["distance"] + latest["distance"]) / 2
    pace = _average([earlier["pace"], latest["pace"]])
    # A 3% step moves the pace score by about 3 points, so it is only worth
    # taking when your pace score is more than half of that away from 100.
    if average > TRIGGER_HIGH:
        really_faster = pace is not None and pace > 100 + PACE_MARGIN
        action = "faster" if really_faster else "miles_only"
    else:
        really_slower = (pace is not None and pace < 100 - PACE_MARGIN
                         and pace < distance)
        action = "slower" if really_slower else "ease"
    return {"average": average, "distance": distance, "pace": pace,
            "action": action}


# ---------------------------------------------------------------------------
# Making paces about 3% faster or slower
# ---------------------------------------------------------------------------
def vdot_for_pace_change(vdot, faster):
    """
    The fitness score whose training paces are PACE_STEP (3%) faster, or
    slower, than the paces at `vdot`. The plan's paces all come from one
    fitness score, so moving that score moves every pace together.
    Found by halving a search range: a higher score always means faster paces.
    """
    now = fitness.training_paces(vdot)["easy"]
    wanted = now * (1 - PACE_STEP if faster else 1 + PACE_STEP)
    low, high = vdot - 10.0, vdot + 10.0
    for _ in range(40):
        middle = (low + high) / 2
        if fitness.training_paces(middle)["easy"] > wanted:
            low = middle            # still too slow: needs a higher score
        else:
            high = middle
    return (low + high) / 2
