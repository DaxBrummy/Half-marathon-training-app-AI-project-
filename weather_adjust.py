"""
weather_adjust.py - How much the temperature slowed a run (no web code).

The idea: if you run hard on a hot or cold day, your pace is slower
than your fitness could have produced in ideal conditions (a cool morning,
or a treadmill). When you give a run's temperature, the app asks "how fast
would this have been in ideal conditions?" and uses THAT pace for your
fitness score, your tempo-run evidence, and the easy-pace check, so bad
weather doesn't make you look less fit and doesn't trigger plan changes.
Your logged time and pace are never changed; the adjustment is only used
when fitness is worked out.

How big is the effect?  Published studies of large marathon fields (for
example El Helou et al. 2012, PLoS ONE, 1.8 million finishers; Ely et al.
2007) found speed falls steadily as it gets hotter, much faster than it falls
in the cold. Pace-adjustment tables used by coaches agree closely: about 8%
slower at 80 F, 12% at 85 F, and up to 20% in extreme heat. The table below
(HEAT_POINTS) follows those numbers, rounded to the cautious side so the app
never gives you more credit than the evidence supports.

NO ADJUSTMENT FROM 50 F TO 75 F. Your treadmill sits at about 75 F indoors,
so every run between 50 F and 75 F (indoors, or a mild day outside) is taken
at face value. Above 75 F the adjustment climbs from zero (so there is no
sudden jump at 76 F) to the table's 8% at 80 F and follows the table from
there. Below 50 F it climbs from zero the same way, but much more gently:
cold costs far less than heat (about 0.5% at 30 F, 1.5% at 20 F, at most 3%).

What this does NOT include: humidity, sun, wind, hills or altitude. Humid
days are really harder than the temperature alone says (dew point matters
as much as heat), so on a muggy day the adjustment below is a minimum.

Units: temperatures in degrees Fahrenheit; a "slowdown" is a fraction
(0.05 means 5% slower than ideal); time in seconds, pace in sec per mile.
"""

# From IDEAL_LOW_F to IDEAL_HIGH_F (inclusive) no adjustment is made. 75 F is
# about how warm it is indoors on the treadmill.
IDEAL_LOW_F = 50
IDEAL_HIGH_F = 75

# (temperature F, slowdown as a fraction), joined by straight lines.
HEAT_POINTS = [(75, 0.0), (80, 0.08), (85, 0.115), (90, 0.155), (95, 0.20)]
COLD_POINTS = [(50, 0.0), (30, 0.005), (20, 0.015), (10, 0.025), (0, 0.03)]
MAX_SLOWDOWN = 0.20  # never excuse more than 20% (hot) ...
MAX_COLD_SLOWDOWN = 0.03  # ... or more than 3% (cold)

MIN_TEMP_F, MAX_TEMP_F = -20, 120  # anything outside is a typo
NOTICEABLE = 0.01  # below 1% the app doesn't mention an adjustment
HOT_FOR_HEART_RATE_F = 65  # heat itself raises heart rate from here up


def _line(points, temp_f):
    """Straight-line interpolation through (temperature, value) points.
    Beyond either end the end value is held."""
    points = sorted(points)
    if temp_f <= points[0][0]:
        return points[0][1]
    if temp_f >= points[-1][0]:
        return points[-1][1]
    for (t1, v1), (t2, v2) in zip(points, points[1:]):
        if t1 <= temp_f <= t2:
            return v1 + (v2 - v1) * (temp_f - t1) / (t2 - t1)


def slowdown(temp_f):
    """
    How much slower than ideal conditions a run at `temp_f` degrees F is
    expected to be, as a fraction (0.0 from IDEAL_LOW_F to IDEAL_HIGH_F, or
    when no temperature was given). Never negative.
    """
    if temp_f is None:
        return 0.0
    if temp_f > IDEAL_HIGH_F:
        return min(MAX_SLOWDOWN, _line(HEAT_POINTS, temp_f))
    if temp_f < IDEAL_LOW_F:
        return min(MAX_COLD_SLOWDOWN, _line(COLD_POINTS, temp_f))
    return 0.0


def adjust_seconds(seconds, temp_f):
    """The time the same effort would have taken in ideal conditions
    (never longer than the real time)."""
    return seconds / (1.0 + slowdown(temp_f))


def adjust_pace(pace_secs, temp_f):
    """Same as adjust_seconds, for a pace in seconds per mile."""
    return pace_secs / (1.0 + slowdown(temp_f))


def is_adjusted(temp_f):
    """True when the temperature changes the numbers enough to mention."""
    return slowdown(temp_f) >= NOTICEABLE


def is_hot(temp_f):
    """True when heat alone would raise heart rate (used to skip those runs
    when looking for a fatigue sign in heart rate)."""
    return temp_f is not None and temp_f >= HOT_FOR_HEART_RATE_F


def parse_temperature(text):
    """
    Turn typed text ('88', '88 F', '88°') into degrees F, or None if blank.
    Raises ValueError with a friendly message for anything else.
    """
    cleaned = (text or "").strip().replace("°", "").rstrip("fF").strip()
    if cleaned == "":
        return None
    try:
        value = float(cleaned)
    except ValueError:
        raise ValueError(
            "Temperature should be a number of degrees "
            "Fahrenheit, like 88 (or leave it blank)."
        ) from None
    if not MIN_TEMP_F <= value <= MAX_TEMP_F:
        raise ValueError(
            f"Temperature should be between {MIN_TEMP_F} and " f"{MAX_TEMP_F} F."
        )
    return value


def temp_text(temp_f):
    """'88 F' (or '' when no temperature)."""
    if temp_f is None:
        return ""
    return f"{temp_f:g} F"


def weather_word(temp_f):
    """'hot', 'cold' or '' (nothing is adjusted from 50 F to 75 F, or when
    the temperature is unknown)."""
    if temp_f is None:
        return ""
    return "hot" if temp_f > IDEAL_HIGH_F else "cold" if temp_f < IDEAL_LOW_F else ""


def effect_text(temp_f):
    """
    A short note for screens, such as 'about 8% slower than ideal
    conditions at 80 F', or '' when the temperature makes no real difference.
    """
    if not is_adjusted(temp_f):
        return ""
    return (
        f"about {slowdown(temp_f) * 100:.0f}% slower than ideal "
        f"conditions at {temp_text(temp_f)}"
    )
