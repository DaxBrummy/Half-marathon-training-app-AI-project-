"""
chart_spec.py - Describes each chart as plain data for the browser to draw.

The Charts page draws its charts in the browser (webapp/static/charts.js) so
you can hover over a point for its details and click a chart to open a big
version with summary numbers. This file prepares everything that needs the
app's own knowledge: which points exist, how each is described when you hover
over it, and the summary numbers shown in the expanded view. No drawing here,
and no matplotlib.

A spec is a dict that becomes JSON. "kind" is "bars" (weekly mileage) or
"time" (points over dates). Dates travel as days since 1970-01-01.
"""

from datetime import date

import charts
import fitness
import planedit

EPOCH = date(1970, 1, 1)


def _day(d):
    return (d - EPOCH).days


def _nice_date(d):
    return d.strftime("%a %b %d, %Y").replace(" 0", " ")


def _miles(x):
    return f"{x:.1f}".rstrip("0").rstrip(".") if x != int(x) else f"{int(x)}"


def _duration(seconds):
    return fitness.format_time(seconds)


# ---------------------------------------------------------------------------
# Weekly mileage
# ---------------------------------------------------------------------------
def mileage_spec(rows):
    spec = {"id": "mileage", "title": "Weekly mileage", "kind": "bars",
            "ylabel": "Miles", "yfmt": "num",
            "empty": "No training plan yet. Generate one on the Plan tab and "
                     "your weeks will appear here.",
            "legend": [{"name": "Planned", "color": "grey"},
                       {"name": "Actual", "color": "blue"}],
            "groups": [], "stats": []}
    if not rows:
        return spec
    for r in rows:
        start = date.fromisoformat(r["start"])
        lines = [f"Planned: {r['planned']:.1f} mi"]
        if r["is_future"]:
            lines.append("Actual: not yet")
        else:
            share = (f" ({round(100 * r['actual'] / r['planned'])}% of plan)"
                     if r["planned"] else "")
            lines.append(f"Actual: {r['actual']:.1f} mi{share}")
        if r["is_current"]:
            lines.append("This week")
        spec["groups"].append({
            "label": start.strftime("%b %d").replace(" 0", " "),
            "title": "Week of " + planedit.week_range(r["start"]),
            "planned": r["planned"],
            "actual": None if r["is_future"] else r["actual"],
            "current": r["is_current"], "lines": lines})
    done = [r for r in rows if not r["is_future"]]
    planned = sum(r["planned"] for r in done)
    actual = sum(r["actual"] for r in done)
    stats = [["Weeks in plan", str(len(rows))],
             ["Planned so far", f"{planned:.1f} mi"],
             ["Run so far", f"{actual:.1f} mi"]]
    if planned:
        stats.append(["Completed", f"{round(100 * actual / planned)}% of plan"])
    if done:
        best = max(done, key=lambda r: r["actual"])
        stats.append(["Biggest week", f"{best['actual']:.1f} mi "
                      f"({planedit.week_range(best['start'])})"])
    top = max(rows, key=lambda r: r["planned"])
    stats.append(["Peak planned week", f"{top['planned']:.1f} mi "
                  f"({planedit.week_range(top['start'])})"])
    spec["stats"] = stats
    return spec


