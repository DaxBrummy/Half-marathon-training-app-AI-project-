"""
proposals.py - Notices when your plan should change (read-only detection).

This file only LOOKS. `detect` returns the changes that apply right now and
touches nothing; plan_changes.py carries them out on its own, keeps a log of
each one, and lets you revert it.

Four kinds of change:
  1. new_best_time  - your fitness score has moved away from the one your
                      plan's paces were built from, so rebuild the FUTURE
                      plan with new paces.
  2. missed_workouts - you skipped 2+ planned runs last week, so take the
                      sting out of the next 7 days (hard sessions become easy
                      runs, the long run is trimmed 10%).
  3. high_hr        - your recent easy runs show a clearly higher average
                      heart rate than usual at a similar pace (a common sign
                      of fatigue), so turn the next hard session into an easy
                      run.

  4. score_streak   - your weekly scores (scoring.py) averaged above 130 or
                      below 75 over the last two finished weeks. Mostly
                      faster running: paces about 3% faster. Mostly slower
                      running: paces about 3% slower. Mostly missing or short
                      runs: ease the next 7 days like trigger 2.

Fueling is not a plan-change trigger: the Fueling tab already adapts its own
recommendations from your fueling logs.

Each change has a "key" (for example "missed:7"). plan_changes uses it so the
same change is never made twice and a change you reverted does not come back.
"""

from datetime import date, timedelta

import db
import results
import fitness
import plan_store
import runlog
import scoring
import weather_adjust

TRIGGER_LABELS = {
    "new_best_time": "New fitness",
    "missed_workouts": "Missed workouts",
    "high_hr": "High heart rate",
    "score_streak": "Weekly score",
}

FITNESS_CHANGE_MIN = 0.3      # VDOT points: about 1% faster or slower
TEMPO_CHANGE_MIN = 1.0        # bigger bar when the change comes from tempo runs
MISSED_MIN = 2                # planned runs skipped in a week
MISSED_LOOKBACK_DAYS = 6      # only react during the week after it ended
HR_RISE_MIN = 8               # beats per minute above your recent normal
HR_RECENT_RUNS = 3
HR_BASELINE_RUNS = 6
HR_MIN_BASELINE = 3
HR_PACE_TOLERANCE = 20        # seconds per mile faster that "explains" a rise
HR_LOOKBACK_DAYS = 10
SOFTEN_DAYS = 7               # how far ahead an easing-back change reaches
LONG_RUN_CUT = 0.9

MISSABLE_TYPES = ("easy", "long", "tempo", "intervals")
HARD_TYPES = ("tempo", "intervals")


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def _short_date(day_iso):
    return date.fromisoformat(day_iso).strftime("%a %b %d").replace(" 0", " ")


def _workout_line(workout, workout_type=None, miles=None):
    kind = runlog.WORKOUT_TYPES.get(workout_type or workout["workout_type"],
                                    workout["workout_type"])
    miles = workout["distance_miles"] if miles is None else miles
    text = f"{_short_date(workout['date'])}: {kind}"
    return text + (f", {miles:g} mi" if miles else "")


def _candidate(key, trigger_type, title, reason, before, after, action):
    return {"key": key, "trigger_type": trigger_type, "title": title,
            "reason": reason, "before_lines": before, "after_lines": after,
            "action": action}


def _plan_vdot(profile):
    return profile.get("plan_vdot") or profile.get("vdot")


# ---------------------------------------------------------------------------
# Trigger 1: new best time / fitness change
# ---------------------------------------------------------------------------
def _pace_lines(vdot):
    paces = fitness.training_paces(vdot)
    half = fitness.time_from_vdot(vdot, fitness.HALF_MARATHON_MILES)
    return [f"Easy pace: {fitness.format_pace(paces['easy'])} /mi",
            f"Tempo pace: {fitness.format_pace(paces['tempo'])} /mi",
            f"Interval pace: {fitness.format_pace(paces['interval'])} /mi",
            f"Predicted half marathon: {fitness.format_time(half)}"]


