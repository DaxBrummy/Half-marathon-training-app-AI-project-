"""
webapp/viewmodels.py - Turns the app's data into exactly what a page shows.

A "view model" is a plain dict/list of ready-to-print text. The HTML templates
then only have to place it on the page, with no logic of their own. Keeping
this step in ordinary Python means it can be tested without a browser.

The heavy lifting (which workout is today, what the status is, how the
predicted time compares with the goal) is done by the same modules the
rest of the app uses: dashboard.py, planedit.py, fitness.py and reminders.py.
"""

import dashboard
import pace_progress
import planedit
import reminders


def short_date(day):
    """date(2026, 11, 5) -> 'Thu Nov 5' (no leading zero on the day)."""
    return day.strftime("%a %b %d").replace(" 0", " ")


def long_date(day):
    """date(2026, 11, 18) -> 'Wednesday, Nov 18'."""
    return day.strftime("%A, %b %d").replace(" 0", " ")


def _pace_text(seconds):
    import fitness
    return fitness.format_pace(seconds)


def dashboard_view(data):
    """Everything the Dashboard page shows, from dashboard.build_dashboard()."""
    card = dashboard.today_card(data)
    week = data["week"]

    rows = []
    for day in data["week_days"]:
        workout, status, log = day["workout"], day["status"], day["log"]
        row = {"day": short_date(day["date"]), "wd": day["date"].strftime("%a"),
               "dom": day["date"].day, "iso": day["date"].isoformat(),
               "long_day": long_date(day["date"]),
               "type_key": workout["workout_type"] if workout else "rest",
               "is_today": day["date"] == data["today"],
               "status": status or "rest", "status_text": "",
               "label": "\u2014", "plain_label": "Nothing planned",
               "miles": "", "pace": "", "description": "", "edited": False,
               "actual": "", "run_id": None, "workout_id": None,
               "extras": []}
        if workout is not None:
            label = planedit.PLAN_TYPES.get(workout["workout_type"],
                                            workout["workout_type"])
            row.update(
                label=label + (" *" if workout["is_edited"] else ""),
                plain_label=label,
                edited=bool(workout["is_edited"]),
                workout_id=workout["id"],
                description=workout["description"] or "",
                miles=(f"{workout['distance_miles']:.1f}"
                       if workout["distance_miles"] else ""),
                pace=(_pace_text(workout["target_pace_secs"])
                      if workout["target_pace_secs"] else ""),
                status_text=planedit.STATUS_TEXT[status],
                actual=planedit.describe_actual(log) if log else "",
                run_id=log["id"] if log else None)
        # Other workouts that day (a second run, a walk or yoga from Strava,
        # cross-training...) are shown too, in the day's detail panel.
        row["extras"] = [
            {"text": f"{planedit.PLAN_TYPES.get(l['workout_type'], l['workout_type'])}"
                     f" {planedit.describe_actual(l)}",
             "run_id": l["id"], "type_key": l["workout_type"]}
            for l in day.get("extras", [])]
        rows.append(row)

    week_heading = ""
    if week is not None:
        cutback = ", cutback week" if week["is_cutback"] else ""
        week_heading = (f"{planedit.week_range(week['start'].isoformat())}"
                        f" · {planedit.phase_name(week['phase'])}{cutback}")

    outlook = [{"label": label, "value": value,
                "strong": label.startswith("Predicted") or label == "Gap"}
               for label, value in dashboard.outlook_lines(data)]

    # Big-number tiles across the top of the dashboard.
    tiles = []
    stats = data["week_stats"]
    if stats is not None:
        planned = stats["planned_miles"]
        tiles.append({
            "label": "This week", "value": f"{stats['actual_miles']:.1f} mi",
            "sub": f"of {planned:.1f} mi planned",
            "pct": (min(100, round(100 * stats["actual_miles"] / planned))
                    if planned else 0)})
    values = {row["label"]: row["value"] for row in outlook if row["label"]}
    for label in [k for k in values if k.startswith("Predicted")] + ["Goal"]:
        if label in values:
            big, _, rest = values[label].partition("  (")
            tiles.append({"label": label, "value": big,
                          "sub": rest.rstrip(")") if rest else "",
                          "pct": None})
    if "Gap" in values:
        gap = values["Gap"]
        if gap.startswith("Ahead of goal by "):
            tile = (gap[len("Ahead of goal by "):], "ahead of goal")
        elif gap.endswith(" to find"):
            tile = (gap[:-len(" to find")], "to find to reach goal")
        else:
            tile = (gap, "")
        tiles.append({"label": "Gap to goal", "value": tile[0],
                      "sub": tile[1], "pct": None})
    scores = data.get("scores")
    if scores is not None:
        tiles.extend(scores["tiles"])
    if "Fitness score" in values:
        tiles.append({"label": "Fitness score",
                      "value": values["Fitness score"].split(" ")[0],
                      "sub": "VDOT", "pct": None, "help": True})

    return {
        "date_text": data["today"].strftime("%A, %B %d").replace(" 0", " "),
        "card": card,
        "quick": _quick_log(data),
        "tiles": tiles,
        "outlook": outlook,
        "week_heading": week_heading or "No plan yet",
        "week_setup": week["setup_text"] if week else "",
        "week_rows": rows,
        # The day whose details open first: today, else the first day.
        "week_selected": next((r["iso"] for r in rows if r["is_today"]),
                              rows[0]["iso"] if rows else ""),
        "week_totals": dashboard.week_totals_text(data),
        "changes_text": dashboard.changes_text(data),
        "score_note": scores["note"] if scores is not None else "",
        "last_run": dashboard.last_run_text(data),
        "reminder": (reminders.headline(data["today"], data["race"]["date"])
                     if data["race"]["date"] else ""),
        "target": data["target"],
    }


