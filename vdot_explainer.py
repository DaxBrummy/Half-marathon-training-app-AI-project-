"""
vdot_explainer.py - Everything the "What is VDOT?" page shows (no web code).

VDOT is the app's fitness score. This page explains it in plain words, shows
the maths one step at a time using YOUR OWN best result as the worked example
(or a made-up 10K when you have none yet), and lists exactly how the app picks
the number and what the number is used for.

Nothing on the page is typed in by hand that could drift out of date: every
number and every rule (the weather limits, how many tempo runs count, the
blend, the pace cap...) is read from the module that applies it, so if one of
those settings changes, this page changes with it.
"""

from datetime import date

import fitness
import goals
import pace_progress
import proposals
import results
import run_estimate
import weather_adjust

# A made-up result used for the worked example when you have no results yet.
EXAMPLE_RESULT = {"distance_label": "10K", "distance_miles":
                  fitness.DISTANCES["10K"], "time_seconds": 50 * 60,
                  "date": None}

# Scores shown in the "what different scores look like" table.
EXAMPLE_SCORES = (30, 35, 40, 45, 50, 55, 60, 65, 70)
TABLE_DISTANCES = ("5K", "10K", "10 Miles", "Half Marathon", "Marathon")
FRACTION_MINUTES = (15, 30, 60, 120, 240)


def _minutes_text(minutes):
    if minutes < 60:
        return f"{minutes:g} minutes"
    hours = minutes / 60
    return f"{hours:g} hour{'' if hours == 1 else 's'}"


def describe_result(row):
    """'a 10K in 50:00', '10 Miles in 1:20:00', 'a 6.2-mile race in 48:00',
    or a result adjusted for weather: 'a 10K in 52:30 at 88 F (counts as
    50:00 in ideal weather)'."""
    label = row["distance_label"]
    if label == results.RACE_RUN_LABEL:
        what = f"a {row['distance_miles']:.1f}-mile race"
    elif label in fitness.DISTANCES and not label.endswith("Miles"):
        what = f"a {label}"
    else:
        what = label
    return f"{what} in {results.time_phrase(row)}"


def _worked_example(real, summary):
    """(result row, is_yours): the result the working is shown for. Your
    score's own result when it came from a race; otherwise your best race
    result; otherwise a made-up 10K."""
    source = summary.get("source") if summary["has_data"] else None
    if source is not None and not source.get("adjusted"):
        return source, True
    if real:
        _, best = fitness.best_fitness_source(real)
        if best is not None:
            return best, True
    return EXAMPLE_RESULT, False


def _steps(row):
    """The four steps of the calculation, each with plain words, the formula
    and the numbers filled in."""
    seconds, miles = row["time_seconds"], row["distance_miles"]
    st = fitness.vdot_steps(seconds, miles)
    t = f"{round(st['minutes'], 2):g}"
    return {
        "numbers": st,
        "list": [
            {"title": "Work out your speed",
             "plain": "Distance divided by time, in metres per minute (the "
                      "unit the equations use).",
             "formula": "speed = metres ÷ minutes",
             "work": f"{miles:.2f} miles is {st['meters']:,.0f} metres, and "
                     f"{fitness.format_time(seconds)} is {t} minutes, so "
                     f"speed = {st['meters']:,.0f} ÷ {t} = "
                     f"{st['velocity']:.1f} metres per minute "
                     f"(a pace of {fitness.format_pace(st['pace'])} per mile)."},
            {"title": "How much oxygen that speed costs",
             "plain": "Running faster costs more oxygen, and the cost rises "
                      "a little faster than the speed does. This equation "
                      "(measured in laboratories) turns speed into oxygen "
                      "use, in millilitres of oxygen per kilogram of body "
                      "weight per minute.",
             "formula": "oxygen cost = −4.60 + 0.182258 × speed "
                        "+ 0.000104 × speed²",
             "work": f"−4.60 + 0.182258 × {st['velocity']:.1f} + "
                     f"0.000104 × {st['velocity']:.1f}² = "
                     f"{st['vo2']:.1f}"},
            {"title": "How much of your maximum you used",
             "plain": "Nobody can hold their absolute maximum for long. The "
                      "longer the race, the smaller the share of your "
                      "maximum you can sustain (see the table below). This "
                      "equation gives that share for a race of your length.",
             "formula": "share = 0.8 + 0.1894393 × e^(−0.012778 "
                        "× minutes) + 0.2989558 × "
                        "e^(−0.1932605 × minutes)",
             "work": f"0.8 + 0.1894393 × e^(−0.012778 × {t}) "
                     f"+ 0.2989558 × e^(−0.1932605 × {t}) = "
                     f"{st['fraction']:.3f}, or "
                     f"{st['fraction'] * 100:.1f}% of your maximum."},
            {"title": "Divide",
             "plain": "If running at that speed cost this much oxygen, and "
                      "you could only use that share of your maximum, then "
                      "your maximum (as shown by this race) must be the "
                      "first number divided by the second. That is your "
                      "VDOT.",
             "formula": "VDOT = oxygen cost ÷ share",
             "work": f"{st['vo2']:.1f} ÷ {st['fraction']:.3f} = "
                     f"{st['vdot']:.1f}"},
        ]}


