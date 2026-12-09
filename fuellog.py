"""
fuellog.py - Checking and organising fueling logs (no GUI code in here).

A fueling log describes what you ate and drank on one run: gels, sports
drink, electrolytes, and how your stomach felt. This file turns what you
typed on the Fueling screen into clean values, works out carbs per hour, and
decides which runs are worth a fueling log. fueling.py uses these logs to
recommend what to do on your next long run.

The first half of the file is plain functions with no database. The second
half (marked below) saves and updates logs in the database.

HOW CARBS PER HOUR IS WORKED OUT
    total carbs = (gels taken x grams of carbs per gel) + carbs in your drink
    carbs per hour = total carbs / hours of running (the whole run)
Carbs from sports drink are counted in grams, so check the bottle or mix label.

Units (same as the rest of the app): miles, seconds, ounces for fluids,
grams for carbohydrate.
"""

from datetime import date

import db
import fitness
import runlog

# Runs this long (or longer) are worth a fueling log even if they weren't
# labelled "long": the usual guideline is that fueling matters after about
# 75 minutes of running.
FUEL_MIN_SECONDS = 75 * 60
FUELED_TYPES = ("long", "race")

# What each GI (stomach) rating means. The keys are stored in the database.
GI_LEVELS = {
    "none": "None - felt good",
    "mild": "Mild - some discomfort",
    "severe": "Severe - had to slow down or stop",
}

DEFAULT_GEL_CARBS = 25        # a typical gel has 20-25 g of carbs

MAX_GELS = 20
MAX_CARBS_PER_HOUR = 120      # above this is almost certainly a typo
MAX_FLUIDS_OZ = 200
MAX_DRINK_CARBS = 400


# ---------------------------------------------------------------------------
# Which runs get a fueling log
# ---------------------------------------------------------------------------
def is_fuelable(log):
    """True for long runs, races, and any run of 75 minutes or more."""
    return (log["workout_type"] in FUELED_TYPES
            or log["duration_seconds"] >= FUEL_MIN_SECONDS)


def runs_needing_fuel_log(logs, fuel_logs, include_run_id=None):
    """
    Runs that can be given a fueling log, newest first: fuelable runs that
    don't have one yet. `include_run_id` keeps one run in the list even if it
    already has a log (used while editing that log).
    `logs` are rows from db.get_run_logs; `fuel_logs` from db.get_fueling_logs.
    """
    taken = {f["run_log_id"] for f in fuel_logs}
    return [log for log in logs
            if is_fuelable(log)
            and (log["id"] not in taken or log["id"] == include_run_id)]


def run_label(log):
    """'Sat Nov 21 - Long run - 6.0 mi (1:19:30)' for the run drop-down."""
    when = date.fromisoformat(log["date"])
    kind = runlog.WORKOUT_TYPES.get(log["workout_type"], log["workout_type"])
    return (f"{when:%a %b %d} - {kind} - {log['distance_miles']:.1f} mi "
            f"({fitness.format_time(log['duration_seconds'])})")


# ---------------------------------------------------------------------------
# Maths
# ---------------------------------------------------------------------------
def carbs_per_hour(gels, gel_carbs, drink_carbs, duration_seconds):
    """Grams of carbohydrate per hour of running (see the header)."""
    total = (gels or 0) * (gel_carbs or 0) + (drink_carbs or 0)
    return total / (duration_seconds / 3600)


def gel_interval_text(duration_seconds, gels, first_fuel_minute):
    """'about 1 gel every 32 min', or '' when there are no gels."""
    if not gels:
        return ""
    if gels == 1:
        return "1 gel"
    start = first_fuel_minute or 0
    spacing = (duration_seconds / 60 - start) / gels
    if spacing <= 0:
        return ""
    return f"about 1 gel every {round(spacing)} min"