# ---------------------------------------------------------------------------
# Plan page
# ---------------------------------------------------------------------------
def _quick_log(data):
    """What the dashboard's quick-log form starts with, or None when today
    already has a logged run."""
    import runlog
    items = data["today_items"]
    extra_run = any(l["workout_type"] in runlog.RUN_TYPES
                    for l in data["extra_logs_today"])
    if extra_run or (items and items[0]["status"] == "done"):
        return None
    kind, miles = "easy", ""
    if items:
        workout = items[0]["workout"]
        if workout["workout_type"] in runlog.WORKOUT_TYPES:
            kind = workout["workout_type"]
            if workout["distance_miles"]:
                miles = f"{workout['distance_miles']:g}"
    return {"type": kind, "miles": miles,
            "types": list(runlog.WORKOUT_TYPES.items())}


def plan_week_view(db_path, week_number, today):
    """
    The data for one week of the Plan page, or None when there is no plan.
    `week_number` picks the week; None (or a number that doesn't exist) shows
    the week containing today.
    """
    import db
    import fitness
    import fueling
    import plan_store
    import runlog
    import score_data
    from datetime import date, timedelta

    plan_store.link_logs_to_workouts(db_path)
    scores = score_data.Scores(db_path, today)
    plan_weeks = db.get_plan_weeks(db_path)
    all_logs = db.get_run_logs(db_path=db_path)
    if not plan_weeks and not all_logs:
        return None

    def monday(day):
        return day - timedelta(days=day.weekday())

    # --- every week we can show: earlier history, then the plan ----------
    entries = []                                   # oldest first
    first_plan = (date.fromisoformat(plan_weeks[0]["start_date"])
                  if plan_weeks else monday(today) + timedelta(days=7))
    dates = [l["date"] for l in all_logs]
    dates += [w["date"] for w in db.get_workouts(db_path=db_path)]
    if dates:
        week = max(monday(date.fromisoformat(min(dates))),
                   first_plan - timedelta(days=7 * MAX_HISTORY_WEEKS))
        while week < first_plan:
            label = planedit.week_range(week.isoformat())
            if week.year != today.year:
                label += f", {week.year}"
            entries.append({"value": week.isoformat(), "start": week,
                            "plan": None, "label": label + " \u00b7 history",
                            "group": "Earlier weeks"})
            week += timedelta(days=7)
    for w in plan_weeks:
        entries.append({"value": w["week_number"],
                        "start": date.fromisoformat(w["start_date"]),
                        "plan": w, "label": planedit.week_label(w),
                        "group": "Plan"})

    # --- which one to show ------------------------------------------------
    def containing(day):
        for index, entry in enumerate(entries):
            if entry["start"] <= day < entry["start"] + timedelta(days=7):
                return index
        return None

    index = None
    if isinstance(week_number, str) and week_number:
        index = next((i for i, e in enumerate(entries)
                      if str(e["value"]) == week_number), None)
    elif week_number is not None:
        index = next((i for i, e in enumerate(entries)
                      if e["plan"] and e["value"] == week_number), None)
    if plan_weeks:
        current_index = len(entries) - len(plan_weeks) + \
            planedit.week_index_for_today(plan_weeks, today)
    else:
        current_index = containing(today)
        if current_index is None:
            current_index = len(entries) - 1
    if index is None:
        index = current_index
    entry = entries[index]
    plan_week = entry["plan"]

    start = entry["start"]
    end = start + timedelta(days=6)
    workouts = db.get_workouts(start.isoformat(), end.isoformat(),
                               db_path=db_path)
    logs = db.get_run_logs(start.isoformat(), end.isoformat(),
                           db_path=db_path)
    by_date = {w["date"]: w for w in workouts}
    log_for = {l["workout_id"]: l for l in logs if l["workout_id"] is not None}
    completed = set(log_for)
    loose = {}                                  # runs not tied to a workout
    for log in logs:
        if log["workout_id"] is None or log["workout_id"] not in {
                w["id"] for w in workouts}:
            loose.setdefault(log["date"], []).append(log)

    def type_name(key):
        return runlog.WORKOUT_TYPES.get(key, key)

    rows = []
    for offset in range(7):
        day = start + timedelta(days=offset)
        workout = by_date.get(day.isoformat())
        extras = loose.get(day.isoformat(), [])
        row = {"workout_id": None, "log_id": None, "run_id": None,
               "extras": [], "type_key": "rest",
               "day": day.strftime("%a"),
               "date": day.strftime("%b %d"), "is_today": day == today,
               "label": "\u2014", "miles": "", "pace": "", "status": "rest",
               "status_text": "", "actual": "", "description": "",
               "edited": False, "fuel": "", "extra": "", "score": None}
        if workout is not None:
            status = planedit.workout_status(workout, completed, today)
            log = log_for.get(workout["id"])
            row.update(
                type_key=workout["workout_type"],
                workout_id=workout["id"] if plan_week else None,
                label=planedit.PLAN_TYPES.get(workout["workout_type"],
                                              workout["workout_type"]),
                miles=(f"{workout['distance_miles']:.1f}"
                       if workout["distance_miles"] else ""),
                pace=(fitness.format_pace(workout["target_pace_secs"])
                      if workout["target_pace_secs"] else ""),
                status=status, status_text=planedit.STATUS_TEXT[status],
                actual=planedit.describe_actual(log) if log else "",
                run_id=log["id"] if log else None,
                score=scores.run(log["id"]) if log else None,
                description=workout["description"] or "",
                edited=bool(workout["is_edited"]),
                fuel=(fueling.plan_line(workout, today, db_path)
                      if plan_week else ""))
            if plan_week is None and status == "missed":
                row.update(status="rest", status_text="")
        extras = sorted(extras, key=lambda l: -(l["distance_miles"] or 0))
        if workout is not None and extras and not row["actual"]:
            # A planned day with no matching run (rest, cross-training...):
            # still show the run that was done in "What you did".
            first = extras.pop(0)
            row.update(actual=planedit.describe_actual(first),
                       log_id=first["id"], run_id=first["id"])
        elif workout is None and extras:
            first = extras.pop(0)
            row.update(type_key=first["workout_type"],
                       label=type_name(first["workout_type"]),
                       miles=(f"{first['distance_miles']:.1f}"
                              if first["distance_miles"] else ""),
                       status="done", status_text="Logged",
                       actual=planedit.describe_actual(first),
                       log_id=first["id"], run_id=first["id"],
                       description=first["notes"] or "")
        if extras:
            row["extras"] = [
                {"text": f"{type_name(l['workout_type'])} "
                         f"{planedit.describe_actual(l)}", "run_id": l["id"]}
                for l in extras]
            row["extra"] = "Also: " + "; ".join(
                e["text"] for e in row["extras"])
        rows.append(row)

    stats = planedit.week_summary(workouts, logs, today)
    run_count = sum(1 for l in logs if l["distance_miles"])
    if plan_week is not None or stats["planned_miles"]:
        summary = (f"Planned {stats['planned_miles']:.1f} mi \u00b7 "
                   f"Logged {stats['actual_miles']:.1f} mi \u00b7 "
                   f"Done {stats['workouts_done']} of "
                   f"{stats['workouts_total']}")
    elif logs:
        summary = (f"Logged {stats['actual_miles']:.1f} mi \u00b7 "
                   f"{run_count} run{'s' if run_count != 1 else ''}")
    else:
        summary = "No runs logged this week"
    return {
        "week_number": plan_week["week_number"] if plan_week else None,
        "is_history": plan_week is None,
        "weeks": [{"number": e["value"], "label": e["label"],
                   "group": e["group"], "selected": i == index}
                  for i, e in enumerate(entries)],
        "prev": entries[index - 1]["value"] if index > 0 else None,
        "next": (entries[index + 1]["value"]
                 if index < len(entries) - 1 else None),
        "current": entries[current_index]["value"],
        "is_current": current_index == index,
        "summary": summary,
        "week_score": scores.week(start.isoformat()),
        "setup_text": (planedit.week_setup_text(plan_week)
                       if plan_week else ""),
        "phase": plan_week["phase"] if plan_week else "history",
        "pace_note": _pace_note(plan_week),
        "rows": rows,
    }


