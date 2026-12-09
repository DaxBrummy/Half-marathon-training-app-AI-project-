"""
run_estimate.py - Fitness from your ordinary tempo runs, between races.

Race results are the best evidence of fitness (see fitness.py), but you only
race now and then, so on their own they would let your predicted time and
plan go stale. This module lets recent TEMPO runs nudge your fitness score,
carefully:

  * Only tempo runs count. A tempo run is meant to be comfortably hard (about
    88% of max effort), so its pace says something about fitness. An easy run
    is run at whatever feels relaxed, which says very little, so easy and
    long runs are only used for a gentle "is your easy pace easy?" check.
  * Short runs (under 2 miles or 15 minutes) are ignored, and only the last
    8 weeks count.
  * A race or best time you add REPLACES older tempo evidence: only tempo runs
    dated after your newest result count.
  * The middle (median) of up to your 4 newest qualifying tempo runs is used,
    so one odd run can't swing things.
  * The estimate is BLENDED with your race fitness rather than replacing it
    (a tempo run logged with a warm-up, or on a hot or hilly day, reads
    slower than the truth): half the way with 3 or more runs, a third of the
    way with fewer. Until your race result is over 6 months old the blend
    can't move more than 3 points from it. With no race result at all, 2 or
    more tempo runs are enough to start.
  * Results are rounded to the nearest half point so small changes day to
    day don't keep rewriting your plan.
  * If you gave a run's temperature and it was hotter than 75 F or colder than 50 F, the run
    counts at the pace it would have been in ideal conditions
    (weather_adjust.py), so a hot day doesn't read as lost fitness. Runs
    with no temperature are used exactly as logged.

adjusted_results() turns each tempo-run date into one stand-in "result" that
results.fitness_results() adds to your real ones, so every screen (Best
Times, predictions, plan, suggestions, charts) uses the same fitness score.
"""

from datetime import date, timedelta

import fitness
import weather_adjust

WINDOW_DAYS = 56
MIN_MILES = 2.0
MIN_SECONDS = 15 * 60
MAX_RUNS_USED = 4
SANE_VDOT = (25.0, 85.0)
DIFFERENCE_NOTE = 1.5       # VDOT points before we comment on a difference
OLD_RACE_DAYS = 183         # a race this old no longer holds the blend back
MAX_SHIFT = 3.0             # most the blend may move from a recent race
FAIR_RUNS = 3               # this many tempo runs (or more) give "fair" confidence
MIN_RUNS_NO_RACE = 2        # with no race result, this many tempo runs are enough to start
# How far the blend moves from your race fitness toward the tempo-run
# estimate: (with FAIR_RUNS or more runs, with fewer). A race older than
# OLD_RACE_DAYS has gone stale, so the tempo runs are trusted more.
BLEND_RECENT_RACE = (0.5, 0.3)
BLEND_OLD_RACE = (0.8, 0.5)
LABEL = "Tempo-run estimate"


def _median(values):
    ordered = sorted(values)
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else (
        ordered[mid - 1] + ordered[mid]) / 2


def _iso(d):
    return d.isoformat() if isinstance(d, date) else d


def qualifying_runs(run_logs):
    """Every tempo run that is long enough to mean something, oldest first:
    [{"date" (text), "miles", "seconds", "pace" (as run), "temp_f",
    "adj_pace" (as it would be in ideal weather), "vdot"}]. The vdot comes
    from adj_pace, which equals pace when the weather made no difference."""
    found = []
    for log in run_logs:
        if log["workout_type"] != "tempo":
            continue
        miles, seconds = log["distance_miles"] or 0, log["duration_seconds"] or 0
        if miles < MIN_MILES or seconds < MIN_SECONDS:
            continue
        pace = seconds / miles
        temp_f = log.get("temp_f")
        adj_pace = weather_adjust.adjust_pace(pace, temp_f)
        vdot = fitness.vdot_at_intensity(adj_pace, fitness.INTENSITY["tempo"])
        if not SANE_VDOT[0] <= vdot <= SANE_VDOT[1]:
            continue
        found.append({"date": log["date"], "miles": miles, "seconds": seconds,
                      "pace": pace, "temp_f": temp_f, "adj_pace": adj_pace,
                      "vdot": vdot})
    found.sort(key=lambda r: r["date"])
    return found


def tempo_runs(run_logs, today, real_results=()):
    """The tempo runs that count on `today`, newest first: within the window
    and dated after your newest real result."""
    return _runs_as_of(qualifying_runs(run_logs), real_results, today)


def _runs_as_of(qualifying, real_results, day):
    day_text = day.isoformat()
    earliest = (day - timedelta(days=WINDOW_DAYS)).isoformat()
    known = [r["date"] for r in real_results if r["date"] <= day_text]
    after = max(known) if known else ""
    runs = [r for r in qualifying
            if earliest <= r["date"] <= day_text and r["date"] > after]
    runs.sort(key=lambda r: r["date"], reverse=True)
    return runs[:MAX_RUNS_USED]


