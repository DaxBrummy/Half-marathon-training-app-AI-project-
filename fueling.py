"""
fueling.py - Fueling recommendations for your upcoming long runs (no GUI).

Two jobs:
  1. A STARTING PLAN based on how long a run will take.
  2. ADJUSTMENTS based on your own fueling logs: what you took and
     how your stomach felt. Clean runs earn a gradual increase; stomach
     trouble means holding or backing off.

These are general endurance-fueling guidelines, not medical advice. If you
have repeated stomach problems or a medical condition, talk to a doctor or a
sports dietitian.

THE RULES
  Starting plan (no logs yet), by expected run time:
        under 75 min        water only; no fuel needed
        75 minutes or more  50 g carbs/hour (START_CARBS_PER_HOUR: the rate
                            this runner already handles well)
  Ceiling for any run:      50 g/h under 105 min, otherwise your goal.

YOUR FUELING GOAL (Fueling page, "Your fueling goal")
  The goal is the carbs per hour you want to be taking on your long runs. It
  starts at 60 g/h (DEFAULT_GOAL), which is exactly how the rules worked
  before the goal was adjustable. Two ways to use it:
    gradual (default)  start at 50 g/h (or the goal, if that's lower) and
                       step toward the goal as the rules below allow. Runs
                       under 105 minutes stay at or below 50 g/h.
    exact              every run of 75+ minutes is planned at the goal, no
                       build-up. If your last fueled run upset your stomach,
                       the plan says so but still uses the goal.
  Either way, the 60 g/h that used to be fixed is now the goal.

ONE RUN BY HAND
  Any upcoming run can be given its own amount (OVERRIDE_MIN to OVERRIDE_MAX
  g/h) that beats both the goal and the rules for that one run. It is kept
  by date (db.fuel_overrides), so the plan rebuilding itself doesn't lose it,
  and the plan says what it would have used without it.

  Adjusting (uses your most recent logs that included fuel; water-only runs
  say nothing about how you handle carbs, so they're skipped):
    * latest run SEVERE stomach trouble -> back off 15 g/h (never below 20)
    * latest run MILD trouble           -> go back to the last rate that felt
                                           fine, or drop 5 g/h if there isn't
                                           one
    * latest run CLEAN, first time      -> repeat the same rate once more
    * two CLEAN runs in a row at about the same rate
                                        -> step up: +10 g/h if under 40,
                                           otherwise +5, never above the goal
  Going up only happens after two clean runs, and always one small step.

THE FUELING PLAN IT BUILDS
  Gel timing uses the first-fuel time that worked for you before (default
  minute 40), spaces gels 25-45 minutes apart to hit the target, and takes the
  last gel at least 15 minutes before the end. Carbs from sports drink you
  logged count toward the target, so you take fewer gels. Fluids and
  electrolytes come from what you logged (default 20 oz/hour).

Units (same as the rest of the app): minutes, grams of carbohydrate, ounces.
"""

from datetime import date

import db
import fuellog

# --- the numbers behind the rules -------------------------------------------
WATER_ONLY_MINUTES = fuellog.FUEL_MIN_SECONDS // 60       # 75
MIN_CARBS_PER_HOUR = 20
START_CARBS_PER_HOUR = 50        # where every fueled run starts
DEFAULT_GOAL = 60                # g/h goal until you set your own
GOAL_MIN = 30                    # the goal box accepts this range
GOAL_MAX = 100
OVERRIDE_MIN = MIN_CARBS_PER_HOUR    # a single run can go lower than the goal
OVERRIDE_MAX = GOAL_MAX
MAX_CARBS_PER_HOUR = DEFAULT_GOAL    # (the old fixed top of the range)
RECENT_LOGS = 4                  # how many past logs are considered
SIMILAR_RATE = 5                 # g/h: runs this close count as "the same rate"

GEL_INTERVAL_MIN = 25            # minutes between gels, shortest and longest
GEL_INTERVAL_TIGHT = 20          # shortest, for targets above 50 g/h (below)
EARLY_FIRST_FUEL = 20            # first gel by this minute for those targets
BIGGEST_GEL_G = 45               # don't suggest gels with more carbs than this
BIGGEST_DRINK_G_PER_HOUR = 45    # ... or sports drink beyond this
GEL_INTERVAL_MAX = 45
LAST_GEL_BUFFER = 15             # no gel in the final 15 minutes
DEFAULT_FIRST_FUEL = 40
DEFAULT_FLUIDS_OZ_PER_HOUR = 20
FALLBACK_PACE_SECS = 660         # 11:00/mile, used if a workout has no pace

