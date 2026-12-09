"""
fitness.py - Race predictions and training paces (no GUI code in here).

Two well-known formulas are used:

1. RIEGEL race-time prediction
      T2 = T1 * (D2 / D1) ** 1.06
   Given a time T1 over distance D1, estimate the time T2 for distance D2.
   The 1.06 exponent reflects that you slow down a little as races get longer.

2. DANIELS / GILBERT "VDOT" (from Jack Daniels' Running Formula)
   VDOT is a single "fitness score" worked out from any race result. Two
   equations do the work (t = minutes, v = meters per minute):
      oxygen cost of running at speed v:   VO2  = -4.60 + 0.182258*v + 0.000104*v^2
      fraction of max VO2 you can hold
      for t minutes:                       %max = 0.8 + 0.1894393*e^(-0.012778*t)
                                                      + 0.2989558*e^(-0.1932605*t)
      VDOT = VO2 / %max
   Once you have a VDOT you can run the maths backwards to get the pace for
   each kind of training run (easy, tempo, intervals...).

Units used everywhere (same as db.py):
   times in SECONDS, distances in MILES, paces in SECONDS PER MILE.
"""

import math

MILE_METERS = 1609.344

# Standard race distances in miles. Order here = order in the drop-down menu.
DISTANCES = {
    "Mile": 1.0,
    "5K": 5000 / MILE_METERS,
    "10K": 10000 / MILE_METERS,
    "15K": 15000 / MILE_METERS,
    "10 Miles": 10.0,
    "Half Marathon": 21097.5 / MILE_METERS,
    "Marathon": 42195 / MILE_METERS,
    "50K": 50000 / MILE_METERS,
    "50 Miles": 50.0,
}

HALF_MARATHON_MILES = DISTANCES["Half Marathon"]

# Results shorter than this (about a 5K) are not used to estimate fitness for
# a half marathon, because a mile time says little about endurance.
MIN_MILES_FOR_FITNESS = 3.0

# How hard each training type is, as a fraction of VDOT (i.e. of max VO2).
INTENSITY = {
    "easy": 0.70,        # middle of the easy range
    "easy_slow": 0.66,   # slow end of the easy range
    "easy_fast": 0.74,   # fast end of the easy range
    "tempo": 0.88,       # "threshold": comfortably hard, ~1 hour race effort
    "interval": 0.98,    # roughly 3-5 minute hard repeats
}


# ---------------------------------------------------------------------------
# Reading and showing times
# ---------------------------------------------------------------------------
def parse_time(text):
    """
    Turn text like "1:23:45", "19:57" or "19:57.4" into whole seconds.
    Raises ValueError with a friendly message if it can't be understood.
    """
    message = "Enter time as H:MM:SS (like 2:05:30) or MM:SS (like 24:15)."
    parts = text.strip().split(":")
    if len(parts) not in (2, 3):
        raise ValueError(message)
    try:
        numbers = [float(p) for p in parts]
    except ValueError:
        raise ValueError(message)
    if any(n < 0 for n in numbers):
        raise ValueError(message)

    if len(numbers) == 3:
        hours, minutes, seconds = numbers
        if minutes >= 60:
            raise ValueError("Minutes must be under 60 when hours are given.")
    else:
        hours = 0
        minutes, seconds = numbers
    if seconds >= 60:
        raise ValueError("Seconds must be under 60.")

    total = int(round(hours * 3600 + minutes * 60 + seconds))
    if total <= 0:
        raise ValueError("Time must be greater than zero.")
    return total


def format_time(total_seconds):
    """7200 -> '2:00:00'; 1197 -> '19:57' (hours are dropped under an hour)."""
    total_seconds = int(round(total_seconds))
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes}:{seconds:02d}"


def format_pace(seconds_per_mile):
    """549 -> '9:09' (minutes:seconds per mile)."""
    total = int(round(seconds_per_mile))
    minutes, seconds = divmod(total, 60)
    return f"{minutes}:{seconds:02d}"


def pace_from_result(time_seconds, miles):
    """Average pace in seconds per mile for a given time and distance."""
    return time_seconds / miles