def _pace_note(plan_week):
    """One line saying how much faster this week's targets are than the
    paces your fitness gives today ('' for history or a flat plan)."""
    if plan_week is None:
        return ""
    effect = pace_progress.effect_text(plan_week.get("pace_gain"))
    if not effect:
        return ""
    return (f"This week's target paces are {effect}: the plan steps toward "
            "your goal a little each week (never more than "
            f"{pace_progress.MAX_WEEKLY_GAIN * 100:.1f}% a week), and real "
            "results always reset it.")


MAX_HISTORY_WEEKS = 104


# ---------------------------------------------------------------------------
# Race Day page
# ---------------------------------------------------------------------------
def race_day_view(db_path, start_text, temp_text, today):
    """
    Everything the Race Day page shows. Bad start-time or temperature text
    falls back to the defaults and is reported in "error".
    """
    from datetime import date

    import db
    import raceday

    error = ""
    start, temp = raceday.DEFAULT_START, float(raceday.DEFAULT_TEMP_F)
    if start_text:
        try:
            start = raceday.parse_start_time(start_text)
        except ValueError as problem:
            error = str(problem)
    if temp_text:
        try:
            temp = raceday.parse_temperature(temp_text)
        except ValueError as problem:
            error = error or str(problem)

    import fitness
    import goals
    import results as results_module

    target = goals.view_target(db_path, today)
    if target["kind"] != "race":
        return {"none": True, "message":
                "Race Day plans appear when you have a race goal. Add one "
                "on the Goals page."}
    seconds, goal_label = target["goal_seconds"], "goal"
    if not seconds:
        summary = fitness.fitness_summary(results_module.fitness_results(db_path, today), None,
                                          target["miles"])
        if not summary["has_data"]:
            return {"none": True, "message":
                    "Add a goal time on the Goals page, or a race result on "
                    "the Best Times page, and your race-day plan will "
                    "appear here."}
        seconds, goal_label = summary["predicted_seconds"], "predicted"
    import fueling
    fuel_goal, fuel_mode = fueling.current_settings(db_path)
    race_date = target["race_date"]
    plan = raceday.race_day_plan(
        seconds, db.get_fueling_logs(db_path), start, temp, target["name"],
        target["miles"], fuel_goal, fuel_mode,
        db.get_fuel_overrides(db_path).get(str(race_date)[:10]))
    return {
        "none": False, "goal_label": goal_label,
        "error": error,
        "start_input": start_text or raceday.clock_text(start, 0),
        "temp_input": temp_text or f"{temp:g}",
        "reminder": reminders.headline(today, race_date),
        "plan": plan,
        "gel_carbs": plan["rec"]["gel_carbs"],
        "drink_per_hour": round(plan["rec"]["drink_carbs_per_hour"]),
        "carbs_per_hour": round(plan["rec"]["achieved_carbs_per_hour"]),
        "goal_time": raceday.fitness.format_time(plan["goal_seconds"]),
        "goal_pace": raceday.fitness.format_pace(plan["goal_pace"]),
        "start_clock": raceday.clock_text(start, 0),
        "checklist": reminders.checklist(),
    }