# ---------------------------------------------------------------------------
# Pace trend
# ---------------------------------------------------------------------------
def pace_spec(pace, run_logs, goal_pace):
    """The Pace trend chart. It is zoomed on where most of your runs are (see
    charts.pace_window): runs far outside that range are left off the chart and
    listed under it ("outliers"), and the goal pace is drawn only when it
    falls inside the zoomed range, otherwise it is a note."""
    spec = {"id": "pace", "title": "Pace trend", "kind": "time",
            "ylabel": "Pace per mile (faster is higher)", "yfmt": "pace",
            "yinvert": True,
            "empty": "No runs logged yet. Log easy, long or tempo runs and "
                     "your pace trend will appear here.",
            "series": [], "refs": [], "stats": [], "notes": [],
            "outliers": []}
    view = charts.pace_view(run_logs)
    steady, hard, outliers = view["steady"], view["hard"], view["outliers"]
    if not steady and not hard:
        return spec
    low, high = view["low"], view["high"]
    spec["ymin"], spec["ymax"] = low, high

    def run_point(r, average=None):
        lines = [f"{fitness.format_pace(r['pace'])} /mi · "
                 f"{r['miles']:g} mi in {_duration(r['seconds'])}",
                 r["type"].capitalize() + " run"]
        if r["hr"]:
            lines.append(f"Average heart rate {r['hr']}")
        if average:
            lines.append(f"4-run average {fitness.format_pace(average)} /mi")
        return {"x": _day(r["date"]), "y": round(r["pace"], 1),
                "title": _nice_date(r["date"]), "lines": lines}

    averages = charts.rolling_average([r["pace"] for r in steady])
    if steady:
        spec["series"].append({
            "key": "steady", "name": "Easy & long runs", "color": "blue",
            "shape": "circle", "dots": True, "line": False,
            "points": [run_point(r, a) for r, a in zip(steady, averages)]})
    if len(steady) > 1:
        spec["series"].append({
            "key": "avg", "name": "Easy/long, 4-run average", "color": "blue",
            "shape": "circle", "dots": False, "line": True, "hover": False,
            "points": [{"x": _day(r["date"]), "y": round(a, 1),
                        "title": _nice_date(r["date"]), "lines": []}
                       for r, a in zip(steady, averages)]})
    if hard:
        spec["series"].append({
            "key": "hard", "name": "Tempo & races", "color": "orange",
            "shape": "square", "dots": True, "line": False,
            "points": [run_point(r) for r in hard]})

    range_text = (f"{fitness.format_pace(low)}\u2013"
                  f"{fitness.format_pace(high)} /mi")
    spec["notes"].append(f"Zoomed to {range_text}, where most of your runs are.")
    if outliers:
        count = len(outliers)
        spec["notes"][0] += (f" {count} run{'s' if count != 1 else ''} "
                             f"outside it {'are' if count != 1 else 'is'} "
                             "left off (see Outliers).")
    if goal_pace:
        text = fitness.format_pace(goal_pace)
        if low <= goal_pace <= high:
            spec["refs"].append({"y": round(goal_pace, 1), "dash": True,
                                 "label": f"Goal race pace ({text})"})
        else:
            side = "faster" if goal_pace < low else "slower"
            spec["notes"].append(f"Goal race pace is {text} /mi, {side} than "
                                 "this chart goes, so its line is not drawn.")
    spec["outliers"] = [{
        "id": r["id"], "title": _nice_date(r["date"]),
        "pace": fitness.format_pace(r["pace"]) + " /mi",
        "detail": f"{r['miles']:g} mi in {_duration(r['seconds'])} \u00b7 "
                  f"{r['type'].capitalize()} run",
        "why": r["why"]} for r in outliers]

    stats = [["Runs shown", str(len(steady) + len(hard))],
             ["Pace range shown", range_text]]
    if outliers:
        stats.append(["Outliers (not drawn)", str(len(outliers))])
    if steady:
        fastest = min(steady, key=lambda r: r["pace"])
        mean = sum(r["pace"] for r in steady) / len(steady)
        stats += [["Easy/long runs", str(len(steady))],
                  ["Average easy/long pace", fitness.format_pace(mean) + " /mi"],
                  ["Fastest easy/long", f"{fitness.format_pace(fastest['pace'])}"
                   f" /mi ({_nice_date(fastest['date'])})"],
                  ["Latest 4-run average",
                   fitness.format_pace(averages[-1]) + " /mi"]]
        if len(steady) >= 8:
            first = sum(r["pace"] for r in steady[:4]) / 4
            change = first - averages[-1]
            word = "faster" if change > 0 else "slower"
            stats.append(["Since your first 4 runs",
                          f"{abs(round(change))} sec/mi {word}"])
    if hard:
        quick = min(hard, key=lambda r: r["pace"])
        stats.append(["Fastest tempo/race",
                      f"{fitness.format_pace(quick['pace'])} /mi "
                      f"({_nice_date(quick['date'])})"])
    if goal_pace:
        stats.append(["Goal race pace", fitness.format_pace(goal_pace) + " /mi"])
    spec["stats"] = stats
    return spec