RUN_TYPES = ("easy", "long", "tempo", "intervals", "race")

# A "basis" says why the target is what it is (used by the screens and tests).
BASES = ("start", "confirm", "raise", "hold_max", "mild", "severe", "goal",
         "manual")

MODES = {"gradual": "Work up to it gradually",
         "exact": "Use it on every long run"}
DEFAULT_MODE = "gradual"


# ---------------------------------------------------------------------------
# Run length
# ---------------------------------------------------------------------------
def estimate_minutes(workout):
    """Expected running time of a planned workout, in minutes."""
    pace = workout.get("target_pace_secs") or FALLBACK_PACE_SECS
    return (workout["distance_miles"] or 0) * pace / 60


def start_rate(minutes, goal=DEFAULT_GOAL):
    """
    Starting carbs/hour for a run of this length (0 = water only). It is the
    usual 50 g/h, or the goal itself when the goal is lower than that.
    """
    if minutes < WATER_ONLY_MINUTES:
        return 0
    return min(goal, START_CARBS_PER_HOUR)


def duration_ceiling(minutes, goal=DEFAULT_GOAL):
    """
    Highest carbs/hour to suggest for a run of this length: the goal, except
    that runs under 105 minutes stay at or below 50 g/h while you build up.
    """
    return min(goal, START_CARBS_PER_HOUR) if minutes < 105 else goal


# ---------------------------------------------------------------------------
# Your fueling goal
# ---------------------------------------------------------------------------
def _whole_number(text, low, high, what, example):
    """
    A whole number of g/h from `text`, between low and high. `what` names it
    in the messages ("fueling goal", "amount"). Raises ValueError with a
    message that can be shown as-is.
    """
    text = (text or "").strip().lower().replace("g/h", "").strip()
    if not text:
        raise ValueError(f"Enter your {what} as grams of carbs per hour, "
                         f"for example {example}.")
    try:
        number = float(text)
    except ValueError:
        raise ValueError(f"The {what} should be a number of grams of carbs "
                         f"per hour, for example {example}.") from None
    if number != number or number in (float("inf"), float("-inf")):
        raise ValueError(f"The {what} should be a number of grams of carbs "
                         f"per hour, for example {example}.")
    if number != int(number):
        raise ValueError(f"Use a whole number of grams per hour for the "
                         f"{what}, for example {example}.")
    number = int(number)
    if not low <= number <= high:
        raise ValueError(f"A {what} between {low} and {high} grams of carbs "
                         f"per hour is accepted. {number} is outside that "
                         "range.")
    return number


def validate_goal(goal_text, mode_text=DEFAULT_MODE):
    """
    Check what was typed in the goal box. Returns (goal, mode) or raises
    ValueError with a message that can be shown as-is.
    """
    goal = _whole_number(goal_text, GOAL_MIN, GOAL_MAX, "fueling goal", 60)
    mode = (mode_text or DEFAULT_MODE).strip().lower()
    if mode not in MODES:
        raise ValueError("Choose how the plan should use the goal.")
    return goal, mode


def validate_override(amount_text):
    """Check the amount typed for one run. Returns g/h or raises ValueError."""
    return _whole_number(amount_text, OVERRIDE_MIN, OVERRIDE_MAX, "amount",
                         45)


def goal_example(goal, gel_carbs=fuellog.DEFAULT_GEL_CARBS):
    """What a goal means for a 2-hour run, e.g. 'At 60 g/h, a 2-hour run
    takes about 120 g of carbs, roughly 5 gels of 25 g.'"""
    total = goal * 2
    return (f"At {goal} g/h, a 2-hour run takes about {total} g of carbs, "
            f"roughly {round(total / gel_carbs)} gels of {gel_carbs:g} g.")


def resolve_settings(saved):
    """
    (goal, mode) from db.get_fuel_goal's answer, with the defaults filled in
    for anything not chosen yet (or not usable).
    """
    goal = (saved or {}).get("goal")
    mode = (saved or {}).get("mode")
    if not isinstance(goal, int) or not GOAL_MIN <= goal <= GOAL_MAX:
        goal = DEFAULT_GOAL
    if mode not in MODES:
        mode = DEFAULT_MODE
    return goal, mode