def _fraction_table():
    return [{"time": _minutes_text(m),
             "share": f"{fitness.fraction_of_max(m) * 100:.0f}%"}
            for m in FRACTION_MINUTES]


def _times_for(vdot):
    """Race times for a score: {distance name: 'H:MM:SS'}."""
    return {name: fitness.format_time(fitness.time_from_vdot(
        vdot, fitness.DISTANCES[name])) for name in TABLE_DISTANCES}


def _score_table(mine):
    """Rows of race times for example scores, with your own score slotted in
    (marked) when you have one."""
    scores = [(float(s), False) for s in EXAMPLE_SCORES
              if mine is None or abs(s - mine) >= 0.05]
    if mine is not None:
        scores.append((mine, True))
    scores.sort(key=lambda pair: (pair[0], not pair[1]))
    rows = []
    for score, is_mine in scores:
        paces = fitness.training_paces(score)
        rows.append({"score": f"{score:.1f}" if is_mine else f"{score:g}",
                     "mine": is_mine, "times": _times_for(score),
                     "easy": fitness.format_pace(paces["easy"])})
    return rows


def _across_distances(summary):
    """Your score at each standard distance: the VDOT formula's time and the
    time the app actually predicts (Riegel's formula from your result)."""
    vdot = summary["vdot"]
    source = summary["source"]
    out = []
    for name in TABLE_DISTANCES:
        miles = fitness.DISTANCES[name]
        out.append({
            "name": name,
            "vdot_time": fitness.format_time(fitness.time_from_vdot(vdot, miles)),
            "predicted": fitness.format_time(fitness.predict_time(
                source["time_seconds"], source["distance_miles"], miles)),
        })
    return out


def _paces_table(summary):
    """The training paces and where each comes from."""
    p = summary["paces"]
    pct = lambda f: f"{f * 100:.0f}%"
    fraction = fitness.INTENSITY
    return [
        {"name": "Easy / long run", "pace": fitness.format_pace(p["easy"]),
         "range": f"{fitness.format_pace(p['easy_fast'])}–"
                  f"{fitness.format_pace(p['easy_slow'])}",
         "how": f"{pct(fraction['easy'])} of your maximum (the easy range is "
                f"{pct(fraction['easy_slow'])}–{pct(fraction['easy_fast'])})"},
        {"name": "Marathon pace", "pace": fitness.format_pace(p["marathon"]),
         "range": "", "how": "the pace of the marathon time your score gives"},
        {"name": "Half marathon pace",
         "pace": fitness.format_pace(p["half_marathon"]), "range": "",
         "how": "the pace of the half-marathon time your score gives"},
        {"name": "Tempo", "pace": fitness.format_pace(p["tempo"]), "range": "",
         "how": f"{pct(fraction['tempo'])} of your maximum: comfortably hard"},
        {"name": "Intervals", "pace": fitness.format_pace(p["interval"]),
         "range": "",
         "how": f"{pct(fraction['interval'])} of your maximum: hard repeats "
                "of 3 to 5 minutes"},
    ]


def _one_point(vdot):
    """What one point of VDOT is worth, at this level."""
    half = fitness.HALF_MARATHON_MILES
    now = fitness.time_from_vdot(vdot, half)
    better = fitness.time_from_vdot(vdot + 1, half)
    pace_now = fitness.training_paces(vdot)["tempo"]
    pace_better = fitness.training_paces(vdot + 1)["tempo"]
    return {"vdot": f"{vdot:.1f}",
            "half_seconds": round(now - better),
            "half_text": fitness.format_time(now - better),
            "tempo_seconds": round(pace_now - pace_better),
            "percent": f"{100 * (now - better) / now:.1f}"}


