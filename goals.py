"""
goals.py - Your training goals and which one drives the plan (no GUI code).

A GOAL is either
  * a race: a distance, a date and (optionally) a goal time, or
  * "maintain my fitness": no date, just a steady weekly mileage.

You can have several goals at once. The plan follows ONE of them, chosen by
these rules (the "priority" goal):

  1. The soonest upcoming race that is a half marathon or longer.
  2. If there is no such race, the soonest upcoming race of any distance.
  3. If there are no upcoming races, your maintenance goal.

SHORTER RACES before a long one ("tune-ups") are handled like this:
  * if the long race is within TUNE_UP_WINDOW_DAYS (about two months) after
    the short race, the short race does NOT change your plan at all;
  * if the long race is further away than that, the plan gets a small
    taper around the short race (easier days before and after), because
    there is plenty of time to build again afterwards.

Dates are ISO text ("2027-04-24"); distances are miles; times are seconds.
"""

from datetime import date, timedelta

import db
import fitness
import plan_generator

PRIORITY_MIN_MILES = 13.0          # "half marathon or longer"
TUNE_UP_WINDOW_DAYS = 60           # "within say 2 months"

# What the Goals form offers. Miles are exact race distances.
GOAL_DISTANCES = {
    "5K": fitness.DISTANCES["5K"],
    "10K": fitness.DISTANCES["10K"],
    "15K": fitness.DISTANCES["15K"],
    "10 Miles": 10.0,
    "Half Marathon": fitness.DISTANCES["Half Marathon"],
    "Marathon": fitness.DISTANCES["Marathon"],
    "50K": 50000 / fitness.MILE_METERS,
    "50 Miles": 50.0,
    "100K": 100000 / fitness.MILE_METERS,
    "100 Miles": 100.0,
}
CUSTOM = "Custom"
MIN_CUSTOM_MILES, MAX_CUSTOM_MILES = 1.0, 250.0
MIN_WEEKLY_MILES, MAX_WEEKLY_MILES = 5.0, 120.0
DEFAULT_MAINTAIN_MILES = 15.0      # used when there is no running history

# Roles a goal can have right now (see classify).
PRIORITY = "priority"
TUNE_UP_QUIET = "tune_up_quiet"
TUNE_UP_ADJUSTS = "tune_up_adjusts"
LATER = "later"
STANDBY = "standby"
PAST = "past"
ARCHIVED = "archived"

ROLE_TEXT = {
    PRIORITY: "Your plan follows this",
    TUNE_UP_QUIET: "Tune-up race: your plan doesn't change",
    TUNE_UP_ADJUSTS: "Tune-up race: your plan includes a short taper",
    LATER: "Becomes your priority after the race before it",
    STANDBY: "Used when no race is coming up",
    PAST: "Race date has passed",
    ARCHIVED: "Archived",
}


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def distance_name(miles):
    """'Marathon' for 26.2, '12.5 mi' for an unusual distance."""
    for name, value in GOAL_DISTANCES.items():
        if abs(value - miles) < 0.02:
            return name
    return f"{miles:g} mi"


def monday_on_or_before(day):
    return day - timedelta(days=day.weekday())


def is_long_race(goal):
    return goal["kind"] == "race" and goal["distance_miles"] >= PRIORITY_MIN_MILES


def race_day(goal):
    return date.fromisoformat(goal["race_date"])


# ---------------------------------------------------------------------------
# Migration: your original single race becomes goal #1
# ---------------------------------------------------------------------------
def ensure_goals(db_path=db.DB_PATH):
    """
    If there are no goals yet but a race profile exists (every database made
    before goals existed), turn that race into the first goal and mark the
    saved plan as built for it. Safe to call any time; does nothing otherwise.
    """
    profile = db.get_profile(db_path)
    if profile is None or profile.get("goals_migrated"):
        return
    if db.get_goals(db_path):
        db.mark_goals_migrated(db_path)
        return
    goal_id = db.add_goal(
        profile["race_name"], "race", "Half Marathon",
        round(fitness.HALF_MARATHON_MILES, 3), profile["race_date"],
        profile["goal_time_seconds"], downhill=1,
        plan_start=profile["plan_start_date"],
        start_miles=plan_generator.START_MILES, db_path=db_path)
    if db.get_plan_weeks(db_path):
        db.set_plan_goal(goal_id, db_path)
    db.mark_goals_migrated(db_path)