def current_settings(db_path=db.DB_PATH):
    """The saved (goal, mode), or the defaults."""
    return resolve_settings(db.get_fuel_goal(db_path))


# ---------------------------------------------------------------------------
# Learning from your logs
# ---------------------------------------------------------------------------
def informative_logs(fuel_logs):
    """
    The most recent logs where fuel was actually taken, newest first. Each
    row is from db.get_fueling_logs (which is already newest first).
    """
    fueled = [f for f in fuel_logs
              if f["carbs_per_hour_g"] and f["carbs_per_hour_g"] > 0]
    return fueled[:RECENT_LOGS]


def _clean_streak(logs):
    """How many of the newest logs in a row were clean at about the same rate."""
    latest_rate = logs[0]["carbs_per_hour_g"]
    streak = 0
    for log in logs:
        if (log["gi_rating"] == "none"
                and log["carbs_per_hour_g"] >= latest_rate - SIMILAR_RATE):
            streak += 1
        else:
            break
    return streak


def adapt(fuel_logs, goal=DEFAULT_GOAL):
    """
    Work out the carbs/hour to aim for from your past logs, never going above
    your goal. Returns (rate, basis, reason). rate is None when there is
    nothing to learn from yet (then the starting plan applies).
    """
    logs = informative_logs(fuel_logs)
    if not logs:
        return (None, "start",
                "No fueling logs yet, so this is a starting plan based on "
                "the length of the run.")

    latest = logs[0]
    rate = latest["carbs_per_hour_g"]
    when = date.fromisoformat(latest["run_date"]).strftime("%b %d")

    if latest["gi_rating"] == "severe":
        new = max(MIN_CARBS_PER_HOUR, rate - 15)
        return (new, "severe",
                f"Your {when} run at {rate:.0f} g/h gave severe stomach "
                f"trouble, so this backs off to {new:.0f} g/h. Stay here "
                "until you have two clean runs.")

    if latest["gi_rating"] == "mild":
        last_clean = next((l for l in logs if l["gi_rating"] == "none"), None)
        if last_clean and last_clean["carbs_per_hour_g"] < rate:
            new = last_clean["carbs_per_hour_g"]
            return (new, "mild",
                    f"Your {when} run at {rate:.0f} g/h gave some stomach "
                    f"discomfort, so this goes back to {new:.0f} g/h, the "
                    "rate that felt fine.")
        new = max(MIN_CARBS_PER_HOUR, rate - 5)
        return (new, "mild",
                f"Your {when} run at {rate:.0f} g/h gave some stomach "
                f"discomfort, so this eases to {new:.0f} g/h.")

    streak = _clean_streak(logs)
    if streak < 2:
        return (rate, "confirm",
                f"One clean run at {rate:.0f} g/h so far. Repeat it once "
                "more before increasing.")
    if rate >= goal:
        if goal == DEFAULT_GOAL:
            top = "That's the top of the usual range, so stay here."
        else:
            top = (f"That's your fueling goal of {goal} g/h, so stay "
                   "here.")
        return (goal, "hold_max",
                f"You're handling {rate:.0f} g/h well. {top}")
    step = 10 if rate < 40 else 5
    new = min(goal, rate + step)
    return (new, "raise",
            f"{streak} clean runs in a row at about {rate:.0f} g/h, so this "
            f"steps up to {new:.0f} g/h.")


# ---------------------------------------------------------------------------
# Building the plan for one run
# ---------------------------------------------------------------------------
def _round5(value):
    return int(round(value / 5.0) * 5)