# ---------------------------------------------------------------------------
# Predicted race time
# ---------------------------------------------------------------------------
def predicted_spec(history, goal_seconds, race_miles, race_word):
    title = f"Predicted {race_word}"
    spec = {"id": "predicted", "title": title, "kind": "time",
            "ylabel": "Predicted time (faster is higher)", "yfmt": "time",
            "yinvert": True,
            "empty": "No best times yet. Add a race result or personal best "
                     "on the Best Times tab.",
            "series": [], "refs": [], "stats": []}
    if not history:
        return spec
    points = []
    for i, (day, seconds) in enumerate(history):
        lines = [f"{_duration(seconds)} · {fitness.format_pace(seconds / race_miles)} /mi"]
        if i:
            diff = history[i - 1][1] - seconds
            if round(diff):
                lines.append(f"{_duration(abs(diff))} "
                             f"{'faster' if diff > 0 else 'slower'} than before")
        if goal_seconds:
            gap = seconds - goal_seconds
            lines.append("Goal reached" if gap <= 0 else
                         f"{_duration(gap)} to go to your goal")
        points.append({"x": _day(day), "y": round(seconds), "title": _nice_date(day),
                       "lines": lines})
    spec["series"].append({"key": "pred", "name": "Predicted from your best times",
                           "color": "blue", "shape": "circle", "dots": True,
                           "line": True, "points": points})
    if goal_seconds:
        spec["refs"].append({"y": goal_seconds, "dash": True,
                             "label": f"Goal ({_duration(goal_seconds)})"})
    first, latest = history[0][1], history[-1][1]
    stats = [["Latest prediction", _duration(latest)],
             ["Predicted pace", fitness.format_pace(latest / race_miles) + " /mi"],
             ["Best prediction", _duration(min(t for _, t in history))]]
    if len(history) > 1:
        diff = first - latest
        stats.append(["Since first result",
                      f"{_duration(abs(diff))} {'faster' if diff > 0 else 'slower'}"
                      if round(diff) else "no change"])
    if goal_seconds:
        gap = latest - goal_seconds
        stats.append(["Versus goal",
                      "Goal reached" if gap <= 0 else f"{_duration(gap)} to go"])
    spec["stats"] = stats
    return spec


# ---------------------------------------------------------------------------
# Weekly Review charts
# ---------------------------------------------------------------------------
def _bars_spec(chart_id, title, unit, current_label, empty, groups, stats,
               planned=True):
    """A bar chart of miles, a week or a month per group: planned (grey) next
    to run (blue), or run alone when `planned` is False."""
    legend = [{"name": "Run", "color": "blue"}]
    if planned:
        legend.insert(0, {"name": "Planned", "color": "grey"})
    return {"id": chart_id, "title": title, "kind": "bars", "ylabel": "Miles",
            "yfmt": "num", "unit": unit, "currentLabel": current_label,
            "empty": empty, "legend": legend,
            "groups": groups, "stats": stats}


def review_weeks_spec(rows, shown_is_this_week):
    """The last few weeks, planned vs run miles. `rows` are
    charts.weekly_mileage rows whose is_current marks the week being reviewed."""
    groups = []
    for r in rows:
        start = date.fromisoformat(r["start"])
        lines = [f"Planned: {r['planned']:.1f} mi" if r["planned"]
                 else "Nothing planned"]
        share = (f" ({round(100 * r['actual'] / r['planned'])}% of plan)"
                 if r["planned"] else "")
        lines.append(f"Run: {r['actual']:.1f} mi{share}")
        if r["is_current"]:
            lines.append("This week" if shown_is_this_week
                         else "The week shown above")
        groups.append({
            "label": start.strftime("%b %d").replace(" 0", " "),
            "title": "Week of " + planedit.week_range(r["start"]),
            "planned": r["planned"] or None, "actual": r["actual"],
            "current": r["is_current"], "lines": lines})
    stats = []
    if rows:
        planned = sum(r["planned"] for r in rows)
        actual = sum(r["actual"] for r in rows)
        best = max(rows, key=lambda r: r["actual"])
        stats = [["Weeks shown", str(len(rows))],
                 ["Planned", f"{planned:.1f} mi"],
                 ["Run", f"{actual:.1f} mi"],
                 ["Average per week", f"{actual / len(rows):.1f} mi"]]
        if planned:
            stats.append(["Completed", f"{round(100 * actual / planned)}% of plan"])
        stats.append(["Biggest week", f"{best['actual']:.1f} mi "
                      f"({planedit.week_range(best['start'])})"])
    return _bars_spec(
        "review-weeks", "Last 8 weeks", "week",
        "this week" if shown_is_this_week else "shown",
        "No workouts or plan yet. Your weeks will appear here once you have "
        "logged a run.", groups, stats)