def evidence(qualifying, real_results, day):
    """
    What the tempo runs say as of `day`, or None if they say nothing.
    Keys: runs (used, newest first), estimate (VDOT from runs alone),
    confidence ("low"/"fair"), base_vdot / base_source (your race fitness,
    or None), weight (how far the blend moves toward the estimate),
    vdot (the blended score actually used, rounded to a half point), capped.
    """
    runs = _runs_as_of(qualifying, real_results, day)
    if not runs:
        return None
    estimate = _median([r["vdot"] for r in runs])
    confidence = "fair" if len(runs) >= FAIR_RUNS else "low"
    known = [r for r in real_results if r["date"] <= day.isoformat()]
    base_vdot, source = fitness.best_fitness_source(known) if known else (None, None)
    capped = False
    if base_vdot is None:
        if len(runs) < MIN_RUNS_NO_RACE:
            return None             # one run alone is too thin to build on
        weight, blended = 1.0, estimate
    else:
        age = (day - date.fromisoformat(source["date"])).days
        old = age > OLD_RACE_DAYS
        many, few = BLEND_OLD_RACE if old else BLEND_RECENT_RACE
        weight = many if confidence == "fair" else few
        blended = base_vdot + weight * (estimate - base_vdot)
        if not old and abs(blended - base_vdot) > MAX_SHIFT:
            blended = base_vdot + MAX_SHIFT * (1 if blended > base_vdot else -1)
            capped = True
    return {"runs": runs, "estimate": estimate, "confidence": confidence,
            "base_vdot": base_vdot, "base_source": source, "weight": weight,
            "vdot": round(blended * 2) / 2, "capped": capped}


def adjusted_results(real_results, run_logs, today=None):
    """
    Stand-in results, one per tempo-run date, that carry the blended fitness
    (see evidence()). They look like Best Times rows (a 10K-sized result) plus
    "adjusted": True, which fitness.best_fitness_source() understands.
    """
    today = today or date.today()
    qualifying = [r for r in qualifying_runs(run_logs)
                  if r["date"] <= today.isoformat()]
    rows = []
    miles = fitness.DISTANCES["10K"]
    for day_text in sorted({r["date"] for r in qualifying}):
        day = date.fromisoformat(day_text)
        found = evidence(qualifying, real_results, day)
        if found is None:
            continue
        rows.append({
            "id": None, "distance_label": LABEL, "distance_miles": miles,
            "time_seconds": fitness.time_from_vdot(found["vdot"], miles),
            "date": day_text, "notes": "", "adjusted": True,
            "runs": len(found["runs"]), "estimate": found["estimate"],
            "weather_adjusted_runs": sum(
                1 for r in found["runs"]
                if weather_adjust.is_adjusted(r["temp_f"])),
            "base_vdot": found["base_vdot"], "weight": found["weight"],
            "base_source": found["base_source"]})
    return rows


def easy_check(run_logs, today, race_vdot):
    """
    Compare your average easy/long pace over the window with the easy range
    your fitness suggests (runs in weather hotter than 75 F or colder than 50 F count at their
    ideal-conditions pace). Returns None (not enough runs or no fitness) or
    {"pace", "verdict": "fast"|"in_range"|"slow", "low", "high", "runs"}.
    """
    if race_vdot is None:
        return None
    earliest = (today - timedelta(days=WINDOW_DAYS)).isoformat()
    miles = seconds = count = 0
    for log in run_logs:
        if (log["workout_type"] in ("easy", "long")
                and earliest <= log["date"] <= today.isoformat()
                and (log["distance_miles"] or 0) >= 1.0
                and log["duration_seconds"]):
            miles += log["distance_miles"]
            seconds += weather_adjust.adjust_seconds(
                log["duration_seconds"], log.get("temp_f"))
            count += 1
    if count < 3:
        return None
    pace = seconds / miles
    paces = fitness.training_paces(race_vdot)
    fast, slow = paces["easy_fast"], paces["easy_slow"]
    verdict = ("fast" if pace < fast - 10 else
               "slow" if pace > slow + 30 else "in_range")
    return {"pace": pace, "verdict": verdict, "low": fast, "high": slow,
            "runs": count}


def estimate(run_logs, today=None, real_results=(), race_miles=None):
    """
    What the Best Times card shows. `real_results` are your race results and
    best times (NOT the stand-ins). Always has "has_estimate"; when True also
      vdot (the score now in use), estimate (from tempo runs alone), runs,
      confidence, weight, capped, race_vdot (or None), predicted_seconds,
      comment ("higher" | "lower" | "similar" | None).
    "easy" holds the easy-pace check (or None).
    """
    today = today or date.today()
    logs = list(run_logs)
    real = list(real_results)
    found = evidence(qualifying_runs(logs), real, today)
    base_vdot, _ = (fitness.best_fitness_source(real) if real else (None, None))
    used = found["vdot"] if found else base_vdot
    result = {"has_estimate": False, "runs": [], "race_vdot": base_vdot,
              "easy": easy_check(logs, today, used)}
    if found is None:
        return result
    result.update(has_estimate=True, vdot=found["vdot"],
                  estimate=found["estimate"], runs=found["runs"],
                  confidence=found["confidence"], weight=found["weight"],
                  capped=found["capped"])
    if race_miles:
        result["predicted_seconds"] = fitness.time_from_vdot(found["vdot"],
                                                             race_miles)
    if base_vdot is not None:
        diff = found["estimate"] - base_vdot
        result["comment"] = ("higher" if diff >= DIFFERENCE_NOTE else
                             "lower" if diff <= -DIFFERENCE_NOTE else "similar")
    else:
        result["comment"] = None
    return result