# ---------------------------------------------------------------------------
# Which goal drives the plan
# ---------------------------------------------------------------------------
def classify(goals, today):
    """
    Give every goal a role. Returns {goal_id: role}, plus the priority goal
    is available from priority_goal(). See the module notes for the rules.
    """
    roles = {}
    live = []                           # active races that haven't happened
    for goal in goals:
        if goal["status"] == "archived":
            roles[goal["id"]] = ARCHIVED
        elif goal["kind"] == "race":
            if race_day(goal) < today:
                roles[goal["id"]] = PAST
            else:
                live.append(goal)

    live.sort(key=lambda g: (g["race_date"], g["id"]))
    long_races = [g for g in live if is_long_race(g)]
    priority = (long_races or live or [None])[0]

    maintain = [g for g in goals
                if g["kind"] == "maintain" and g["status"] == "active"]
    maintain.sort(key=lambda g: g["id"], reverse=True)    # newest wins

    if priority is not None:
        roles[priority["id"]] = PRIORITY
        for goal in live:
            if goal["id"] == priority["id"]:
                continue
            gap = (race_day(priority) - race_day(goal)).days
            if gap < 0 or (gap == 0 and goal["id"] > priority["id"]):
                roles[goal["id"]] = LATER
            elif gap <= TUNE_UP_WINDOW_DAYS:
                roles[goal["id"]] = TUNE_UP_QUIET
            else:
                roles[goal["id"]] = TUNE_UP_ADJUSTS
        for goal in maintain:
            roles[goal["id"]] = STANDBY
    else:
        for index, goal in enumerate(maintain):
            roles[goal["id"]] = PRIORITY if index == 0 else STANDBY
    return roles


def priority_goal(goals, today):
    """The goal the plan follows, or None."""
    roles = classify(goals, today)
    for goal in goals:
        if roles.get(goal["id"]) == PRIORITY:
            return goal
    return None


def tune_up_goals(goals, today):
    """Races that get a small taper built into the plan (see module notes)."""
    roles = classify(goals, today)
    return [g for g in goals if roles.get(g["id"]) == TUNE_UP_ADJUSTS]


def _target_for(goal):
    """The 'target' dict (see active_target) for one goal row, or 'none'."""
    half = round(fitness.HALF_MARATHON_MILES, 3)
    if goal is None:
        return {"kind": "none", "goal": None, "name": "No goal yet",
                "race_date": None, "miles": half, "label": "Half Marathon",
                "goal_seconds": None, "weekly_miles": None,
                "downhill": False}
    if goal["kind"] == "maintain":
        return {"kind": "maintain", "goal": goal, "name": goal["name"],
                "race_date": None, "miles": half, "label": "Half Marathon",
                "goal_seconds": None,
                "weekly_miles": goal["target_weekly_miles"],
                "downhill": False}
    label = goal["distance_label"]
    if label in (None, CUSTOM):
        label = distance_name(goal["distance_miles"])
    return {"kind": "race", "goal": goal, "name": goal["name"],
            "race_date": race_day(goal), "miles": goal["distance_miles"],
            "label": label, "goal_seconds": goal["goal_time_seconds"],
            "weekly_miles": None, "downhill": bool(goal["downhill"])}


def active_target(db_path=db.DB_PATH, today=None):
    """
    What the plan SHOULD follow right now, as one dict:

      kind          "race", "maintain" or "none"
      goal          the goal row (or None)
      name          text for the header
      race_date     a date (race goals) or None
      miles         the distance to predict/pace for (the race distance, or a
                    half marathon when there is no race)
      label         distance name, e.g. "Marathon"
      goal_seconds  the goal time, or None
      weekly_miles  target weekly miles (maintenance goals), or None
      downhill      True for a net-downhill course
    """
    today = today or date.today()
    ensure_goals(db_path)
    return _target_for(priority_goal(db.get_goals(db_path), today))


def view_target(db_path=db.DB_PATH, today=None):
    """
    What the screens (header, dashboard, predictions, charts) show. Normally
    the same as active_target. The one difference: when your saved plan
    follows a goal that is no longer the priority (for instance a race that
    just finished and nothing replaces it), the screens keep showing that
    goal, so "Race complete!" appears instead of everything going blank.
    """
    today = today or date.today()
    ensure_goals(db_path)
    target = active_target(db_path, today)
    profile = db.get_profile(db_path)
    saved = profile.get("plan_goal_id") if profile else None
    if saved is None or (target["goal"] and target["goal"]["id"] == saved):
        return target
    if not db.get_plan_weeks(db_path):
        return target
    old = db.get_goal(saved, db_path)
    if old is not None and target["goal"] is None:
        return _target_for(old)
    return target