def review_months_spec(rows):
    """Running miles per month. `rows` come from
    weekly_review.month_chart_rows."""
    groups = []
    for index, r in enumerate(rows):
        first = r["start"]
        label = first.strftime("%b")
        if index == 0 or first.month == 1:
            label += f" \u2019{first.year % 100:02d}"
        lines = [f"Run: {r['actual']:.1f} mi"]
        if r["runs"]:
            lines.append(f"{r['runs']} run{'' if r['runs'] == 1 else 's'}, "
                         f"longest {_miles(r['longest'])} mi")
        if r["in_progress"]:
            lines.append("Month still in progress")
        groups.append({"label": label, "title": first.strftime("%B %Y"),
                       "planned": None, "actual": r["actual"],
                       "current": r["is_current"], "lines": lines})
    stats = []
    with_runs = [r for r in rows if r["actual"]]
    if with_runs:
        best = max(rows, key=lambda r: r["actual"])
        total = sum(r["actual"] for r in rows)
        stats = [["Months shown", str(len(rows))],
                 ["Run in these months", f"{total:.1f} mi"],
                 ["Average per month", f"{total / len(with_runs):.1f} mi"],
                 ["Biggest month", f"{best['actual']:.1f} mi "
                  f"({best['start'].strftime('%B %Y')})"]]
    in_progress = any(r["in_progress"] and r["is_current"] for r in rows)
    return _bars_spec(
        "review-months", "Monthly miles", "month",
        "this month" if in_progress else "shown",
        "No runs yet. Your monthly miles will appear here.", groups, stats,
        planned=False)


def long_run_spec(done, planned):
    """How the long run has grown. `done` and `planned` come from
    weekly_review.long_run_data."""
    spec = {"id": "review-long", "title": "Long-run progression",
            "kind": "time", "ylabel": "Miles", "yfmt": "num", "ymin": 0,
            "empty": "No long runs yet. Log a long run (or generate a plan) "
                     "and its progression will appear here.",
            "series": [], "refs": [], "stats": []}
    if not done and not planned:
        return spec
    if planned:
        points = []
        for p in planned:
            result = {"done": f"Done: {_miles(p['done_miles'])} mi"
                      if p["done_miles"] else "Done",
                      "missed": "Missed", "today": "Today",
                      "upcoming": "Coming up"}.get(p["status"], "")
            points.append({"x": _day(p["date"]), "y": p["miles"],
                           "title": _nice_date(p["date"]),
                           "lines": [f"Planned: {_miles(p['miles'])} mi",
                                     result]})
        spec["series"].append({
            "key": "planned", "name": "Planned long runs", "color": "grey",
            "shape": "square", "dots": True, "line": True, "dash": True,
            "points": points})
    if done:
        points = []
        for d in done:
            lines = [f"{_miles(d['miles'])} mi in {_duration(d['seconds'])}"]
            if d["pace"]:
                lines[0] += f" \u00b7 {fitness.format_pace(d['pace'])} /mi"
            if d["planned_miles"]:
                lines.append(f"Planned: {_miles(d['planned_miles'])} mi")
            if d["type"] != "long":
                lines.append(f"Logged as a {d['type']} run, counted as the "
                             "planned long run")
            if d["hr"]:
                lines.append(f"Average heart rate {d['hr']}")
            points.append({"x": _day(d["date"]), "y": d["miles"],
                           "title": _nice_date(d["date"]), "lines": lines})
        spec["series"].append({
            "key": "done", "name": "Long runs you did", "color": "blue",
            "shape": "circle", "dots": True, "line": True, "points": points})
    stats = []
    if done:
        longest = max(done, key=lambda d: d["miles"])
        stats += [["Long runs done", str(len(done))],
                  ["Longest long run", f"{_miles(longest['miles'])} mi "
                   f"({_nice_date(longest['date'])})"],
                  ["Latest long run", f"{_miles(done[-1]['miles'])} mi "
                   f"({_nice_date(done[-1]['date'])})"]]
        if len(done) > 1:
            gain = done[-1]["miles"] - done[0]["miles"]
            stats.append(["Since your first long run",
                          "no change" if abs(gain) < 0.05 else
                          f"{'+' if gain > 0 else chr(0x2212)}{abs(gain):.1f} mi"])
    coming = [p for p in planned if p["status"] in ("today", "upcoming")]
    if coming:
        stats.append(["Next planned long run",
                      f"{_miles(coming[0]['miles'])} mi "
                      f"({_nice_date(coming[0]['date'])})"])
    if planned:
        top = max(planned, key=lambda p: p["miles"])
        stats.append(["Longest planned", f"{_miles(top['miles'])} mi "
                      f"({_nice_date(top['date'])})"])
    spec["stats"] = stats
    return spec