def _how_the_app_picks():
    """The rules, with the app's real settings filled in."""
    low, high = weather_adjust.IDEAL_LOW_F, weather_adjust.IDEAL_HIGH_F
    return {
        "min_miles": f"{fitness.MIN_MILES_FOR_FITNESS:.0f}",
        "ideal_low": low, "ideal_high": high,
        "hot_example_f": 85,
        "hot_example": f"{round(weather_adjust.slowdown(85) * 100, 1):g}",
        "window_weeks": run_estimate.WINDOW_DAYS // 7,
        "min_tempo_miles": f"{run_estimate.MIN_MILES:g}",
        "min_tempo_minutes": run_estimate.MIN_SECONDS // 60,
        "max_runs": run_estimate.MAX_RUNS_USED,
        "fair_runs": run_estimate.FAIR_RUNS,
        "min_runs_no_race": run_estimate.MIN_RUNS_NO_RACE,
        "blend_many": f"{round(run_estimate.BLEND_RECENT_RACE[0] * 100)}",
        "blend_few": f"{round(run_estimate.BLEND_RECENT_RACE[1] * 100)}",
        "blend_many_old": f"{round(run_estimate.BLEND_OLD_RACE[0] * 100)}",
        "blend_few_old": f"{round(run_estimate.BLEND_OLD_RACE[1] * 100)}",
        "max_shift": f"{run_estimate.MAX_SHIFT:g}",
        "old_race_months": round(run_estimate.OLD_RACE_DAYS / 30.4),
        "plan_change_min": f"{proposals.FITNESS_CHANGE_MIN:g}",
        "tempo_change_min": f"{proposals.TEMPO_CHANGE_MIN:g}",
        "weekly_gain": f"{pace_progress.MAX_WEEKLY_GAIN * 100:g}",
        "total_gain": f"{pace_progress.MAX_TOTAL_GAIN * 100:g}",
        "riegel": f"{fitness.RIEGEL_EXPONENT:g}",
        "ultra": f"{fitness.ULTRA_EXPONENT:g}",
    }


def _right_now(db_path, today, summary, real_rows, target):
    # real_rows: race results only (no tempo-run stand-ins)
    """How your current score came about, in plain facts (None without one)."""
    if not summary["has_data"]:
        return None
    import db
    logs = db.get_run_logs(db_path=db_path)
    est = run_estimate.estimate(logs, today, real_rows, target["miles"])
    source = summary["source"]
    facts = []
    if source.get("adjusted"):
        facts.append(("In use", f"{summary['vdot']:.1f}: your best race "
                      "result blended with your recent tempo runs"))
    else:
        facts.append(("In use", f"{summary['vdot']:.1f}: straight from "
                      f"{describe_result(source)}"))
    if est["has_estimate"]:
        facts.append(("From your race results alone",
                      f"{est['race_vdot']:.1f}" if est["race_vdot"] is not None
                      else "no race result yet"))
        facts.append(("From your tempo runs alone",
                      f"{est['estimate']:.1f} "
                      f"({len(est['runs'])} run{'' if len(est['runs']) == 1 else 's'}"
                      f" counted, {est['confidence']} confidence)"))
        facts.append(("How far toward the tempo runs",
                      f"{round(est['weight'] * 100)}% of the way"
                      + (", held back by the limit" if est["capped"] else "")))
    else:
        facts.append(("Tempo runs", "none count right now, so your score "
                      "comes from your race results alone"))
    return facts


def build(db_path, today=None):
    """Everything the page needs."""
    today = today or date.today()
    target = goals.view_target(db_path, today)
    rows = results.fitness_results(db_path, today)
    real = results.real_results(db_path)
    summary = fitness.fitness_summary(rows, target["goal_seconds"],
                                      target["miles"])
    row, is_yours = _worked_example(real, summary)
    mine = summary["vdot"] if summary["has_data"] else None
    steps = _steps(row)
    label = target["label"]
    race_word = ("half-marathon" if label == "Half Marathon"
                 else label.lower() if label == "Marathon" else label)
    view = {
        "has_score": summary["has_data"],
        "score": f"{mine:.1f}" if mine is not None else "",
        "race_label": label, "race_word": race_word,
        "example": {"text": describe_result(row), "yours": is_yours,
                    "adjusted": bool(row.get("actual_seconds")),
                    "vdot": f"{steps['numbers']['vdot']:.1f}",
                    "date": row.get("date") or ""},
        "steps": steps["list"],
        "fractions": _fraction_table(),
        "scores": _score_table(mine),
        "rules": _how_the_app_picks(),
        "one_point": _one_point(mine if mine is not None else 50.0),
        "one_point_is_yours": mine is not None,
    }
    if summary["has_data"]:
        source = summary["source"]
        view.update(
            based_on=("your recent tempo runs, blended with your best race "
                      "result" if source.get("adjusted")
                      else describe_result(source)),
            predicted=fitness.format_time(summary["predicted_seconds"]),
            predicted_pace=fitness.format_pace(summary["predicted_pace"]),
            across=_across_distances(summary),
            paces=_paces_table(summary),
            right_now=_right_now(db_path, today, summary, real, target))
    return view