def validate_result(time_seconds, miles):
    """
    Catch typos like a 5K entered as 2:00:00. Raises ValueError if the average
    pace is faster than 3:00/mile or slower than 25:00/mile.
    """
    pace = pace_from_result(time_seconds, miles)
    if pace < 180:
        raise ValueError(
            f"That works out to {format_pace(pace)} per mile, which is faster "
            "than world-record pace. Check the time and distance.")
    if pace > 1500:
        raise ValueError(
            f"That works out to {format_pace(pace)} per mile, which looks too "
            "slow. Check the time and distance.")


# ---------------------------------------------------------------------------
# Riegel
# ---------------------------------------------------------------------------
RIEGEL_EXPONENT = 1.06          # how fast you slow down as a race gets longer
ULTRA_EXPONENT = 1.15           # steeper, used for the part beyond a marathon


def riegel_predict(time_seconds, from_miles, to_miles,
                   exponent=RIEGEL_EXPONENT):
    """Predict the time (seconds) for to_miles from a result at from_miles."""
    return time_seconds * (to_miles / from_miles) ** exponent


# ---------------------------------------------------------------------------
# VDOT
# ---------------------------------------------------------------------------
def _oxygen_cost(velocity):
    """VO2 needed to run at `velocity` meters per minute."""
    return -4.60 + 0.182258 * velocity + 0.000104 * velocity ** 2


def _fraction_of_max(minutes):
    """Fraction of max VO2 a runner can sustain for `minutes` minutes."""
    return (0.8
            + 0.1894393 * math.exp(-0.012778 * minutes)
            + 0.2989558 * math.exp(-0.1932605 * minutes))


# Public names for the two equations, so the "What is VDOT?" page can show the
# working without reaching for underscore (private) names.
oxygen_cost = _oxygen_cost
fraction_of_max = _fraction_of_max


def vdot_steps(time_seconds, miles):
    """
    The working behind vdot_from_performance(), one step at a time, for the
    explainer page: {"minutes", "meters", "velocity" (meters per minute),
    "pace" (seconds per mile), "vo2", "fraction", "vdot"}.
    """
    minutes = time_seconds / 60
    meters = miles * MILE_METERS
    velocity = meters / minutes
    vo2 = _oxygen_cost(velocity)
    fraction = _fraction_of_max(minutes)
    return {"minutes": minutes, "meters": meters, "velocity": velocity,
            "pace": time_seconds / miles, "vo2": vo2, "fraction": fraction,
            "vdot": vo2 / fraction}


def vdot_from_performance(time_seconds, miles):
    """Fitness score (VDOT) implied by running `miles` in `time_seconds`."""
    minutes = time_seconds / 60
    velocity = (miles * MILE_METERS) / minutes
    return _oxygen_cost(velocity) / _fraction_of_max(minutes)


def time_from_vdot(vdot, miles):
    """
    The race time (seconds) a runner with this VDOT would run for `miles`.
    The formulas only go one way (time -> VDOT), so we search for the time
    that gives back our VDOT. This is "bisection": keep halving a range
    that must contain the answer. A slower time always gives a lower VDOT,
    which is what makes this method work.
    """
    low, high = 30.0, miles * 3600.0     # 30 seconds up to 1 hour per mile
    for _ in range(100):
        middle = (low + high) / 2
        if vdot_from_performance(middle, miles) > vdot:
            low = middle     # too fast for this VDOT -> answer is slower
        else:
            high = middle
    return (low + high) / 2


def pace_at_intensity(vdot, fraction):
    """
    Pace (seconds per mile) when running at `fraction` of max VO2.
    Solves the oxygen-cost equation for speed using the quadratic formula.
    """
    target_vo2 = vdot * fraction
    a, b, c = 0.000104, 0.182258, -(4.60 + target_vo2)
    velocity = (-b + math.sqrt(b * b - 4 * a * c)) / (2 * a)   # meters/minute
    return MILE_METERS / velocity * 60