# ---------------------------------------------------------------------------
# Training Log page
# ---------------------------------------------------------------------------
def _weather_line(log):
    """'88 F: counted as 9:41 /mi for fitness (about 8% slower than ideal
    conditions)' for a run with a temperature; '' when none was given."""
    import fitness
    import weather_adjust

    temp_f = log.get("temp_f")
    if temp_f is None:
        return ""
    text = weather_adjust.temp_text(temp_f)
    if log.get("temp_source") == "weather":
        text += " (from weather data)"
    if weather_adjust.is_adjusted(temp_f) and log["distance_miles"]:
        pace = weather_adjust.adjust_pace(
            log["duration_seconds"] / log["distance_miles"], temp_f)
        text += (f": counts as {fitness.format_pace(pace)} /mi for fitness "
                 f"({weather_adjust.effect_text(temp_f).split(' at ')[0]})")
    return text


def _tile_text(totals):
    """'24.3 mi · 4 runs' for one of the headline totals."""
    runs = totals["runs"]
    return f"{totals['miles']:.1f} mi", f"{runs} run{'s' if runs != 1 else ''}"


def log_day_text(iso, today):
    """'Wed Dec 16' for a run this year, 'Wed Dec 16, 2025' for any other."""
    from datetime import date
    day = date.fromisoformat(iso)
    text = day.strftime("%a %b %d").replace(" 0", " ")
    return text if day.year == today.year else f"{text}, {day.year}"


