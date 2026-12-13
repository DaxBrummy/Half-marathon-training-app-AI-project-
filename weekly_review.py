"""
weekly_review.py - Everything the Weekly Review page shows (no web code).

The page looks back at one Monday-Sunday week and answers: what did I plan,
what did I actually do, and how is training going over time?

  * EVERY workout recorded that week is listed, not only the planned ones:
    runs, cross-training (rides, swims, walks, anything that isn't running or
    lifting) and strength sessions, planned or not. The planned workout for
    each day is shown beside them, with which workout counted for it.
  * Tiles and a by-kind table total the week.
  * The week is compared with your average over the 4 weeks before it.
  * Charts: the last 8 weeks (planned vs run miles), monthly miles, how your
    long runs have grown, and your predicted race time.
  * A history of your best times at each distance, marking personal bests.

The charts' numbers come from here; chart_spec.py turns them into pictures'
descriptions and webapp/review_views.py shows the page. Totals of "running
miles" never include cross-training or strength.
"""

from datetime import date, timedelta

import charts
import chart_spec
import db
import fitness
import goals
import plan_generator
import plan_store
import planedit
import results
import run_browser
import runlog
import score_data
import weather_lookup

MAX_WEEKS = 104          # how far back the week picker goes (two years)
TREND_WEEKS = 4          # the weeks before the chosen one that it is compared with
CHART_WEEKS = 8          # weeks in the planned-vs-run chart
CHART_MONTHS = 12        # months in the monthly-miles chart
MIN_CHANGE_MILES = 0.05  # smaller differences are called "about the same"
MIN_PACE_CHANGE = 3      # seconds per mile
SAME_DISTANCE = 0.04     # a logged race within 4% of a standard distance is that distance

KIND_NAMES = {"running": "Running", "cross": "Cross-training",
              "strength": "Strength"}
RUN_WORDS = {"easy": "easy", "long": "long", "tempo": "tempo",
             "intervals": "interval", "race": "race"}
MINUS = "−"


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def monday(day):
    return runlog.week_start(day)


def kind_of(log):
    """'running', 'cross' or 'strength' for a logged workout."""
    if log["workout_type"] == "strength":
        return "strength"
    if log["workout_type"] == "cross":
        return "cross"
    return "running"


def hours_minutes(seconds):
    """4500 -> '1 h 15 min'; 1800 -> '30 min'."""
    minutes = int(round((seconds or 0) / 60))
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes:02d} min" if hours else f"{minutes} min"


def _miles_text(miles):
    return f"{miles:.1f} mi"


def _signed(value, text):
    """'+3.1 mi' / '−2 min' for a difference (text has no sign)."""
    return ("+" if value > 0 else MINUS) + text


def _plural(count, word):
    return f"{count} {word}{'' if count == 1 else 's'}"


def race_word(label):
    """'half-marathon', 'marathon', '10K'... for chart titles and sentences."""
    return ("half-marathon" if label == "Half Marathon"
            else label.lower() if label == "Marathon" else label)


def _clock(text):
    """'2026-11-17T07:15:00' -> '7:15 AM' ('' when unknown)."""
    moment = weather_lookup.parse_local_time(text) if text else None
    if moment is None:
        return ""
    return moment.strftime("%I:%M %p").lstrip("0")