def vdot_at_intensity(pace, fraction):
    """
    The fitness score (VDOT) that would make running at `pace` (seconds per
    mile) feel like `fraction` of max effort. The reverse of
    pace_at_intensity(): a 7:50 tempo run at 0.88 implies a higher VDOT than
    an 8:30 one.
    """
    velocity = MILE_METERS / pace * 60            # meters per minute
    return _oxygen_cost(velocity) / fraction


def training_paces(vdot):
    """Training paces (seconds per mile) for a given VDOT."""
    paces = {name: pace_at_intensity(vdot, fraction)
             for name, fraction in INTENSITY.items()}
    paces["marathon"] = time_from_vdot(vdot, DISTANCES["Marathon"]) \
        / DISTANCES["Marathon"]
    paces["half_marathon"] = time_from_vdot(vdot, HALF_MARATHON_MILES) \
        / HALF_MARATHON_MILES
    return paces


# ---------------------------------------------------------------------------
# Putting it together for the Best Times screen
# ---------------------------------------------------------------------------
def best_fitness_source(results):
    """
    Choose which result to base fitness on: the one with the HIGHEST VDOT,
    among results of about a 5K or longer. (If only shorter results exist,
    use those.) Returns (vdot, result) or (None, None) if there are none.

    Using the highest VDOT means a new, faster result automatically raises
    your fitness estimate, which is what triggers an automatic plan change.

    Stand-in results marked "adjusted" (see run_estimate.py) carry fitness
    blended with recent tempo runs. The newest one is used instead, unless a
    real result is dated after it (a new race always takes over).
    """
    adjusted = [r for r in results if r.get("adjusted")]
    real = [r for r in results if not r.get("adjusted")]
    if adjusted:
        newest = max(adjusted, key=lambda r: r["date"])
        if not any(r["date"] > newest["date"] for r in real):
            return (vdot_from_performance(newest["time_seconds"],
                                          newest["distance_miles"]), newest)
    results = real
    eligible = [r for r in results
                if r["distance_miles"] >= MIN_MILES_FOR_FITNESS] or list(results)
    best_vdot, best_result = None, None
    for result in eligible:
        value = vdot_from_performance(result["time_seconds"],
                                      result["distance_miles"])
        if best_vdot is None or value > best_vdot:
            best_vdot, best_result = value, result
    return best_vdot, best_result


def predict_time(time_seconds, from_miles, to_miles):
    """
    Predict a race time at another distance. Up to a marathon this is Riegel.
    Beyond a marathon runners slow down faster than Riegel says, so the
    marathon prediction is stretched with a steeper exponent (1.15).
    """
    marathon = DISTANCES["Marathon"]
    if to_miles <= marathon:
        return riegel_predict(time_seconds, from_miles, to_miles)
    base = riegel_predict(time_seconds, from_miles, marathon)
    return base * (to_miles / marathon) ** ULTRA_EXPONENT


def fitness_summary(results, goal_seconds, race_miles=None):
    """
    Everything the Best Times screen (and later the plan) needs, as a dict.
    `results` are rows from db.get_best_times(); `goal_seconds` is the goal
    time for the race distance `race_miles` (default: a half marathon). The
    goal can be None when you haven't set one.

    predicted_seconds / predicted_pace are for `race_miles`; the older
    predicted_half_* keys always describe a half marathon.
    """
    miles = race_miles or HALF_MARATHON_MILES
    goal_pace = goal_seconds / miles if goal_seconds else None
    summary = {"has_data": False, "goal_seconds": goal_seconds,
               "goal_pace": goal_pace, "race_miles": miles}

    vdot, source = best_fitness_source(results)
    if vdot is None:
        return summary

    predicted = predict_time(source["time_seconds"],
                             source["distance_miles"], miles)
    half = riegel_predict(source["time_seconds"], source["distance_miles"],
                          HALF_MARATHON_MILES)
    summary.update({
        "has_data": True,
        "vdot": vdot,
        "source": source,
        "predicted_seconds": predicted,
        "predicted_pace": predicted / miles,
        "predicted_half_seconds": half,
        "predicted_half_pace": half / HALF_MARATHON_MILES,
        # Positive = predicted slower than goal (still work to do).
        "gap_seconds": (predicted - goal_seconds) if goal_seconds else None,
        "paces": training_paces(vdot),
    })
    return summary