def log_history_view(db_path, today, filters=None, page=1, focus=None):
    """
    Everything the Training Log page shows about past runs: headline totals,
    the filtered and sorted list (one page of it), and the paging links.
    `focus` is the id of a run to jump to: filters are cleared and the page
    that holds it is shown, with that run highlighted.
    """
    from datetime import date

    import db
    import fitness
    import planedit
    import run_browser
    import runlog
    import score_data

    filters = dict(filters or run_browser.DEFAULTS)
    logs = db.get_run_logs(db_path=db_path)
    found_focus = focus is not None and any(l["id"] == focus for l in logs)
    if found_focus:
        filters = dict(run_browser.DEFAULTS)
        page = run_browser.page_of(
            run_browser.sort_logs(logs, filters["sort"]), focus) or 1
    shown = run_browser.sort_logs(
        run_browser.filter_logs(logs, filters, today), filters["sort"])
    on_page, page = run_browser.page_slice(shown, page)

    workouts = {w["id"]: w for w in db.get_workouts(db_path=db_path)}
    scores = score_data.Scores(db_path, today)
    fueled = {f["run_log_id"] for f in db.get_fueling_logs(db_path)}
    by_date = filters["sort"] in ("newest", "oldest")
    rows, last_month = [], None
    for log in on_page:
        miles = log["distance_miles"]
        planned = workouts.get(log["workout_id"])
        month = run_browser.month_label(log["date"]) if by_date else ""
        rows.append({
            "id": log["id"], "date": log["date"],
            "day": date.fromisoformat(log["date"]).strftime("%a %b %d").replace(" 0", " "),
            # "Wed Dec 16"; the year is added only for another year's runs
            "when": log_day_text(log["date"], today),
            "type_key": log["workout_type"],
            "type": runlog.WORKOUT_TYPES.get(log["workout_type"],
                                             log["workout_type"]),
            "miles": f"{miles:.2f}" if miles else "—",
            "time": fitness.format_time(log["duration_seconds"]),
            "pace": runlog.pace_text(miles, log["duration_seconds"]),
            "hr": log["avg_hr"] if log["avg_hr"] is not None else "—",
            "notes": log["notes"] or "",
            "weather": _weather_line(log),
            "score": scores.run(log["id"]),
            "focus": found_focus and log["id"] == focus,
            "month": month if month != last_month else "",
            "planned": (f"Counted for the planned "
                        f"{planedit.PLAN_TYPES.get(planned['workout_type'], planned['workout_type']).lower()}"
                        + (f" ({planned['distance_miles']:.1f} mi)"
                           if planned["distance_miles"] else "")
                        if planned else ""),
            "strava_url": (f"https://www.strava.com/activities/{log['strava_id']}"
                           if log.get("strava_id") else ""),
            "has_fueling": log["id"] in fueled,
            # Ask for a temperature only when the weather lookup was possible
            # but didn't work. (Not yet looked at counts too: an older import.)
            # A treadmill run (no GPS) and a temperature you cleared are not asked.
            "add_temp": (bool(log.get("strava_id"))
                         and log.get("temp_f") is None
                         and log.get("weather_status") in (None, "failed")),
        })
        last_month = month
    result = run_browser.totals(shown)
    summary = (f"{len(shown)} workout{'s' if len(shown) != 1 else ''}"
               + (f" · {result['miles']:.1f} running miles"
                  if result["runs"] else "")
               + (f" · average pace {fitness.format_pace(result['pace'])} /mi"
                  if result["pace"] else ""))
    args = {key: value for key, value in filters.items()
            if value != run_browser.DEFAULTS[key]}
    pages = run_browser.page_count(len(shown))
    return {
        "rows": rows, "has_any": bool(logs), "count": len(shown),
        "summary": summary, "filters": filters,
        "filtered": not run_browser.is_default(filters),
        "args": args,
        "page": page, "pages": pages,
        "prev": page - 1 if page > 1 else None,
        "next": page + 1 if page < pages else None,
        "tiles": [{"label": label, "miles": _tile_text(t)[0],
                   "runs": _tile_text(t)[1],
                   "pace": (fitness.format_pace(t["pace"]) + " /mi"
                            if t["pace"] else "")}
                  for label, t in run_browser.period_tiles(logs, today)],
        "periods": run_browser.PERIODS, "sorts": run_browser.SORTS,
        "kinds": run_browser.KINDS, "focus_missing": (
            focus is not None and not found_focus),
    }