def detect_fitness_change(profile, best_times, has_plan):
    """A change when your fitness differs from what the plan was built on."""
    if not has_plan:
        return None
    plan_vdot = _plan_vdot(profile)
    now_vdot, source = fitness.best_fitness_source(best_times)
    if plan_vdot is None or now_vdot is None:
        return None
    # The weekly score may have moved the plan's paces a little (see
    # scoring.py). Compare your results with the fitness the plan was built
    # on, not with that nudge, or the two triggers would undo each other.
    built_on = plan_vdot - plan_store.stored_offset(profile)
    change = now_vdot - built_on
    from_tempo = bool(source.get("adjusted"))
    # Tempo-run fitness is rougher than a race result, so it has to move
    # further before it is worth rewriting the plan.
    if abs(change) < (TEMPO_CHANGE_MIN if from_tempo else FITNESS_CHANGE_MIN):
        return None

    faster = change > 0
    if from_tempo:
        result = (f"your recent tempo runs ({source['runs']} counted, latest "
                  f"{source['date']})")
        reason = (f"{result[0].upper() + result[1:]} now point to a fitness score "
                  f"of {now_vdot:.1f}, {'up' if faster else 'down'} from "
                  f"{built_on:.1f}. The paces in your plan were based "
                  f"on the old score.")
        if source.get("weather_adjusted_runs"):
            reason += (f" Runs on days hotter than {weather_adjust.IDEAL_HIGH_F} F or "
                       f"colder than {weather_adjust.IDEAL_LOW_F} F were counted at the "
                       "pace they would have been in ideal weather.")
    else:
        result = (f"{source['distance_label']} in "
                  f"{results.time_phrase(source)} "
                  f"({source['date']})")
        reason = (f"Your best result is now {result}, which "
                  f"{'raises' if faster else 'lowers'} your fitness score "
                  f"from {built_on:.1f} to {now_vdot:.1f}. "
                  f"The paces in your plan were based on the old score.")
    title = ("Training paces updated: you're fitter" if faster else
             "Training paces updated: fitness estimate changed")
    return _candidate(
        f"fitness:{now_vdot:.1f}", "new_best_time", title, reason,
        ["Paces your plan used:"] + _pace_lines(plan_vdot),
        ["Paces after the rebuild:"] + _pace_lines(now_vdot)
        + ["Past days, days you edited, and completed days stay as they are."],
        {"type": "update_paces"})


# ---------------------------------------------------------------------------
# Shared: ease off the next few days
# ---------------------------------------------------------------------------
def soften_changes(workouts, frozen, today, easy_pace, trim_long):
    """
    The edits that "take it easier for the next 7 days" would make, as a list
    of {"workout_id", "fields", "before", "after"}. Skips past days, hand-
    edited days and completed days (the same days the plan generator never
    touches). Races are never changed.
    """
    start = today.isoformat()
    end = (today + timedelta(days=SOFTEN_DAYS - 1)).isoformat()
    changes = []
    for w in workouts:
        if not (start <= w["date"] <= end) or w["date"] in frozen:
            continue
        if w["workout_type"] in HARD_TYPES:
            fields = {"workout_type": "easy",
                      "description": "Easy run (eased back from a harder "
                                     "session)."}
            if easy_pace:
                fields["target_pace_secs"] = int(round(easy_pace))
            changes.append({"workout_id": w["id"], "fields": fields,
                            "before": _workout_line(w),
                            "after": _workout_line(w, "easy")})
        elif trim_long and w["workout_type"] == "long" \
                and (w["distance_miles"] or 0) >= 4:
            miles = round(w["distance_miles"] * LONG_RUN_CUT * 2) / 2
            if miles < w["distance_miles"]:
                changes.append({
                    "workout_id": w["id"],
                    "fields": {"distance_miles": miles,
                               "description": f"Long run, shortened to "
                                              f"{miles:g} mi."},
                    "before": _workout_line(w),
                    "after": _workout_line(w, miles=miles)})
    return changes


def _soften_action(changes):
    return {"type": "edit_workouts",
            "changes": [{"workout_id": c["workout_id"], "fields": c["fields"]}
                        for c in changes]}


# ---------------------------------------------------------------------------
# Trigger 2: missed workouts
# ---------------------------------------------------------------------------
def last_finished_week(weeks, today):
    """The plan week that most recently ended (its Sunday is before today)."""
    finished = [w for w in weeks
                if date.fromisoformat(w["start_date"]) + timedelta(days=6)
                < today]
    return max(finished, key=lambda w: w["week_number"], default=None)


def missed_workouts(week, workouts, run_logs, excused=frozenset()):
    """Planned runs in `week` with no logged run on their day. Days you said
    you were sick or away (`excused`) are not "missed"."""
    start = week["start_date"]
    end = (date.fromisoformat(start) + timedelta(days=6)).isoformat()
    logged_days = {r["date"] for r in run_logs
                   if r["workout_type"] in runlog.RUN_TYPES}   # a ride isn't a run
    linked = {r["workout_id"] for r in run_logs if r["workout_id"]}
    return [w for w in workouts
            if start <= w["date"] <= end
            and w["workout_type"] in MISSABLE_TYPES
            and (w["distance_miles"] or 0) > 0
            and w["id"] not in linked and w["date"] not in logged_days
            and w["date"] not in excused]


