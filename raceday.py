"""
raceday.py - Your race-morning plan: when to wake, eat, warm up, and take each
gel, with clock times and approximate mile markers.

It has no screen code, so it can be tested on its own.

Where the fueling comes from: the same rules as the Fueling tab
(fueling.recommend), run for your GOAL finish time. That means it already
reflects your own fueling logs: the carbs per hour that worked, your usual gel
size, when you start fueling, and any stomach trouble.

Cold-weather tweaks (race morning is expected to be cold, about 35 F): you
sweat and feel thirsty less, so the fluid target is reduced, and the tips
cover layers, gels turning thick, and hands.

This is general guidance, not medical advice.
"""

from datetime import datetime, timedelta

import fitness
import fueling
import fuellog

DEFAULT_START = "07:00"           # 24-hour clock, HH:MM
DEFAULT_TEMP_F = 35
COLD_BELOW_F = 45                 # at or under this, apply cold tweaks
COLD_FLUID_FACTOR = 0.8           # drink ~20% less when it's cold
MIN_TEMP_F, MAX_TEMP_F = -20, 110


# ---------------------------------------------------------------------------
# Reading what you type
# ---------------------------------------------------------------------------
def parse_start_time(text):
    """
    '7:00', '07:00', '7:00 AM' or '7am' -> '07:00' (24-hour HH:MM).
    Raises ValueError with a friendly message otherwise.
    """
    cleaned = (text or "").strip().upper().replace(".", "")
    for pattern in ("%H:%M", "%I:%M %p", "%I:%M%p", "%I %p", "%I%p"):
        try:
            return datetime.strptime(cleaned, pattern).strftime("%H:%M")
        except ValueError:
            continue
    raise ValueError("Start time should look like 7:00 AM or 07:00.")


def parse_temperature(text):
    """'35' -> 35.0 (degrees Fahrenheit); ValueError if not a sensible number."""
    try:
        value = float((text or "").strip().replace("°", "")
                      .rstrip("fF").strip())
    except ValueError:
        raise ValueError("Temperature should be a number, like 35.") from None
    if not MIN_TEMP_F <= value <= MAX_TEMP_F:
        raise ValueError(f"Temperature should be between {MIN_TEMP_F} and "
                         f"{MAX_TEMP_F} F.")
    return value


def clock_text(start_hhmm, minutes_after):
    """'07:00' + 40 -> '7:40 AM' (negative minutes count back)."""
    start = datetime.strptime(start_hhmm, "%H:%M")
    moment = start + timedelta(minutes=minutes_after)
    return moment.strftime("%I:%M %p").lstrip("0")


# ---------------------------------------------------------------------------
# Building the plan
# ---------------------------------------------------------------------------
def _before_the_start(start):
    """The morning timeline up to the gun, as (clock time, instruction)."""
    steps = [
        (-180, "Wake up. Start drinking water or an electrolyte drink "
               "(about 16-20 oz over the next hour)."),
        (-150, "Breakfast: something familiar that's mostly carbs and low in "
               "fat and fiber, the same kind of thing you ate before your "
               "long runs."),
        (-75, "Arrive, use the bathroom, drop your bag."),
        (-45, "Stop drinking large amounts; small sips only from here."),
        (-30, "Last bathroom visit. Only take a gel now if you've practiced "
              "that on a long run."),
        (-20, "Warm up: 5-10 minutes of easy jogging and a few short "
              "strides. Keep your warm layer on."),
        (-5, "Line up in your corral and ditch your throwaway layer."),
    ]
    return [(clock_text(start, offset), text) for offset, text in steps]


def _altitude_tips(race_name):
    """Only the Salt Lake City race gets the altitude tip."""
    if "salt lake" not in (race_name or "").lower():
        return []
    return ["Salt Lake City sits around 4,200 ft. Drink well in the days "
            "before the race."]


def _cold_tips(temp_f):
    if temp_f > COLD_BELOW_F:
        return []
    return [
        "Dress for the first mile: gloves, a hat, and a cheap throwaway layer "
        "you can toss after a mile or two. You should feel a little cold "
        "while standing at the start.",
        "Cold makes gels thick and hard to open: carry one in an inside "
        "pocket against your body.",
        "You'll feel less thirsty in the cold. Take sips at aid stations "
        "anyway so you don't fall behind.",
    ]