# ---------------------------------------------------------------------------
# Best Times page
# ---------------------------------------------------------------------------
def best_times_view(db_path, today=None):
    """Results table, fitness summary and training paces."""
    import db
    import fitness
    import goals
    import results as results_module
    import weather_adjust

    results = db.get_best_times(db_path)
    target = goals.view_target(db_path, today)
    s = fitness.fitness_summary(results_module.fitness_results(db_path, today),
                                target["goal_seconds"], target["miles"])
    label = target["label"]
    name = "half" if label == "Half Marathon" else label.lower()

    rows = []
    for r in results:
        miles = r["distance_miles"]
        temp_f = r.get("temp_f")
        adjusted_seconds = (
            round(weather_adjust.adjust_seconds(r["time_seconds"], temp_f))
            if weather_adjust.is_adjusted(temp_f) else r["time_seconds"])
        weather = ""
        if temp_f is not None:
            weather = weather_adjust.temp_text(temp_f)
            if adjusted_seconds != r["time_seconds"]:
                weather += (f": counts as {fitness.format_time(adjusted_seconds)}"
                            " in ideal weather")
        rows.append({
            "id": r["id"], "date": r["date"], "distance": r["distance_label"],
            "time": fitness.format_time(r["time_seconds"]),
            "pace": fitness.format_pace(
                fitness.pace_from_result(r["time_seconds"], miles)),
            "half": fitness.format_time(fitness.riegel_predict(
                adjusted_seconds, miles, fitness.HALF_MARATHON_MILES)),
            "notes": r["notes"] or "",
            "weather": weather,
        })

    summary = {"has_data": s["has_data"], "predicted_label": name,
               "race_label": label,
               "goal": (f"{fitness.format_time(s['goal_seconds'])} "
                        f"({fitness.format_pace(s['goal_pace'])}/mi)"
                        if s["goal_seconds"] else "none set")}
    paces = []
    if s["has_data"]:
        source, gap, p = s["source"], s["gap_seconds"], s["paces"]
        summary.update(
            vdot=f"{s['vdot']:.1f}",
            based_on=(f"Recent tempo runs ({source['runs']} counted, latest "
                      f"{source['date']}), blended with your best result"
                      if source.get("adjusted") and source.get("base_vdot")
                      else f"Recent tempo runs ({source['runs']} counted, "
                           f"latest {source['date']})"
                      if source.get("adjusted") else
                      f"{source['distance_label']} "
                      f"{results_module.time_phrase(source)} "
                      f"({source['date']})"),
            predicted=f"{fitness.format_time(s['predicted_seconds'])} "
                      f"({fitness.format_pace(s['predicted_pace'])}/mi)",
            gap=("no goal time set" if gap is None else
                 f"{fitness.format_time(gap)} to find" if gap > 0 else
                 f"Ahead of goal by {fitness.format_time(-gap)}"))
        paces = [
            ("Easy / long run",
             f"{fitness.format_pace(p['easy'])} "
             f"({fitness.format_pace(p['easy_fast'])}–"
             f"{fitness.format_pace(p['easy_slow'])})"),
            ("Marathon pace", fitness.format_pace(p["marathon"])),
            ("Half marathon pace", fitness.format_pace(p["half_marathon"])),
            ("Tempo", fitness.format_pace(p["tempo"])),
            ("Intervals", fitness.format_pace(p["interval"])),
        ]
    return {"rows": rows, "summary": summary, "paces": paces,
            "distances": list(fitness.DISTANCES),
            "estimate": _run_estimate_view(db_path, today, s, name, target)}


def _run_estimate_view(db_path, today, s, race_name, target):
    """The 'tempo runs and your fitness' card (see run_estimate.py)."""
    from datetime import date
    import db
    import fitness
    import results as results_module
    import run_estimate
    import weather_adjust

    est = run_estimate.estimate(db.get_run_logs(db_path=db_path),
                                today or date.today(),
                                results_module.real_results(db_path),
                                target["miles"])
    view = {"has_estimate": est["has_estimate"], "race_name": race_name,
            "window_weeks": run_estimate.WINDOW_DAYS // 7,
            "easy_text": None, "notes": []}
    easy = est["easy"]
    if easy:
        rng = (f"{fitness.format_pace(easy['low'])}\u2013"
               f"{fitness.format_pace(easy['high'])}")
        view["easy_text"] = {
            "in_range": f"Your easy and long runs average "
                        f"{fitness.format_pace(easy['pace'])} /mi, right in "
                        f"the easy range for your fitness ({rng}).",
            "fast": f"Your easy and long runs average "
                    f"{fitness.format_pace(easy['pace'])} /mi, faster than "
                    f"the easy range for your fitness ({rng}). Easy days "
                    "may be a bit too hard.",
            "slow": f"Your easy and long runs average "
                    f"{fitness.format_pace(easy['pace'])} /mi, slower than "
                    f"the usual easy range ({rng}). That is fine; easy days "
                    "are meant to be relaxed.",
        }[easy["verdict"]]
    if not est["has_estimate"]:
        return view
    weight = round(est["weight"] * 100)
    view.update(
        vdot=f"{est['vdot']:.1f}", estimate=f"{est['estimate']:.1f}",
        confidence=est["confidence"], weight=weight,
        predicted=(fitness.format_time(est["predicted_seconds"])
                   if est.get("predicted_seconds") else None),
        race_vdot=(f"{est['race_vdot']:.1f}"
                   if est["race_vdot"] is not None else None),
        runs=[{"date": r["date"], "miles": f"{r['miles']:g}",
               "time": fitness.format_time(r["seconds"]),
               "pace": fitness.format_pace(r["pace"]),
               "weather": (
                   f"{weather_adjust.temp_text(r['temp_f'])}: counts as "
                   f"{fitness.format_pace(r['adj_pace'])}"
                   if weather_adjust.is_adjusted(r["temp_f"]) else
                   weather_adjust.temp_text(r["temp_f"])),
               "vdot": f"{r['vdot']:.1f}"} for r in est["runs"]])
    if est["race_vdot"] is None:
        view["notes"].append(
            "You have no race result yet, so your fitness comes entirely "
            "from these tempo runs. Add a race or time trial above to "
            "firm it up.")
    else:
        view["notes"].append(
            f"Your fitness score blends your best race result ({view['race_vdot']}) "
            f"with these runs ({view['estimate']}), moving about {weight}% of "
            "the way toward the runs.")
        if est["capped"]:
            view["notes"].append(
                "The change is held to 3 points from your race fitness until "
                "that result is about 6 months old.")
        if est["comment"] == "higher":
            view["notes"].append(
                "Your tempo runs point to better fitness than your best race "
                "result. A race or hard time trial would confirm it.")
        elif est["comment"] == "lower":
            view["notes"].append(
                "Your tempo runs point to lower fitness than your best race "
                "result. That can mean tiredness, heat, hills, or a warm-up "
                "included in the logged distance.")
    if est["confidence"] == "low":
        view["notes"].append(
            f"Only {len(est['runs'])} tempo run"
            f"{'s' if len(est['runs']) != 1 else ''} counted, so it moves "
            "your fitness less. Three or more count for more.")
    return view