def detect_missed_workouts(weeks, workouts, run_logs, frozen, easy_pace,
                           today, excused=frozenset()):
    if not run_logs:             # never logged anything: app not in use yet
        return None
    week = last_finished_week(weeks, today)
    if week is None:
        return None
    ended = date.fromisoformat(week["start_date"]) + timedelta(days=6)
    if (today - ended).days > MISSED_LOOKBACK_DAYS:
        return None
    missed = missed_workouts(week, workouts, run_logs, excused)
    if len(missed) < MISSED_MIN:
        return None
    changes = soften_changes(workouts, frozen, today, easy_pace,
                             trim_long=True)
    if not changes:
        return None
    names = ", ".join(_short_date(w["date"]) for w in missed)
    reason = (f"You missed {len(missed)} planned runs in week "
              f"{week['week_number']} ({names}). Rather than push on at full "
              f"load, the next {SOFTEN_DAYS} days were eased.")
    return _candidate(
        f"missed:{week['week_number']}", "missed_workouts",
        f"Ease back after {len(missed)} missed runs", reason,
        [c["before"] for c in changes], [c["after"] for c in changes],
        _soften_action(changes))


# ---------------------------------------------------------------------------
# Trigger 4: two weeks of weekly scores outside the limits
# ---------------------------------------------------------------------------
def _in_week(items, week):
    start = week["start_date"]
    end = (date.fromisoformat(start) + timedelta(days=6)).isoformat()
    return [i for i in items if start <= i["date"] <= end]


def _percent(points):
    return f"{abs(points):.0f}%"


def detect_score_streak(profile, weeks, workouts, run_logs, frozen, today,
                        excused=frozenset(), missed_found=False,
                        fitness_rebuilt_after=None):
    """
    The two-week rule (scoring.streak) applied to the last two finished plan
    weeks. Looks only during the week after the second one ended, like the
    missed-workouts check, and makes one change per week at most (the key is
    "score:<week number>"), so a score that stays high next week brings
    another 3% step.

      missed_found           trigger 2 already eases the coming week, so an
                             "ease" here would cut the long run a second time
      fitness_rebuilt_after  ISO date (or "pending") of a fitness-based pace
                             rebuild: it already moved the paces for these
                             weeks, so the score does not move them again
    """
    if not run_logs:                       # app not in use yet
        return None
    last = last_finished_week(weeks, today)
    if last is None:
        return None
    ended = date.fromisoformat(last["start_date"]) + timedelta(days=6)
    if (today - ended).days > MISSED_LOOKBACK_DAYS:
        return None
    earlier = next((w for w in weeks
                    if w["week_number"] == last["week_number"] - 1), None)
    plan_vdot = _plan_vdot(profile)
    if earlier is None or not plan_vdot:
        return None
    first_logged = scoring.monday(min(l["date"] for l in run_logs))
    if earlier["start_date"] < first_logged:       # before you began logging
        return None

    easy = scoring.EasyPaces(workouts,
                             fitness.training_paces(plan_vdot)["easy"])
    scores = [scoring.week_score(_in_week(workouts, w), _in_week(run_logs, w),
                                 easy, excused) for w in (earlier, last)]
    found = scoring.streak(*scores)
    if found is None or found["action"] == "miles_only":
        return None
    first, second = (scoring.show(s["score"]) for s in scores)
    numbers = (f"Week {earlier['week_number']} scored {first} and week "
               f"{last['week_number']} scored {second}, an average of "
               f"{scoring.show(found['average'])}")
    key = f"score:{last['week_number']}"

    if found["action"] == "ease":
        if missed_found:
            return None
        changes = soften_changes(workouts, frozen, today,
                                 fitness.training_paces(plan_vdot)["easy"],
                                 trim_long=True)
        if not changes:
            return None
        reason = (f"{numbers}, under {scoring.TRIGGER_LOW}. The main reason "
                  f"is fewer miles than planned, so the next {SOFTEN_DAYS} "
                  "days were eased rather than changing your paces.")
        return _candidate(
            key, "score_streak", "Ease back after two low weeks", reason,
            [c["before"] for c in changes], [c["after"] for c in changes],
            _soften_action(changes))

    if fitness_rebuilt_after and (fitness_rebuilt_after == "pending"
                                  or fitness_rebuilt_after > ended.isoformat()):
        return None
    faster = found["action"] == "faster"
    new_vdot = scoring.vdot_for_pace_change(plan_vdot, faster)
    gap = found["pace"] - 100
    if faster:
        reason = (f"{numbers}, above {scoring.TRIGGER_HIGH}, and on average "
                  f"you ran {_percent(gap)} faster than the planned paces. "
                  "Your paces were made about 3% faster.")
        title = "Paces updated: you're beating your plan"
    else:
        reason = (f"{numbers}, under {scoring.TRIGGER_LOW}, mostly because "
                  f"you ran {_percent(gap)} slower than the planned paces. "
                  "Your paces were made about 3% slower.")
        title = "Paces updated: your plan is running ahead of you"
    word = "faster" if faster else "slower"
    offset = plan_store.stored_offset(profile) + (new_vdot - plan_vdot)
    return _candidate(
        key, "score_streak", title, reason,
        ["Paces your plan used:"] + _pace_lines(plan_vdot),
        [f"Paces after the rebuild (about 3% {word}):"]
        + _pace_lines(new_vdot)
        + ["Past days, days you edited, and completed days stay as they are."],
        {"type": "nudge_paces", "offset": offset})