# ---------------------------------------------------------------------------
# Checking the form
# ---------------------------------------------------------------------------
def _number(text, name, low, high, whole=False, hint=""):
    """Parse a number within [low, high], or raise a friendly ValueError."""
    kind = "a whole number" if whole else "a number"
    try:
        value = int(text) if whole else float(text)
    except ValueError:
        raise ValueError(f"{name} must be {kind}{hint}.")
    if value < low or value > high:
        raise ValueError(f"{name} should be between {low:g} and {high:g}.")
    return value


def validate_fuel_entry(run, gels_text, gel_carbs_text, drink_carbs_text,
                        first_fuel_text, fluids_text, used_electrolytes,
                        gi_rating, product_text="", notes_text="",
                        change_text=""):
    """
    Check one fueling form for the run `run` (a run_logs row).

    Returns a dict ready for db.add_fueling_log (everything except the run
    id): carbs_per_hour_g, gels_taken, first_fuel_minute, fluids_oz,
    used_electrolytes, gi_rating, notes, carbs_per_gel_g, drink_carbs_g,
    product, change_note.

    Blank number boxes mean "none". Taking no fuel at all is allowed: it is
    useful to know that a run was water only. Raises ValueError with a
    friendly message if anything is wrong.
    """
    if gi_rating not in GI_LEVELS:
        raise ValueError("Choose how your stomach felt.")

    gels = _number(gels_text.strip() or "0", "Gels taken", 0, MAX_GELS,
                   whole=True)
    drink_carbs = _number(drink_carbs_text.strip() or "0",
                          "Carbs from sports drink", 0, MAX_DRINK_CARBS)

    gel_carbs = None
    if gels > 0:
        if gel_carbs_text.strip() == "":
            raise ValueError("Enter the grams of carbs in one gel (it's on "
                             "the label, usually 20-25).")
        gel_carbs = _number(gel_carbs_text, "Carbs per gel", 5, 100)

    fluids = None
    if fluids_text.strip() != "":
        fluids = _number(fluids_text, "Fluids", 0, MAX_FLUIDS_OZ)

    per_hour = carbs_per_hour(gels, gel_carbs, drink_carbs,
                              run["duration_seconds"])
    if per_hour > MAX_CARBS_PER_HOUR:
        raise ValueError(
            f"That works out to {per_hour:.0f} g of carbs per hour, which "
            "looks like a typo. Check the number of gels and the carbs per "
            "gel.")

    # The first-fuel time only makes sense if you took something.
    first_fuel = None
    if (gels > 0 or drink_carbs > 0) and first_fuel_text.strip() != "":
        run_minutes = int(run["duration_seconds"] // 60)
        first_fuel = _number(first_fuel_text, "First fuel", 0, run_minutes,
                             whole=True,
                             hint=" of minutes into the run")

    return {
        "carbs_per_hour_g": round(per_hour, 1),
        "gels_taken": gels,
        "first_fuel_minute": first_fuel,
        "fluids_oz": fluids,
        "used_electrolytes": bool(used_electrolytes),
        "gi_rating": gi_rating,
        "notes": notes_text.strip() or None,
        "carbs_per_gel_g": gel_carbs,
        "drink_carbs_g": drink_carbs,
        "product": product_text.strip() or None,
        "change_note": change_text.strip() or None,
    }


def preview_text(run, gels_text, gel_carbs_text, drink_carbs_text,
                 first_fuel_text):
    """
    Live summary shown while typing, e.g.
    '42 g carbs/hour - about 1 gel every 32 min'. Empty while the numbers
    are incomplete or invalid.
    """
    try:
        gels = int(gels_text.strip() or "0")
        drink = float(drink_carbs_text.strip() or "0")
        gel_carbs = float(gel_carbs_text.strip() or "0") if gels else 0
        first = int(first_fuel_text.strip()) if first_fuel_text.strip() else None
    except ValueError:
        return ""
    if gels < 0 or drink < 0 or gel_carbs < 0:
        return ""
    per_hour = carbs_per_hour(gels, gel_carbs, drink, run["duration_seconds"])
    text = f"{per_hour:.0f} g carbs/hour"
    interval = gel_interval_text(run["duration_seconds"], gels, first)
    return f"{text}  -  {interval}" if interval else text


# ---------------------------------------------------------------------------
# Showing logs
# ---------------------------------------------------------------------------
def summarize(fuel_logs):
    """
    Totals across all fueling logs:
      count, average carbs per hour (of logs that have one),
      gi = {'none': n, 'mild': n, 'severe': n}
    """
    gi = {key: 0 for key in GI_LEVELS}
    amounts = []
    for log in fuel_logs:
        gi[log["gi_rating"]] += 1
        if log["carbs_per_hour_g"] is not None:
            amounts.append(log["carbs_per_hour_g"])
    return {"count": len(fuel_logs),
            "avg_carbs": sum(amounts) / len(amounts) if amounts else None,
            "gi": gi}


def summary_text(fuel_logs):
    """'3 fueled runs  |  average 38 g/hour  |  stomach: 2 fine, 1 mild'."""
    s = summarize(fuel_logs)
    if s["count"] == 0:
        return "No fueling logged yet."
    parts = [f"{s['count']} fueled run{'s' if s['count'] != 1 else ''}"]
    if s["avg_carbs"] is not None:
        parts.append(f"average {s['avg_carbs']:.0f} g/hour")
    stomach = []
    for key, word in (("none", "fine"), ("mild", "mild"),
                      ("severe", "severe")):
        if s["gi"][key]:
            stomach.append(f"{s['gi'][key]} {word}")
    parts.append("stomach: " + ", ".join(stomach))
    return "   |   ".join(parts)


def fuel_description(log):
    """Short text for the history table: '3 gels, drink, electrolytes'."""
    parts = []
    gels = log["gels_taken"] or 0
    if gels:
        parts.append(f"{gels} gel{'s' if gels != 1 else ''}")
    if log["drink_carbs_g"]:
        parts.append(f"drink ({log['drink_carbs_g']:g} g)")
    if log["used_electrolytes"]:
        parts.append("electrolytes")
    return ", ".join(parts) if parts else "water only"


# ---------------------------------------------------------------------------
# Database functions
# ---------------------------------------------------------------------------
def fuel_log_for_run(run_log_id, db_path=db.DB_PATH):
    """The fueling log (joined row) for a run, or None."""
    for log in db.get_fueling_logs(db_path):
        if log["run_log_id"] == run_log_id:
            return log
    return None


def _get_run(run_log_id, db_path):
    for run in db.get_run_logs(db_path=db_path):
        if run["id"] == run_log_id:
            return run
    raise ValueError("That run no longer exists.")


def save_fuel_log(run_log_id, cleaned, db_path=db.DB_PATH):
    """
    Save a checked fueling form (from validate_fuel_entry) for a run:
    updates the run's fueling log if it has one, otherwise adds one.
    Returns the fueling log's id.
    """
    _get_run(run_log_id, db_path)                  # raises if it's gone
    existing = fuel_log_for_run(run_log_id, db_path)
    if existing is None:
        return db.add_fueling_log(run_log_id, db_path=db_path, **cleaned)
    db.update_fueling_log(existing["id"], db_path=db_path, **cleaned)
    return existing["id"]


def recompute_carbs_for_run(run_log_id, db_path=db.DB_PATH):
    """
    Recalculate carbs per hour after a run's time was edited, since the same
    gels over a different duration is a different rate. Does nothing if the
    run has no fueling log. Returns the new value, or None.
    """
    log = fuel_log_for_run(run_log_id, db_path)
    if log is None:
        return None
    if (log["gels_taken"] or 0) > 0 and not log["carbs_per_gel_g"]:
        return None                                # not enough to recompute
    value = round(carbs_per_hour(log["gels_taken"], log["carbs_per_gel_g"],
                                 log["drink_carbs_g"],
                                 log["run_duration_seconds"]), 1)
    db.update_fueling_log(log["id"], db_path=db_path, carbs_per_hour_g=value)
    return value