# ---------------------------------------------------------------------------
# Choosing a week
# ---------------------------------------------------------------------------
def week_list(logs, workouts, today):
    """Every Monday you can review, oldest first, ending with this week: from
    the first logged or planned workout (so a week you did nothing still shows)
    up to two years back."""
    this = monday(today)
    cutoff = today.isoformat()
    days = [l["date"] for l in logs if l["date"] <= cutoff]
    days += [w["date"] for w in workouts if w["date"] <= cutoff]
    first = monday(date.fromisoformat(min(days))) if days else this
    first = max(first, this - timedelta(weeks=MAX_WEEKS - 1))
    return [first + timedelta(weeks=i)
            for i in range((this - first).days // 7 + 1)]


def default_week(today, weeks):
    """This week, except on Monday and Tuesday when the week just finished is
    the one you want to look back at."""
    this = monday(today)
    if today.weekday() <= 1 and len(weeks) > 1:
        return this - timedelta(days=7)
    return this


def pick_week(text, today, weeks):
    """The Monday for ?week=2026-11-18 (any day of the week works). Nothing or
    nonsense gives the default; a date in the future gives this week; a date
    before the first week gives the first."""
    try:
        day = date.fromisoformat((text or "").strip())
    except ValueError:
        return default_week(today, weeks)
    return min(max(monday(day), weeks[0]), monday(today))


def _week_option(start, today):
    label = planedit.week_range(start.isoformat())
    if start.year != today.year:
        label += f", {start.year}"
    if start == monday(today):
        label += " · this week"
    return label


# ---------------------------------------------------------------------------
# One day, one workout
# ---------------------------------------------------------------------------
def _diff_text(workout, log):
    """How the counted run differed from the plan ('0.3 mi more than planned,
    12 s/mi faster than target'), or '' (nothing to say, or not both runs)."""
    if (workout["workout_type"] not in runlog.RUN_TYPES
            or log["workout_type"] not in runlog.RUN_TYPES
            or not log["distance_miles"]):
        return ""
    parts = []
    planned = workout["distance_miles"]
    if planned:
        gap = log["distance_miles"] - planned
        if abs(gap) >= 0.1:
            parts.append(f"{abs(gap):.1f} mi {'more' if gap > 0 else 'less'} "
                         "than planned")
    target = workout["target_pace_secs"]
    if target and log["duration_seconds"]:
        gap = target - log["duration_seconds"] / log["distance_miles"]
        if abs(gap) >= 5:
            parts.append(f"{round(abs(gap))} s/mi "
                         f"{'faster' if gap > 0 else 'slower'} than target")
    return ", ".join(parts)


def _activity(log, workout):
    """One recorded workout, ready to show. `workout` is the planned workout
    it counted for (or None for an extra)."""
    kind = kind_of(log)
    running = run_browser.is_running(log)
    counted = workout is not None
    return {
        "id": log["id"], "kind": kind, "kind_name": KIND_NAMES[kind],
        "type_key": log["workout_type"],
        "type": runlog.WORKOUT_TYPES.get(log["workout_type"],
                                         log["workout_type"]),
        "miles": log["distance_miles"] if running else 0.0,
        "miles_text": (f"{log['distance_miles']:.2f} mi" if running else ""),
        "time_text": fitness.format_time(log["duration_seconds"]),
        "pace_text": (runlog.pace_text(log["distance_miles"],
                                       log["duration_seconds"]) + " /mi"
                      if running else ""),
        "hr": log["avg_hr"] or "",
        "notes": log["notes"] or "",
        "clock": _clock(log.get("start_local")),
        "counted": counted,
        "diff": _diff_text(workout, log) if counted else "",
        "strava_url": (f"https://www.strava.com/activities/{log['strava_id']}"
                       if log.get("strava_id") else ""),
    }


def _planned(workout, status):
    kind = workout["workout_type"]
    return {
        "id": workout["id"], "type_key": kind,
        "label": planedit.PLAN_TYPES.get(kind, kind),
        "miles": workout["distance_miles"] or 0.0,
        "miles_text": (f"{workout['distance_miles']:.1f} mi"
                       if workout["distance_miles"] else ""),
        "pace_text": (fitness.format_pace(workout["target_pace_secs"]) + " /mi"
                      if workout["target_pace_secs"] else ""),
        "description": workout["description"] or "",
        "status": status, "status_text": planedit.STATUS_TEXT.get(status, ""),
    }


# ---------------------------------------------------------------------------
# A week's totals
# ---------------------------------------------------------------------------
def week_stats(logs):
    """Totals for a list of logged workouts (any kinds)."""
    runs = [l for l in logs if run_browser.is_running(l)]
    steady = [l for l in runs
              if l["workout_type"] in charts.STEADY_TYPES
              and l["distance_miles"] >= charts.MIN_PACE_MILES
              and l["duration_seconds"]]
    return {
        "count": len(logs), "runs": len(runs),
        "miles": sum(l["distance_miles"] for l in runs),
        "seconds": sum(l["duration_seconds"] or 0 for l in logs),
        "longest": max((l["distance_miles"] for l in runs), default=0.0),
        "steady_miles": sum(l["distance_miles"] for l in steady),
        "steady_seconds": sum(l["duration_seconds"] for l in steady),
        "hrs": [l["avg_hr"] for l in steady if l["avg_hr"]],
    }


def _kind_rows(logs):
    """The by-kind table: running, cross-training, strength (only the kinds
    you did), with a total row when there is more than one."""
    rows = []
    for key, name in KIND_NAMES.items():
        chosen = [l for l in logs if kind_of(l) == key]
        if not chosen:
            continue
        stats = week_stats(chosen)
        hrs = [l["avg_hr"] for l in chosen if l["avg_hr"]]
        detail = ""
        if key == "running":
            counts = {}
            for log in chosen:
                counts[log["workout_type"]] = counts.get(log["workout_type"], 0) + 1
            detail = ", ".join(
                _plural(counts[t], RUN_WORDS[t] + " run")
                for t in runlog.RUN_TYPES if t in counts)
        rows.append({
            "name": name, "count": len(chosen), "detail": detail,
            "time_text": hours_minutes(stats["seconds"]),
            "miles_text": _miles_text(stats["miles"]) if key == "running" else "",
            "hr": round(sum(hrs) / len(hrs)) if hrs else "",
        })
    return rows


def _week_tiles(logs, workouts, statuses, stats):
    planned_miles = sum(w["distance_miles"] or 0 for w in workouts
                        if w["workout_type"] in runlog.RUN_TYPES)
    counts = {key: sum(1 for l in logs if kind_of(l) == key)
              for key in KIND_NAMES}
    breakdown = [_plural(counts["running"], "run") if counts["running"] else "",
                 f"{counts['cross']} cross-training" if counts["cross"] else "",
                 f"{counts['strength']} strength" if counts["strength"] else ""]
    planned_total = sum(1 for s in statuses if s != "rest")
    done = sum(1 for s in statuses if s == "done")
    missed = sum(1 for s in statuses if s == "missed")
    left = sum(1 for s in statuses if s in ("today", "upcoming"))
    if not planned_total:
        plan_sub = "no workouts planned"
    else:
        bits = [f"{missed} missed" if missed else "",
                f"{left} still to do" if left else ""]
        plan_sub = " · ".join(b for b in bits if b) or "all done"
    return [
        {"label": "Running miles", "value": _miles_text(stats["miles"]),
         "sub": (f"of {_miles_text(planned_miles)} planned"
                 + (f" ({round(100 * stats['miles'] / planned_miles)}%)"
                    if planned_miles else "")
                 if planned_miles else "none planned this week")},
        {"label": "All workouts", "value": str(stats["count"]),
         "sub": " · ".join(b for b in breakdown if b) or "none recorded"},
        {"label": "Planned workouts done",
         "value": f"{done} of {planned_total}" if planned_total else "—",
         "sub": plan_sub},
        {"label": "Total time",
         "value": hours_minutes(stats["seconds"]) if stats["count"] else "—",
         "sub": "all workouts"},
    ]


# ---------------------------------------------------------------------------
# This week against the weeks before it
# ---------------------------------------------------------------------------
def _before_weeks(start, first_data, count=TREND_WEEKS):
    """The Mondays of the `count` weeks before `start`, but never a week
    before your first workout (a week you hadn't started isn't a rest week)."""
    weeks = [start - timedelta(weeks=k) for k in range(count, 0, -1)]
    return [w for w in weeks if w >= first_data]


def _pooled_pace(items):
    miles = sum(s["steady_miles"] for s in items)
    return sum(s["steady_seconds"] for s in items) / miles if miles else None


def _mean_hr(items):
    hrs = [hr for s in items for hr in s["hrs"]]
    return sum(hrs) / len(hrs) if hrs else None


def _miles_change(this, average):
    gap = this - average
    if abs(gap) < MIN_CHANGE_MILES:
        return "about the same"
    text = _signed(gap, f"{abs(gap):.1f} mi")
    if average:
        text += f" ({_signed(gap, str(round(100 * abs(gap) / average)) + '%')})"
    return text


def _trend_rows(this, earlier):
    """[{label, this, average, change}] comparing a week's stats with the
    average of the earlier weeks' stats."""
    n = len(earlier)
    mean = lambda key: sum(s[key] for s in earlier) / n
    rows = []

    avg_miles = mean("miles")
    rows.append({"label": "Running miles", "this": _miles_text(this["miles"]),
                 "average": _miles_text(avg_miles),
                 "change": _miles_change(this["miles"], avg_miles)})

    avg_count = mean("count")
    gap = this["count"] - avg_count
    rows.append({"label": "Workouts (all kinds)", "this": str(this["count"]),
                 "average": f"{avg_count:.1f}",
                 "change": ("about the same" if abs(gap) < 0.25
                            else _signed(gap, f"{abs(gap):.1f}"))})

    avg_seconds = mean("seconds")
    gap = this["seconds"] - avg_seconds
    rows.append({"label": "Total time", "this": hours_minutes(this["seconds"]),
                 "average": hours_minutes(avg_seconds),
                 "change": ("about the same" if abs(gap) < 120
                            else _signed(gap, hours_minutes(abs(gap))))})

    with_runs = [s["longest"] for s in earlier if s["runs"]]
    avg_long = sum(with_runs) / len(with_runs) if with_runs else None
    rows.append({"label": "Longest run",
                 "this": _miles_text(this["longest"]) if this["runs"] else "—",
                 "average": _miles_text(avg_long) if avg_long else "—",
                 "change": (_miles_change(this["longest"], avg_long)
                            if avg_long and this["runs"] else "")})

    pace_now, pace_then = _pooled_pace([this]), _pooled_pace(earlier)
    change = ""
    if pace_now and pace_then:
        gap = pace_then - pace_now
        change = ("about the same" if abs(gap) < MIN_PACE_CHANGE else
                  f"{round(abs(gap))} s/mi {'faster' if gap > 0 else 'slower'}")
    rows.append({"label": "Easy and long run pace",
                 "this": fitness.format_pace(pace_now) + " /mi" if pace_now else "—",
                 "average": fitness.format_pace(pace_then) + " /mi" if pace_then else "—",
                 "change": change})

    hr_now, hr_then = _mean_hr([this]), _mean_hr(earlier)
    change = ""
    if hr_now and hr_then:
        gap = hr_now - hr_then
        change = ("about the same" if abs(gap) < 1 else
                  _signed(gap, f"{abs(round(gap))} bpm"))
    rows.append({"label": "Easy and long run heart rate",
                 "this": f"{hr_now:.0f} bpm" if hr_now else "—",
                 "average": f"{hr_then:.0f} bpm" if hr_then else "—",
                 "change": change})
    return rows


def _predicted_as_of(history, day):
    """The prediction in force on `day`: the latest point dated on or before it."""
    known = [seconds for when, seconds in history if when <= day]
    return known[-1] if known else None


def _prediction_line(history, race_label, start, today):
    """'Predicted half-marathon time at the end of this week: 1:52:30, 2:15
    faster than 4 weeks earlier' (None with no results)."""
    end = min(start + timedelta(days=6), today)
    now = _predicted_as_of(history, end)
    if now is None:
        return None
    earlier = _predicted_as_of(history, start - timedelta(weeks=TREND_WEEKS))
    word = race_word(race_label)
    when = "now" if end == today else "at the end of this week"
    text = f"Predicted {word} time {when}: {fitness.format_time(now)}"
    if earlier is not None and round(earlier - now):
        gap = earlier - now
        text += (f", {fitness.format_time(abs(gap))} "
                 f"{'faster' if gap > 0 else 'slower'} than "
                 f"{TREND_WEEKS} weeks earlier")
    elif earlier is not None:
        text += f", no change from {TREND_WEEKS} weeks earlier"
    return text + "."


# ---------------------------------------------------------------------------
# Chart data
# ---------------------------------------------------------------------------
def _trim_leading(rows, has_data):
    """Drop the empty rows at the start (a new user shouldn't see 12 blank
    months)."""
    for index, row in enumerate(rows):
        if has_data(row):
            return rows[index:]
    return []


def week_chart_rows(logs, workouts, selected, today):
    """The last CHART_WEEKS weeks ending with the chosen one, as
    charts.weekly_mileage rows (is_current marks the chosen week)."""
    weeks = [{"week_number": i, "start_date":
              (selected - timedelta(weeks=CHART_WEEKS - 1 - i)).isoformat()}
             for i in range(CHART_WEEKS)]
    rows = charts.weekly_mileage(weeks, workouts, logs, today)
    for row in rows:
        row["is_current"] = row["start"] == selected.isoformat()
    return _trim_leading(rows, lambda r: r["planned"] or r["actual"])


def _add_months(first_of_month, count):
    month = first_of_month.month - 1 + count
    return first_of_month.replace(year=first_of_month.year + month // 12,
                                  month=month % 12 + 1, day=1)


def month_chart_rows(logs, selected, today):
    """Running miles per month for the CHART_MONTHS months ending with the
    chosen week's month: [{"start" (first of month), "actual", "runs",
    "longest", "is_current" (holds the chosen week), "in_progress"}]. Planned
    miles aren't shown by month: a plan rarely starts on the 1st, so a month's
    plan would only be part of the month."""
    last = selected.replace(day=1)
    rows = []
    for back in range(CHART_MONTHS - 1, -1, -1):
        first = _add_months(last, -back)
        after = _add_months(first, 1)
        key = first.isoformat()[:7]
        runs = [l for l in logs if l["date"][:7] == key
                and run_browser.is_running(l)]
        rows.append({
            "start": first,
            "actual": round(sum(l["distance_miles"] for l in runs), 1),
            "runs": len(runs),
            "longest": max((l["distance_miles"] for l in runs), default=0.0),
            "is_current": first <= selected < after,
            "in_progress": first <= today < after,
        })
    return _trim_leading(rows, lambda r: r["actual"])


def long_run_data(logs, workouts, today):
    """(done, planned) for the long-run chart.
    done: the long runs you did, oldest first (runs logged as "long", plus any
    run that counted for a planned long run) as {"id","date","miles","seconds",
    "pace","hr","type","planned_miles"}.
    planned: every planned long run, past and future, as {"date","miles",
    "status","done_miles"}."""
    by_id = {w["id"]: w for w in workouts}
    long_plans = {w["id"]: w for w in workouts
                  if w["workout_type"] == "long" and w["distance_miles"]}
    done = []
    for log in sorted(logs, key=lambda l: (l["date"], l["id"])):
        if not run_browser.is_running(log):
            continue
        plan = by_id.get(log["workout_id"])
        if log["workout_type"] != "long" and log["workout_id"] not in long_plans:
            continue
        done.append({
            "id": log["id"], "date": date.fromisoformat(log["date"]),
            "miles": log["distance_miles"], "seconds": log["duration_seconds"],
            "pace": (log["duration_seconds"] / log["distance_miles"]
                     if log["duration_seconds"] else None),
            "hr": log["avg_hr"], "type": log["workout_type"],
            "planned_miles": plan["distance_miles"] if plan else None})
    counted = {l["workout_id"]: l for l in logs if l["workout_id"] is not None}
    planned = []
    for plan in sorted(long_plans.values(), key=lambda w: (w["date"], w["id"])):
        log = counted.get(plan["id"])
        status = planedit.workout_status(plan, set(counted), today)
        planned.append({"date": date.fromisoformat(plan["date"]),
                        "miles": plan["distance_miles"], "status": status,
                        "done_miles": (log["distance_miles"]
                                       if log and log["distance_miles"] else None)})
    return done, planned


# ---------------------------------------------------------------------------
# Best times history
# ---------------------------------------------------------------------------
def _distance_group(row):
    """(name, miles) of the standard distance a result belongs to. A logged
    race of 6.19 miles is a 10K; one that matches nothing is named by its
    length."""
    miles = row["distance_miles"]
    label = row.get("distance_label")
    if label in fitness.DISTANCES:
        return label, fitness.DISTANCES[label]
    for name, standard in fitness.DISTANCES.items():
        if abs(miles - standard) / standard <= SAME_DISTANCE:
            return name, standard
    return (label if label and label != results.RACE_RUN_LABEL
            else f"{miles:.1f} miles"), miles


def best_times_history(db_path, race_label, race_miles):
    """Every result, grouped by distance (shortest first), each group's rows
    newest first with the change from the result before it and whether it was
    a personal best when it was run. Times that were weather-adjusted compare
    by the adjusted time (what counts for fitness) and say so."""
    grouped = {}
    for row in results.real_results(db_path):
        name, miles = _distance_group(row)
        grouped.setdefault((miles, name), []).append(row)
    out = []
    for (miles, name), rows in sorted(grouped.items()):
        rows.sort(key=lambda r: (r["date"], r["id"] or 0))
        best_so_far, previous, shown = None, None, []
        for row in rows:
            counted = row["time_seconds"]
            actual = row.get("actual_seconds") or counted
            record = best_so_far is None or counted < best_so_far
            if previous is None:
                change = "first result"
            else:
                gap = previous - counted
                change = ("same time" if not round(gap) else
                          f"{fitness.format_time(abs(gap))} "
                          f"{'faster' if gap > 0 else 'slower'}")
            shown.append({
                "date": row["date"],
                "date_text": date.fromisoformat(row["date"]).strftime(
                    "%b %d, %Y").replace(" 0", " "),
                "time_text": results.time_phrase(row),
                "pace_text": fitness.format_pace(
                    fitness.pace_from_result(actual, row["distance_miles"])),
                "as_race": fitness.format_time(fitness.riegel_predict(
                    counted, row["distance_miles"], race_miles)),
                "change": change, "record": record and previous is not None,
                "first": previous is None,
                "counted": counted,
                "logged": row.get("distance_label") == results.RACE_RUN_LABEL,
                "notes": row.get("notes") or ""})
            best_so_far = counted if best_so_far is None else min(best_so_far, counted)
            previous = counted
        best = min(shown, key=lambda r: (r["counted"], r["date"]))
        for item in shown:
            item["is_best"] = item is best
        out.append({"name": name, "count": len(shown),
                    "best_text": fitness.format_time(best["counted"]),
                    "best_date": best["date_text"],
                    "rows": list(reversed(shown))})
    return out


# ---------------------------------------------------------------------------
# The whole page
# ---------------------------------------------------------------------------
def _plan_note(plan_weeks, start):
    """'Plan week 5 of 18 · build' for a week inside the plan, else ''."""
    for week in plan_weeks:
        if week["start_date"] == start.isoformat():
            text = (f"Plan week {week['week_number']} of {len(plan_weeks)} "
                    f"· {planedit.phase_name(week['phase'])}")
            if plan_generator.is_cutback_week(week["week_number"],
                                              week["phase"]):
                text += ", cutback week"
            return text
    return ""


def _score_tile(scores, start):
    """The week's score as one more tile (nothing when it has no score)."""
    week = scores.week(start.isoformat()) if scores else None
    if week is None:
        return []
    return [{"label": "Week score" + (" so far" if week["so_far"] else ""),
             "value": week["score"],
             "sub": f"{week['detail']} \u00b7 {week['band_short']}"}]


def build_review(logs, workouts, plan_weeks, start, today, prediction_history,
                 race_label, scores=None):
    """The top part of the page: the chosen week day by day, its totals and
    its comparison with the weeks before. `scores` (a score_data.Scores)
    adds each counted run's score and the week's score."""
    end = start + timedelta(days=6)
    week_workouts = [w for w in workouts
                     if start.isoformat() <= w["date"] <= end.isoformat()]
    week_logs = [l for l in logs
                 if start.isoformat() <= l["date"] <= end.isoformat()]
    by_workout = {l["workout_id"]: l for l in week_logs
                  if l["workout_id"] is not None}
    completed = set(by_workout)
    plan_for = {w["date"]: w for w in week_workouts}
    statuses, days = [], []
    for offset in range(7):
        day = start + timedelta(days=offset)
        iso = day.isoformat()
        workout = plan_for.get(iso)
        status = planedit.workout_status(workout, completed, today) \
            if workout else None
        if status:
            statuses.append(status)
        counted_log = by_workout.get(workout["id"]) if workout else None
        todays = sorted((l for l in week_logs if l["date"] == iso),
                        key=lambda l: (l.get("start_local") or "", l["id"]))
        activities = [_activity(l, workout if l is counted_log else None)
                      for l in todays]
        for a in activities:
            a["score"] = scores.run(a["id"]) if scores else None
        activities.sort(key=lambda a: not a["counted"])      # counted one first
        days.append({
            "date": iso, "day": day.strftime("%a"),
            "date_text": day.strftime("%b %d").replace(" 0", " "),
            "is_today": day == today, "is_future": day > today,
            "planned": _planned(workout, status) if workout else None,
            "activities": activities,
        })

    stats = week_stats(week_logs)
    first_data = monday(date.fromisoformat(min(
        [l["date"] for l in logs] or [today.isoformat()])))
    earlier_weeks = _before_weeks(start, first_data)
    trend, trend_note = None, ""
    if earlier_weeks:
        earlier = [week_stats([l for l in logs
                               if w.isoformat() <= l["date"]
                               <= (w + timedelta(days=6)).isoformat()])
                   for w in earlier_weeks]
        trend = _trend_rows(stats, earlier)
        trend_note = (f"Average of the {len(earlier_weeks)} weeks before"
                      if len(earlier_weeks) > 1 else "The week before")
    return {
        "start": start, "end": end,
        "label": planedit.week_range(start.isoformat()),
        "year": start.year,
        "is_current": start == monday(today),
        "plan_note": _plan_note(plan_weeks, start),
        "days": days,
        "tiles": _week_tiles(week_logs, week_workouts, statuses, stats)
        + _score_tile(scores, start),
        "kinds": _kind_rows(week_logs),
        "has_workouts": bool(week_logs),
        "has_plan": any(w["workout_type"] != "rest" for w in week_workouts),
        "trend": trend, "trend_note": trend_note,
        "prediction": _prediction_line(prediction_history, race_label, start,
                                       today),
    }


def review_page(db_path, week_text, today):
    """Everything the Weekly Review page needs for ?week=week_text:
    {"review", "weeks" (picker options), "prev", "next", "current", "specs",
    "tables", "history", "race_label"}."""
    plan_store.link_logs_to_workouts(db_path)
    logs = db.get_run_logs(db_path=db_path)
    workouts = db.get_workouts(db_path=db_path)
    plan_weeks = db.get_plan_weeks(db_path)
    weeks = week_list(logs, workouts, today)
    start = pick_week(week_text, today, weeks)

    target = goals.view_target(db_path, today)
    history = charts.predicted_history(results.fitness_results(db_path, today),
                                       target["miles"])
    review = build_review(logs, workouts, plan_weeks, start, today, history,
                          target["label"],
                          scores=score_data.Scores(db_path, today))

    week_rows = week_chart_rows(logs, workouts, start, today)
    month_rows = month_chart_rows(logs, start, today)
    done, planned = long_run_data(logs, workouts, today)
    word = race_word(target["label"])
    specs = [
        chart_spec.review_weeks_spec(week_rows, review["is_current"]),
        chart_spec.review_months_spec(month_rows),
        chart_spec.long_run_spec(done, planned),
        chart_spec.predicted_spec(history, target["goal_seconds"],
                                  target["miles"], word),
    ]
    specs[3]["title"] = "Predicted " + word
    index = weeks.index(start)
    return {
        "review": review,
        "weeks": [{"value": w.isoformat(), "label": _week_option(w, today),
                   "selected": w == start} for w in reversed(weeks)],
        "prev": weeks[index - 1].isoformat() if index else None,
        "next": (weeks[index + 1].isoformat()
                 if index + 1 < len(weeks) else None),
        "current": monday(today).isoformat(),
        "specs": specs,
        "tables": chart_tables(week_rows, month_rows, done, planned, history,
                               word),
        "history": best_times_history(db_path, target["label"],
                                      target["miles"]),
        "race_label": target["label"], "race_word": word,
    }


def chart_tables(week_rows, month_rows, done, planned, history, word):
    """The 'view as table' text of each chart: {chart id: (headings, rows)}."""
    return {
        "review-weeks": (
            ["Week", "Planned (mi)", "Run (mi)"],
            [[planedit.week_range(r["start"]), f"{r['planned']:.1f}",
              f"{r['actual']:.1f}"] for r in week_rows]),
        "review-months": (
            ["Month", "Run (mi)", "Runs"],
            [[r["start"].strftime("%B %Y"), f"{r['actual']:.1f}",
              str(r["runs"])] for r in month_rows]),
        "review-long": (
            ["Date", "Planned long run (mi)", "Done (mi)"],
            _long_table(done, planned)),
        "predicted": (
            ["Date", "Predicted " + word],
            [[d.isoformat(), fitness.format_time(t)] for d, t in history]),
    }


def _long_table(done, planned):
    rows = {}
    for item in planned:
        rows[item["date"]] = [f"{item['miles']:.1f}", ""]
    for item in done:
        rows.setdefault(item["date"], ["", ""])[1] = f"{item['miles']:.1f}"
    return [[day.isoformat()] + rows[day] for day in sorted(rows)]