# ---------------------------------------------------------------------------
# Trigger 3: high heart rate on easy runs
# ---------------------------------------------------------------------------
def detect_high_hr(run_logs, workouts, frozen, easy_pace, today):
    # Runs in hot weather are left out: heat raises heart rate by itself, so
    # it says nothing about fatigue.
    easy = sorted((r for r in run_logs
                   if r["workout_type"] == "easy" and r["avg_hr"]
                   and not weather_adjust.is_hot(r.get("temp_f"))
                   and (r["distance_miles"] or 0) >= 1
                   and r["duration_seconds"]),
                  key=lambda r: (r["date"], r["id"]))
    if len(easy) < HR_RECENT_RUNS + HR_MIN_BASELINE:
        return None
    recent = easy[-HR_RECENT_RUNS:]
    baseline = easy[-(HR_RECENT_RUNS + HR_BASELINE_RUNS):-HR_RECENT_RUNS]

    last_day = date.fromisoformat(recent[-1]["date"])
    if (today - last_day).days > HR_LOOKBACK_DAYS:
        return None

    def mean(runs, field):
        return sum(field(r) for r in runs) / len(runs)

    def pace(r):
        return weather_adjust.adjust_pace(
            r["duration_seconds"] / r["distance_miles"], r.get("temp_f"))

    rise = mean(recent, lambda r: r["avg_hr"]) \
        - mean(baseline, lambda r: r["avg_hr"])
    faster_by = mean(baseline, pace) - mean(recent, pace)
    if rise < HR_RISE_MIN or faster_by > HR_PACE_TOLERANCE:
        return None

    changes = soften_changes(workouts, frozen, today, easy_pace,
                             trim_long=False)
    if not changes:
        return None
    reason = (f"Your last {HR_RECENT_RUNS} easy runs averaged "
              f"{rise:.0f} bpm higher than the {len(baseline)} before them, "
              f"at a similar pace. That is often a sign of fatigue, heat or "
              f"illness. The next hard session(s) were turned into easy "
              f"runs. If you feel fine, revert it on the Plan Changes page.")
    return _candidate(
        f"high_hr:{recent[-1]['date']}", "high_hr",
        "Your easy-run heart rate is up", reason,
        [c["before"] for c in changes], [c["after"] for c in changes],
        _soften_action(changes))


# ---------------------------------------------------------------------------
# Finding the changes that apply
# ---------------------------------------------------------------------------
def _time_off_dates(db_path):
    """Every date you marked as sick, traveling or on a break."""
    days = set()
    for period in db.get_time_off(db_path):
        day = date.fromisoformat(period["start_date"])
        end = date.fromisoformat(period["end_date"])
        while day <= end:
            days.add(day.isoformat())
            day += timedelta(days=1)
    return days


def detect(today=None, db_path=db.DB_PATH):
    """All changes that apply right now (not yet made). Read-only."""
    today = today or date.today()
    profile = db.get_profile(db_path)
    weeks = db.get_plan_weeks(db_path)
    if profile is None or not weeks:
        return []
    workouts = db.get_workouts(db_path=db_path)
    logs = db.get_run_logs(db_path=db_path)
    frozen = plan_store.frozen_dates(today, db_path)
    plan_vdot = _plan_vdot(profile)
    easy_pace = (fitness.training_paces(plan_vdot)["easy"]
                 if plan_vdot else None)

    excused = _time_off_dates(db_path)
    fitness_change = detect_fitness_change(
        profile, results.fitness_results(db_path, today), True)
    missed = detect_missed_workouts(weeks, workouts, logs, frozen, easy_pace,
                                    today, excused)
    rebuilt = [c["created_at"][:10] for c in db.get_plan_changes(db_path)
               if c["trigger_type"] == "new_best_time"
               and c["status"] == "applied"]
    found = [
        fitness_change,
        missed,
        detect_high_hr(logs, workouts, frozen, easy_pace, today),
        detect_score_streak(
            profile, weeks, workouts, logs, frozen, today, excused,
            missed_found=missed is not None,
            fitness_rebuilt_after=("pending" if fitness_change
                                   else max(rebuilt, default=None))),
    ]
    return [c for c in found if c]