# ---------------------------------------------------------------------------
# Weekly mileage suggestion for maintenance
# ---------------------------------------------------------------------------
def recent_weekly_miles(run_logs, today, weeks=4):
    """
    Miles you ran in each of the last `weeks` COMPLETE Mon-Sun weeks, oldest
    first, as [(week_start_date, miles)]. Weeks before your first logged run
    are left out (a week you hadn't started logging isn't a rest week).
    """
    if not run_logs:
        return []
    first = min(date.fromisoformat(r["date"]) for r in run_logs)
    this_monday = monday_on_or_before(today)
    result = []
    for back in range(weeks, 0, -1):
        start = this_monday - timedelta(days=7 * back)
        if start + timedelta(days=6) < first:
            continue
        end = start + timedelta(days=6)
        miles = sum(r["distance_miles"] or 0 for r in run_logs
                    if start <= date.fromisoformat(r["date"]) <= end)
        result.append((start, miles))
    return result


def suggest_weekly_miles(run_logs, today):
    """
    A weekly mileage to maintain, from your recent running: the average of
    your last four complete weeks, rounded to a half mile. Returns None when
    there are fewer than two weeks of history to go on. The caller falls
    back to DEFAULT_MAINTAIN_MILES.
    """
    weeks = recent_weekly_miles(run_logs, today)
    if len(weeks) < 2:
        return None
    average = sum(miles for _, miles in weeks) / len(weeks)
    if average < 1:
        return None
    return plan_generator.round_half(average)


# ---------------------------------------------------------------------------
# Checking the Goals form
# ---------------------------------------------------------------------------
def validate_goal_entry(kind, name, distance, custom_miles, date_text,
                        time_text, weekly_text, downhill, today,
                        allow_past=False):
    """
    Check what was typed. Returns a dict ready for db.add_goal / update_goal
    or raises ValueError with a friendly message.
    """
    name = (name or "").strip()
    if not name:
        raise ValueError("Give the goal a name, like \"Fall Marathon\".")
    if len(name) > 80:
        raise ValueError("Keep the name under 80 characters.")

    if kind == "maintain":
        weekly = None
        if (weekly_text or "").strip():
            try:
                weekly = float(weekly_text.strip())
            except ValueError:
                raise ValueError("Weekly miles must be a number, like 20."
                                 ) from None
            if not MIN_WEEKLY_MILES <= weekly <= MAX_WEEKLY_MILES:
                raise ValueError(
                    f"Weekly miles should be between {MIN_WEEKLY_MILES:g} "
                    f"and {MAX_WEEKLY_MILES:g}.")
            weekly = plan_generator.round_half(weekly)
        return {"name": name, "kind": "maintain", "distance_label": None,
                "distance_miles": None, "race_date": None,
                "goal_time_seconds": None, "target_weekly_miles": weekly,
                "downhill": 0}

    if kind != "race":
        raise ValueError("Choose a race goal or a maintain-fitness goal.")

    if distance == CUSTOM:
        try:
            miles = float((custom_miles or "").strip())
        except ValueError:
            raise ValueError("Enter the race distance in miles, like 31."
                             ) from None
        if not MIN_CUSTOM_MILES <= miles <= MAX_CUSTOM_MILES:
            raise ValueError(f"Distance should be between "
                             f"{MIN_CUSTOM_MILES:g} and "
                             f"{MAX_CUSTOM_MILES:g} miles.")
        miles = round(miles, 3)
    elif distance in GOAL_DISTANCES:
        miles = round(GOAL_DISTANCES[distance], 3)
    else:
        raise ValueError("Choose a race distance.")

    try:
        race = date.fromisoformat((date_text or "").strip())
    except ValueError:
        raise ValueError("Enter the race date like 2027-04-24.") from None
    if race < today and not allow_past:
        raise ValueError("The race date has already passed. Choose a "
                         "future date.")

    seconds = None
    if (time_text or "").strip():
        seconds = fitness.parse_time(time_text)
        fitness.validate_result(seconds, miles)

    return {"name": name, "kind": "race", "distance_label": distance,
            "distance_miles": miles, "race_date": race.isoformat(),
            "goal_time_seconds": seconds, "target_weekly_miles": None,
            "downhill": 1 if downhill else 0}