def _gel_schedule(minutes, gels_rate, gel_carbs, first_fuel,
                  min_gap=GEL_INTERVAL_MIN):
    """
    Minutes (from the start) at which to take a gel.

    The NUMBER of gels comes from the carbs needed over the whole run (the
    same way your logs work out carbs per hour). They are then spread from
    the first-fuel time to 15 minutes before the end, `min_gap` to 45 minutes
    apart (25 minutes, or 20 for the higher targets that need a gel more
    often), rounded to the nearest 5 minutes (the first one keeps its exact
    time).
    """
    needed = gels_rate * minutes / 60            # grams to come from gels
    if needed < gel_carbs / 2:                   # drink already covers it
        return []
    last_allowed = minutes - LAST_GEL_BUFFER
    first = int(min(first_fuel, last_allowed))
    count = max(1, round(needed / gel_carbs))
    # Never closer together than the minimum spacing.
    count = min(count, int((last_allowed - first) // min_gap) + 1)
    if count == 1:
        return [first]
    spacing = (last_allowed - first) / (count - 1)
    spacing = max(min_gap, min(GEL_INTERVAL_MAX, spacing))
    times = [first]
    for k in range(1, count):
        t = _round5(first + k * spacing)
        if t > last_allowed:
            break
        if t > times[-1]:
            times.append(t)
    return times


def _tips(basis, latest, minutes):
    tips = []
    if basis in ("goal", "manual"):
        # Planned at the goal (or the amount you chose) no matter what; use
        # the trouble tips only when the last fueled run went badly.
        trouble = latest["gi_rating"] if latest is not None else "none"
        if trouble in ("mild", "severe"):
            return _tips(trouble, latest, minutes)
        tips.append("This is your fueling goal. Take the gels on schedule "
                    "and log how your stomach felt." if basis == "goal" else
                    "You chose this amount yourself. Take the gels on "
                    "schedule and log how your stomach felt.")
    elif basis == "severe":
        tips += ["Take each gel with plain water instead of sports drink, so "
                 "the sugar isn't doubled up.",
                 "Try smaller, more frequent amounts (half a gel every "
                 "15-20 minutes) or a different brand or flavour.",
                 "If stomach trouble keeps happening even at low amounts, "
                 "talk to a doctor or sports dietitian."]
    elif basis == "mild":
        tips += ["Take gels with a few sips of water and start on schedule "
                 "rather than waiting until you feel flat.",
                 "Try splitting each gel into two halves, or swap a gel for "
                 "chews or drink mix to see if the type matters."]
    elif basis in ("confirm", "raise", "hold_max"):
        tips.append("Practice at this rate on your next long run, then log "
                    "how your stomach felt.")
    else:
        tips.append("Start at the low end and log how your stomach feels. "
                    "Your plan adjusts from there.")
    if latest is not None:
        if minutes >= 90 and not latest["used_electrolytes"]:
            tips.append("You didn't use electrolytes last time. Add them to "
                        "your fluids on long runs.")
    tips.append("Use the same products you plan to race with, and never "
                "try anything new on race day.")
    return tips


def _heads_up(latest, advice):
    """A sentence about stomach trouble on the latest fueled run ('' when it
    went fine)."""
    if latest is None or latest["gi_rating"] not in ("mild", "severe"):
        return ""
    when = date.fromisoformat(latest["run_date"]).strftime("%b %d")
    word = ("some stomach discomfort" if latest["gi_rating"] == "mild"
            else "severe stomach trouble")
    return (f" Heads-up: your {when} run at "
            f"{latest['carbs_per_hour_g']:.0f} g/h gave {word}. {advice}")


def _goal_reason(goal, latest):
    """Why an 'exact' plan uses the goal, plus a heads-up after stomach
    trouble."""
    return (f"Using your fueling goal of {goal} g/h for every run of 75 "
            "minutes or more."
            + _heads_up(latest, "Practice the goal on easier long runs and "
                                "watch how it feels, or switch the goal to "
                                "\"gradual\" to build up to it."))


def _manual_reason(override, natural, latest):
    """Why a run uses the amount you chose, and what the plan would have
    used."""
    if override == natural:
        start = (f"You set this run to {override} g/h by hand, which is also "
                 "what the plan would use.")
    else:
        start = (f"You set this run to {override} g/h by hand. Without that, "
                 f"the plan would use {natural} g/h.")
    return start + _heads_up(latest, "Take this one carefully and watch how "
                                     "it feels.")


def _above_practice_tip(override, informative):
    """A tip when the amount is well above anything logged so far ('' if
    not)."""
    clean = [l["carbs_per_hour_g"] for l in informative
             if l["gi_rating"] == "none"]
    if clean:
        top = max(clean)
        if override > top + 10:
            return (f"This is well above your recent fueling logs (the "
                    f"highest run that felt fine was {top:.0f} g/h). Your "
                    "stomach adjusts best in small steps.")
    elif override > START_CARBS_PER_HOUR + 10:
        return (f"You haven't logged a run that felt fine at this amount "
                f"yet; {START_CARBS_PER_HOUR} g/h is the usual starting "
                "point. Your stomach adjusts best in small steps.")
    return ""


SHORTFALL_NOTE = 8               # g/h below the target before we say so


def _shortfall_tip(plan, target, hours, min_gap):
    """Why the gels fall short of the target, and what would close the gap."""
    got = plan["achieved_carbs_per_hour"]
    gap = target - got
    parts = [f"Even with a {plan['gel_carbs']:g} g gel every {min_gap} "
             f"minutes or so, this run works out to about {got:.0f} g/h, "
             f"short of the {target} g/h target."]
    options = []
    if plan["gels"]:
        bigger = int(-(-target * hours // plan["gels"] // 5) * 5)
        if bigger <= BIGGEST_GEL_G:
            options.append(f"gels with about {bigger} g of carbs each")
    if gap <= BIGGEST_DRINK_G_PER_HOUR:
        options.append(f"sports drink for the other {gap:.0f} g/h or so")
    if options:
        parts.append("To close the gap, try " + " or ".join(
            options) + ".")
    else:
        parts.append("That is more than gels can deliver on a run this "
                     "length, so work up to it on longer runs or mix gels "
                     "with sports drink.")
    return " ".join(parts)


def recommend(minutes, fuel_logs, goal=DEFAULT_GOAL, mode=DEFAULT_MODE,
              override=None):
    """
    The fueling plan for a run expected to take `minutes`, given your fueling
    logs (db.get_fueling_logs rows, newest first) and your fueling goal
    (g/h) and how to use it ("gradual" or "exact"). `override` is an amount
    (g/h) you chose by hand for this one run; it replaces the plan's amount.
    Returns a dict:

      minutes, goal, mode, override, natural_carbs_per_hour (what the plan
      would use without an override), water_only, basis, reason,
      target_carbs_per_hour, achieved_carbs_per_hour,
      gel_minutes (list), gels, gel_carbs, drink_carbs_per_hour,
      fluids_oz_per_hour, fluids_total_oz, electrolytes, tips, last_note
    """
    informative = informative_logs(fuel_logs)
    latest = informative[0] if informative else None
    plan = {"minutes": minutes, "goal": goal, "mode": mode,
            "override": None, "natural_carbs_per_hour": 0,
            "water_only": False, "tips": [],
            "last_note": None, "gel_minutes": [], "gels": 0,
            "gel_carbs": fuellog.DEFAULT_GEL_CARBS,
            "drink_carbs_per_hour": 0.0,
            "fluids_oz_per_hour": DEFAULT_FLUIDS_OZ_PER_HOUR,
            "fluids_total_oz": 0, "electrolytes": False,
            "target_carbs_per_hour": 0, "achieved_carbs_per_hour": 0}

    if minutes < WATER_ONLY_MINUTES:
        plan.update(water_only=True, basis="start",
                    reason=("Runs under about 75 minutes don't need fuel. "
                            "Water is fine."))
        return plan

    if mode == "exact":
        basis, reason, target = "goal", _goal_reason(goal, latest), goal
    else:
        rate, basis, reason = adapt(fuel_logs, goal)
        start = start_rate(minutes, goal)
        target = start if rate is None else rate
        ceiling = duration_ceiling(minutes, goal)
        if target > ceiling:
            target = ceiling
            if ceiling < goal:
                reason += (f" (Capped at {ceiling} g/h for a run this "
                           "length.)")
            else:
                reason += (f" (Capped at {ceiling} g/h, your fueling "
                           "goal.)")
    plan["natural_carbs_per_hour"] = target
    if override is not None:
        basis, reason = "manual", _manual_reason(override, target, latest)
        target = override
        plan["override"] = override
    plan.update(basis=basis, reason=reason, target_carbs_per_hour=target)

    hours = minutes / 60
    if latest is not None:
        if latest["carbs_per_gel_g"]:
            plan["gel_carbs"] = latest["carbs_per_gel_g"]
        if latest["drink_carbs_g"]:
            plan["drink_carbs_per_hour"] = (
                latest["drink_carbs_g"] / (latest["run_duration_seconds"] / 3600))
        if latest["fluids_oz"]:
            per_hour = latest["fluids_oz"] / (latest["run_duration_seconds"]
                                              / 3600)
            if 8 <= per_hour <= 32:
                plan["fluids_oz_per_hour"] = round(per_hour)
        if latest["change_note"]:
            plan["last_note"] = (
                f"Your note from "
                f"{date.fromisoformat(latest['run_date']).strftime('%b %d')}: "
                f"\"{latest['change_note']}\"")

    last_clean = next((l for l in informative if l["gi_rating"] == "none"
                       and l["first_fuel_minute"] is not None), None)
    first_fuel = (last_clean["first_fuel_minute"] if last_clean
                  else DEFAULT_FIRST_FUEL)

    gels_rate = max(0.0, target - plan["drink_carbs_per_hour"])
    # Up to 50 g/h the usual spacing (25 minutes or more) is enough. Higher
    # targets need a gel a little more often to be reachable at all.
    min_gap = (GEL_INTERVAL_MIN if target <= START_CARBS_PER_HOUR
               else GEL_INTERVAL_TIGHT)
    if target > START_CARBS_PER_HOUR:
        first_fuel = min(first_fuel, EARLY_FIRST_FUEL)    # no time to waste
    plan["gel_minutes"] = _gel_schedule(minutes, gels_rate, plan["gel_carbs"],
                                        first_fuel, min_gap)
    plan["gels"] = len(plan["gel_minutes"])
    plan["achieved_carbs_per_hour"] = round(
        plan["gels"] * plan["gel_carbs"] / hours + plan["drink_carbs_per_hour"])
    plan["fluids_total_oz"] = round(plan["fluids_oz_per_hour"] * hours)
    plan["electrolytes"] = True
    plan["tips"] = _tips(basis, latest, minutes)
    if override is not None:
        extra = _above_practice_tip(override, informative)
        if extra:
            plan["tips"].insert(0, extra)
    # With your own goal, say so when the gels alone fall short of it.
    own_goal = goal != DEFAULT_GOAL or mode == "exact" or override is not None
    shortfall = target - plan["achieved_carbs_per_hour"]
    if shortfall >= SHORTFALL_NOTE and (own_goal or target > START_CARBS_PER_HOUR):
        plan["tips"].insert(0, _shortfall_tip(plan, target, hours, min_gap))
    return plan


# ---------------------------------------------------------------------------
# Wording
# ---------------------------------------------------------------------------
def summary_line(rec):
    """One line, e.g. '3 gels (25 g) at minutes 40, 70, 100; about 45 g carbs/h;
    30 oz fluids with electrolytes'."""
    if rec["water_only"]:
        return "Water only (under 75 minutes)"
    parts = []
    if rec["gels"]:
        word = "gel" if rec["gels"] == 1 else "gels"
        times = ", ".join(str(m) for m in rec["gel_minutes"])
        parts.append(f"{rec['gels']} {word} ({rec['gel_carbs']:g} g) at "
                     f"minute{'s' if rec['gels'] != 1 else ''} {times}")
    if rec["drink_carbs_per_hour"]:
        parts.append(f"sports drink (~{rec['drink_carbs_per_hour']:.0f} g/h)")
    if not parts:
        parts.append("sports drink only")
    parts.append(f"about {rec['achieved_carbs_per_hour']:.0f} g carbs/h")
    if rec.get("override") is not None:
        parts[-1] += f" (your {rec['override']} g/h target)"
    parts.append(f"{rec['fluids_total_oz']:g} oz fluids with electrolytes")
    return "; ".join(parts)


def detail_text(rec):
    """Several lines explaining a recommendation, for the detail panel."""
    lines = [rec["reason"], ""]
    if rec["water_only"]:
        return "\n".join(lines).strip()
    lines.append(f"Target: about {rec['target_carbs_per_hour']:.0f} g of "
                 f"carbs per hour ({rec['minutes']:.0f} minute run).")
    if rec["gels"]:
        word = "gel" if rec["gels"] == 1 else "gels"
        times = ", ".join(str(m) for m in rec["gel_minutes"])
        lines.append(f"Gels: {rec['gels']} {word} of {rec['gel_carbs']:g} g, "
                     f"at minute {times}.")
    if rec["drink_carbs_per_hour"]:
        lines.append(f"Sports drink: about {rec['drink_carbs_per_hour']:.0f} g "
                     "of carbs per hour, counted toward the target.")
    lines.append(f"Fluids: about {rec['fluids_oz_per_hour']:g} oz per hour "
                 f"({rec['fluids_total_oz']:g} oz total), with electrolytes.")
    lines.append(f"You'd get about {rec['achieved_carbs_per_hour']:.0f} g "
                 "carbs per hour.")
    if rec["last_note"]:
        lines += ["", rec["last_note"]]
    lines += [""] + [f"- {tip}" for tip in rec["tips"]]
    lines += ["", "General guidance, not medical advice."]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Database-backed helpers
# ---------------------------------------------------------------------------
def recommendation_for_workout(workout, db_path=db.DB_PATH):
    """The fueling plan for a planned workout (uses your fueling logs and
    your fueling goal)."""
    goal, mode = current_settings(db_path)
    return recommend(estimate_minutes(workout), db.get_fueling_logs(db_path),
                     goal, mode,
                     db.get_fuel_overrides(db_path).get(workout["date"]))


def _worth_a_plan(workout):
    """Long runs, races, and any run expected to take 75+ minutes."""
    return (workout["workout_type"] in RUN_TYPES
            and (workout["workout_type"] in ("long", "race")
                 or estimate_minutes(workout) >= WATER_ONLY_MINUTES))


def upcoming_recommendations(today=None, db_path=db.DB_PATH, limit=5):
    """
    Fueling plans for your next few long runs (today onward, not yet done).
    Returns a list of {"workout": ..., "minutes": ..., "rec": ...}.
    Only runs that need fuel (75+ minutes) are included, so the first
    short long runs of the plan don't clutter the list.
    """
    today_iso = (today or date.today()).isoformat()
    done = {log["workout_id"] for log in db.get_run_logs(db_path=db_path)
            if log["workout_id"] is not None}
    fuel_logs = db.get_fueling_logs(db_path)
    goal, mode = current_settings(db_path)
    overrides = db.get_fuel_overrides(db_path)
    found = []
    for workout in db.get_workouts(start_date=today_iso, db_path=db_path):
        if workout["id"] in done or not _worth_a_plan(workout):
            continue
        minutes = estimate_minutes(workout)
        if minutes < WATER_ONLY_MINUTES:
            continue
        found.append({"workout": workout, "minutes": minutes,
                      "rec": recommend(minutes, fuel_logs, goal, mode,
                                       overrides.get(workout["date"]))})
        if len(found) == limit:
            break
    return found


def plan_line(workout, today=None, db_path=db.DB_PATH):
    """
    One 'Fueling: ...' line for a planned workout, or '' when it doesn't
    apply (past days, completed runs, short easy runs, non-running days).
    """
    today_iso = (today or date.today()).isoformat()
    if workout["date"] < today_iso or not _worth_a_plan(workout):
        return ""
    if workout["id"] in {log["workout_id"]
                         for log in db.get_run_logs(db_path=db_path)
                         if log["workout_id"] is not None}:
        return ""
    rec = recommendation_for_workout(workout, db_path)
    return "Fueling: " + summary_line(rec)


def workout_for_override(run_date, today=None, db_path=db.DB_PATH):
    """
    The planned run on this date that can be given a fueling amount by hand,
    or None: it must be today or later, not done yet, and a run that needs
    fuel (75+ minutes).
    """
    today_iso = (today or date.today()).isoformat()
    if run_date < today_iso:
        return None
    done = {log["workout_id"] for log in db.get_run_logs(db_path=db_path)
            if log["workout_id"] is not None}
    for workout in db.get_workouts(run_date, run_date, db_path):
        if (workout["id"] not in done and _worth_a_plan(workout)
                and estimate_minutes(workout) >= WATER_ONLY_MINUTES):
            return workout
    return None


def stale_overrides(today=None, db_path=db.DB_PATH):
    """
    Amounts saved for upcoming dates that no longer have a run needing fuel
    (the long run moved, or got shorter), as [(date, g/h)] by date.
    """
    today_iso = (today or date.today()).isoformat()
    done = {log["workout_id"] for log in db.get_run_logs(db_path=db_path)
            if log["workout_id"] is not None}
    stale = []
    for run_date, amount in sorted(db.get_fuel_overrides(db_path).items()):
        if run_date < today_iso:
            continue
        if workout_for_override(run_date, today, db_path) is not None:
            continue
        if any(w["id"] in done
               for w in db.get_workouts(run_date, run_date, db_path)):
            continue                  # the run is done; the amount is spent
        stale.append((run_date, amount))
    return stale