# ---------------------------------------------------------------------------
# Fueling page
# ---------------------------------------------------------------------------
GI_WORDS = {"none": "Fine", "mild": "Mild", "severe": "Severe"}


def fueling_view(db_path, today, editing_log_id=None):
    """
    Everything the Fueling page shows: the one-line summary, recommended plans
    for upcoming long runs, the runs that can be given a fueling log, and the
    history table.
    """
    import db
    import fitness
    import fuellog
    import fueling
    import runlog

    runs = db.get_run_logs(db_path=db_path)
    fuel_logs = db.get_fueling_logs(db_path)

    plans = []
    for item in fueling.upcoming_recommendations(today, db_path):
        workout, rec = item["workout"], item["rec"]
        plans.append({
            "date": workout["date"],
            "run": f"{workout['distance_miles']:.1f} mi, about "
                   f"{fitness.format_time(item['minutes'] * 60)}",
            "headline": fueling.summary_line(rec),
            "reason": rec["reason"],
            "water_only": rec["water_only"],
            "target": f"{rec['target_carbs_per_hour']:.0f} g carbs/hour",
            "gels": ("" if not rec["gels"] else
                     f"{rec['gels']} gel{'s' if rec['gels'] != 1 else ''} of "
                     f"{rec['gel_carbs']:g} g at minute "
                     + ", ".join(str(m) for m in rec["gel_minutes"])),
            "drink": ("" if not rec["drink_carbs_per_hour"] else
                      f"about {rec['drink_carbs_per_hour']:.0f} g carbs/hour "
                      "from sports drink (counted toward the target)"),
            "fluids": f"about {rec['fluids_oz_per_hour']:g} oz per hour "
                      f"({rec['fluids_total_oz']:g} oz total), with "
                      "electrolytes",
            "achieved": f"about {rec['achieved_carbs_per_hour']:.0f} g "
                        "carbs/hour",
            "last_note": rec["last_note"],
            "tips": rec["tips"],
            "iso": workout["date"],
            "override": rec["override"],
            "plan_amount": rec["natural_carbs_per_hour"],
            "override_min": fueling.OVERRIDE_MIN,
            "override_max": fueling.OVERRIDE_MAX,
        })

    editing_run = None
    if editing_log_id is not None:
        editing_run = next((f["run_log_id"] for f in fuel_logs
                            if f["id"] == editing_log_id), None)
    choices = fuellog.runs_needing_fuel_log(runs, fuel_logs, editing_run)
    run_choices = [{"id": r["id"], "label": fuellog.run_label(r),
                    "seconds": r["duration_seconds"]} for r in choices]

    rows = []
    for log in fuel_logs:
        kind = runlog.WORKOUT_TYPES.get(log["run_type"], log["run_type"])
        rows.append({
            "id": log["id"], "date": log["run_date"],
            "run": f"{kind}, {log['run_distance_miles']:.1f} mi",
            "fuel": fuellog.fuel_description(log),
            "carbs": "—" if log["carbs_per_hour_g"] is None
            else f"{log['carbs_per_hour_g']:.0f} g",
            "fluids": "—" if log["fluids_oz"] is None
            else f"{log['fluids_oz']:g} oz",
            "stomach": GI_WORDS[log["gi_rating"]], "gi": log["gi_rating"],
            "product": log["product"] or "", "notes": log["notes"] or "",
            "change": log["change_note"] or "",
        })
    return {"summary": fuellog.summary_text(fuel_logs), "plans": plans,
            "run_choices": run_choices, "rows": rows,
            "goal": fuel_goal_view(db_path, fuel_logs),
            "stale_overrides": [
                {"date": run_date, "amount": amount}
                for run_date, amount in fueling.stale_overrides(today,
                                                                db_path)]}