def race_day_plan(goal_seconds, fuel_logs, start=DEFAULT_START,
                  temp_f=DEFAULT_TEMP_F, race_name="the race",
                  race_miles=None, fuel_goal=fueling.DEFAULT_GOAL,
                  fuel_mode=fueling.DEFAULT_MODE, fuel_override=None):
    """
    Everything for race morning as a dict:
      start, temp_f, goal_seconds, goal_pace, minutes, finish_clock,
      before (list of (time, text)), gels (list of {"minute", "clock",
      "mile"}), rec (the fueling recommendation), fluids_total_oz,
      fluids_note, based_on (text), tips (list of text)
    """
    race_miles = race_miles or fitness.HALF_MARATHON_MILES
    minutes = goal_seconds / 60
    goal_pace = goal_seconds / race_miles
    rec = fueling.recommend(minutes, fuel_logs, fuel_goal, fuel_mode,
                            fuel_override)

    gels = []
    for minute in rec["gel_minutes"]:
        miles = minute / minutes * race_miles
        gels.append({"minute": minute, "clock": clock_text(start, minute),
                     "mile": round(miles, 1)})

    cold = temp_f <= COLD_BELOW_F
    fluids = rec["fluids_total_oz"]
    if cold:
        fluids = round(fluids * COLD_FLUID_FACTOR)
    fluids_note = (f"About {fluids} oz over the race"
                   f"{', less than usual because it will be cold' if cold else ''}"
                   f"{', with electrolytes' if rec['electrolytes'] else ''}.")

    tips = [
        f"Go out at goal pace ({fitness.format_pace(goal_pace)}/mi) or a "
        f"touch slower for the first 2 miles. Don't chase the crowd.",
        "Nothing new on race day: only food, gels, shoes and clothes you've "
        "already run long in.",
    ] + _altitude_tips(race_name) + _cold_tips(temp_f) + list(rec["tips"])
    if rec["last_note"]:
        tips.append(rec["last_note"])

    if rec["basis"] in ("goal", "manual"):
        # Your own goal or amount decides the target, so say that.
        based_on = rec["reason"]
        if fuel_logs:
            based_on += f"  ({fuellog.summary_text(fuel_logs)})"
    elif fuel_logs:
        based_on = f"{rec['reason']}  ({fuellog.summary_text(fuel_logs)})"
    else:
        based_on = ("No fueling logs yet, so this uses the starting rules. "
                    "Practice it on your long runs and log how it goes.")
    return {
        "race_name": race_name, "start": start, "temp_f": temp_f,
        "race_miles": race_miles,
        "goal_seconds": goal_seconds, "goal_pace": goal_pace,
        "minutes": minutes,
        "finish_clock": clock_text(start, minutes),
        "before": _before_the_start(start), "gels": gels, "rec": rec,
        "fluids_total_oz": fluids, "fluids_note": fluids_note,
        "based_on": based_on,
        "tips": tips,
    }


def plan_text(plan):
    """The whole plan as plain text for the Race Day screen."""
    lines = [
        f"Start {clock_text(plan['start'], 0)}  |  about {plan['temp_f']:.0f} F"
        f"  |  goal {fitness.format_time(plan['goal_seconds'])} "
        f"({fitness.format_pace(plan['goal_pace'])}/mi), finishing around "
        f"{plan['finish_clock']}",
        "", "BEFORE THE START"]
    lines += [f"  {when:>9}  {what}" for when, what in plan["before"]]

    lines += ["", "DURING THE RACE"]
    if plan["gels"]:
        gel_carbs = plan["rec"]["gel_carbs"]
        for gel in plan["gels"]:
            lines.append(f"  {gel['clock']:>9}  Gel ({gel_carbs:g} g carbs) "
                         f"at minute {gel['minute']}, around mile "
                         f"{gel['mile']:g}")
    else:
        lines.append("  No gels in this plan.")
    if plan["rec"]["drink_carbs_per_hour"]:
        lines.append(f"  Sports drink at aid stations "
                     f"(about {plan['rec']['drink_carbs_per_hour']:.0f} g "
                     f"carbs/hour from drink).")
    lines.append(f"  Fluids: {plan['fluids_note']}")
    lines.append(f"  Carbs: about {plan['rec']['achieved_carbs_per_hour']:.0f}"
                 f" g/hour.")

    lines += ["", "WHERE THIS COMES FROM", f"  {plan['based_on']}"]
    lines += ["", "TIPS"] + [f"  - {tip}" for tip in plan["tips"]]
    lines += ["", "General guidance, not medical advice."]
    return "\n".join(lines)