# ---------------------------------------------------------------------------
# Fueling
# ---------------------------------------------------------------------------
GI_WORDS = {"none": "Stomach fine", "mild": "Mild trouble",
            "severe": "Severe trouble"}
GI_STYLE = {"none": ("blue", "circle"), "mild": ("orange", "square"),
            "severe": ("red", "diamond")}


def fueling_spec(points, goal=60):
    spec = {"id": "fueling", "title": "Fueling", "kind": "time",
            "ylabel": "Carbs (g per hour)", "yfmt": "num", "ymin": 0,
            "empty": "No fueling logged yet. Save a fueling log after a long "
                     "run and it will appear here.",
            "series": [], "refs": [], "stats": []}
    if not points:
        return spec
    if len(points) > 1:
        spec["series"].append({
            "key": "path", "name": "Trend", "color": "grey", "shape": "circle",
            "dots": False, "line": True, "hover": False, "legend": False,
            "points": [{"x": _day(d), "y": c, "title": "", "lines": []}
                       for d, c, _ in points]})
    for rating, word in GI_WORDS.items():
        chosen = [(d, c) for d, c, g in points if g == rating]
        if not chosen:
            continue
        colour, shape = GI_STYLE[rating]
        spec["series"].append({
            "key": rating, "name": word, "color": colour, "shape": shape,
            "dots": True, "line": False,
            "points": [{"x": _day(d), "y": c, "title": _nice_date(d),
                        "lines": [f"{c:g} g of carbs per hour", word]}
                       for d, c in chosen]})
    spec["refs"].append({"y": goal, "dash": True,
                         "label": f"Fueling goal ({goal:g} g/h)"})
    carbs = [c for _, c, _ in points]
    counts = {g: sum(1 for _, _, x in points if x == g) for g in GI_WORDS}
    spec["ymax"] = max(70, goal + 10, max(carbs) + 10)
    spec["stats"] = [
        ["Fueled runs", str(len(points))],
        ["Average carbs", f"{sum(carbs) / len(carbs):.0f} g/hour"],
        ["Highest carbs", f"{max(carbs):g} g/hour"],
        ["Stomach fine", str(counts["none"])],
        ["Mild trouble", str(counts["mild"])],
        ["Severe trouble", str(counts["severe"])]]
    return spec


def build_all(data, race_word):
    """The four specs, in page order, from charts.load_all() data."""
    goal_pace = (data["goal_seconds"] / data["race_miles"]
                 if data["goal_seconds"] else None)
    return [
        mileage_spec(data["mileage"]),
        pace_spec(data["pace"], data["run_logs"], goal_pace),
        predicted_spec(data["predicted"], data["goal_seconds"],
                       data["race_miles"], race_word),
        fueling_spec(data["fueling"], data.get("fuel_goal", 60)),
    ]