def fuel_goal_view(db_path, fuel_logs=None):
    """
    The 'Your fueling goal' card: the saved goal and mode, what it means in
    grams for a typical run, and where the plans are right now relative to it.
    """
    import db
    import fueling
    import fuellog

    saved = db.get_fuel_goal(db_path)
    goal, mode = fueling.resolve_settings(saved)
    if fuel_logs is None:
        fuel_logs = db.get_fueling_logs(db_path)

    informative = fueling.informative_logs(fuel_logs)
    gel = fuellog.DEFAULT_GEL_CARBS
    if informative and informative[0]["carbs_per_gel_g"]:
        gel = informative[0]["carbs_per_gel_g"]
    example = fueling.goal_example(goal, gel)

    if mode == "exact":
        status = (f"Every run of 75 minutes or more is planned at {goal} "
                  "g/h.")
    else:
        rate, _basis, _why = fueling.adapt(fuel_logs, goal)
        if rate is None:
            status = (f"With no fueling logs yet, plans start at "
                      f"{fueling.start_rate(120, goal)} g/h and build toward "
                      f"{goal} g/h as you log runs that felt fine.")
        elif rate >= goal:
            status = f"Your plans are at your goal of {goal} g/h."
        else:
            status = (f"Your plans are at {rate:.0f} g/h now, "
                      f"{goal - rate:.0f} g/h below your goal. They step up "
                      "after two runs in a row that felt fine.")
    return {"value": goal, "mode": mode, "modes": list(fueling.MODES.items()),
            "is_default": saved["goal"] is None, "example": example,
            "gel": f"{gel:g}",
            "status": status, "min": fueling.GOAL_MIN, "max": fueling.GOAL_MAX,
            "high": goal > fueling.DEFAULT_GOAL}


# ---------------------------------------------------------------------------
# Plan Changes page
# ---------------------------------------------------------------------------
def plan_changes_view(db_path):
    """The log of automatic plan changes (newest first) and, below it, the
    suggestions answered under the old approve/reject system."""
    import db
    import plan_changes
    import json

    rows = [plan_changes.parse(r) for r in db.get_plan_changes(db_path)]
    old = []
    for row in db.get_proposals(db_path=db_path):
        if row["status"] == "pending":
            continue
        before = json.loads(row["before_json"] or "{}")
        old.append({"answered": (row["resolved_at"] or "")[:10],
                    "answer": ("Approved" if row["status"] == "approved"
                               else "Rejected"),
                    "status": row["status"],
                    "title": before.get("title", row["reason"][:60])})
    return {"changes": rows, "new_count": sum(1 for r in rows
                                              if not r["seen"]
                                              and r["status"] == "applied"),
            "old": old}


def new_changes(db_path):
    """Changes you have not looked at yet, for the dashboard notice."""
    import plan_changes
    return [plan_changes.parse(r) for r in
            plan_changes.unseen_changes(db_path)]


# ---------------------------------------------------------------------------
# Backup page
# ---------------------------------------------------------------------------
def _backup_when(path):
    """'half_marathon_backup_20261114_085500.db' -> 'Sat Nov 14, 2026 · 8:55 AM'."""
    from datetime import datetime
    text = path.name[len("half_marathon_backup_"):-len(".db")]
    try:
        when = datetime.strptime(text, "%Y%m%d_%H%M%S")
    except ValueError:
        return text
    return when.strftime("%a %b %d, %Y · %I:%M %p").replace(" 0", " ")


def backup_view(db_path, folder):
    import backup

    healthy, message = backup.check_database(db_path)
    rows = []
    for path in backup.list_backups(folder):
        rows.append({"name": path.name, "when": _backup_when(path),
                     "size": f"{max(1, round(path.stat().st_size / 1024))} KB"})
    due = backup.next_backup_due(folder)
    if due is None:
        next_text = "due the next time you open the app"
    else:
        next_text = "due " + due.strftime("%a %b %d").replace(" 0", " ")
    return {"healthy": healthy, "health_message": message,
            "db_path": str(db_path), "folder": str(folder),
            "keep": backup.DEFAULT_KEEP, "rows": rows,
            "next_text": next_text}


# ---------------------------------------------------------------------------
# Strava page
# ---------------------------------------------------------------------------
def strava_view(db_path, now=None):
    """What the Strava page and the Log page's Strava card need.
    state: 'setup' (no keys yet), 'ready' (keys saved, not connected),
    'connected', or 'reconnect' (was connected, Strava stopped accepting it).
    The secret is never sent to a page."""
    import time
    from datetime import datetime

    import db
    import strava_sync

    link = db.get_strava(db_path)
    now = int(now if now is not None else time.time())
    has_keys = bool(link["client_id"] and link["client_secret"])
    if not has_keys:
        state = "setup"
    elif link["needs_reconnect"]:
        state = "reconnect"
    elif link["refresh_token"]:
        state = "connected"
    else:
        state = "ready"
    last = link["last_sync_epoch"]
    if last:
        stamp = datetime.fromtimestamp(last)
        last_text = f"{stamp.strftime('%b')} {stamp.day}, " \
                    f"{stamp.strftime('%I:%M %p').lstrip('0')}"
    else:
        last_text = "not yet"
    return {"state": state, "has_keys": has_keys,
            "client_id": link["client_id"] or "",
            "athlete": link["athlete_name"] or "",
            "last_text": last_text, "message": link["last_message"] or "",
            "auto": bool(link["auto_sync"]),
            "start_days": link["start_days"],
            "day_choices": strava_sync.START_DAY_CHOICES,
            "first_sync": not last}
