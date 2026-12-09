"""
plan_generator.py - Builds the week-by-week training plan (no GUI, no database).

Give it your race date, plan start date, fitness (VDOT) and goal time, and it
returns a list of weeks, each holding seven days of workouts. Nothing is saved
here: plan_store.py stores the plan in the database.

HOW THE PLAN IS BUILT (the short version)
  1. PHASES. The weeks are split into: recovery (3) -> base -> build -> peak (2)
     -> taper (2). Base and build share the remaining weeks equally. For a
     23-week plan that is 3 / 8 / 8 / 2 / 2.
  2. WEEKLY MILEAGE. Starts at `start_miles` and grows by a steady percentage
     (never more than 10%) each "loading" week so it reaches `peak_miles` in
     the first peak week. Every 4th week (4, 8, 12, 16) is a CUTBACK week at
     80% of the week before, which gives your body a chance to absorb the
     training. The week after a cutback picks up where the loading weeks left
     off. Peak week 2 is 95% of peak, taper week 1 is 70%. If the timeline
     is too short to reach `peak_miles` without ramping faster than 10% a
     week, the plan simply peaks lower rather than ramp unsafely.
  3. LONG RUN. A share of weekly mileage, capped (default 12 miles). It peaks
     in the first peak week, 3 weeks before race day.
  4. QUALITY SESSIONS (the hard workouts):
        weeks 1-7   none (rebuilding after the marathon, then base)
        weeks 8-11  one tempo run a week
        build/peak  a tempo run plus intervals; on three build weeks the
                    intervals become DOWNHILL REPEATS to prepare your quads
                    for the net-downhill Salt Lake City course
        taper       one lighter tempo run
     The size of each hard session is tied to weekly mileage (tempo about 10%
     of the week, intervals about 8%, and a tempo block never exceeds 40
     minutes), a widely used guideline that keeps hard work in proportion.
  5. DAY LAYOUT. Hard days are never back to back, never the day before the
     long run, and the day after the long run is a rest day. Remaining easy
     runs share whatever mileage is left. Non-running days are filled with
     strength, cross-training or rest.
  6. WEEKLY SETUP. Each week can have its own long run day and number of
     run days (week_overrides). If neighbouring weeks use different long run
     days, a hard session that would sit next to another hard day across the
     weekend is swapped for an easy run of the same distance.
  7. RACE WEEK. A short custom week: easy runs, a very short tempo, a rest
     day, a shakeout the day before, then the race.

Units (same as the rest of the app): miles, seconds, seconds per mile.
Weekdays are numbers: 0 = Monday ... 6 = Sunday.
"""

import math
from datetime import date, timedelta

import fitness
import pace_progress

# ---------------------------------------------------------------------------
# Settings you can change
# ---------------------------------------------------------------------------
START_MILES = 12.0          # weekly miles in week 1
PEAK_MILES = 38.0           # weekly miles in the first peak week
LONG_RUN_CAP = 12.0         # longest long run, in miles
DEFAULT_LONG_DAY = 5        # Saturday
MIN_WEEKS = 10              # shortest plan the generator will build
MAX_WEEKLY_GROWTH = 1.10    # never ramp mileage faster than 10% per loading week
CUTBACK_FACTOR = 0.80
CUTBACK_EVERY = 4

# Long run as a share of the week's miles, by phase.
LONG_RUN_SHARE = {"recovery": 0.38, "base": 0.35, "build": 0.33,
                  "maintain": 0.33}

# Workout types that count as running (they have miles).
RUN_TYPES = ("easy", "long", "tempo", "intervals", "race")
HARD_TYPES = ("tempo", "intervals", "long", "race")

WEEKDAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
RACE_DISTANCE_MILES = 13.1
MAX_TEMPO_MINUTES = 40      # longest continuous tempo block


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def round_half(value):
    """Round to the nearest half mile: 4.3 -> 4.5, 4.2 -> 4.0."""
    return round(value * 2) / 2


def _to_date(value):
    """Accept either a date or an ISO string like '2026-11-16'."""
    if isinstance(value, date):
        return value
    return date.fromisoformat(value)


def _pace(seconds_per_mile):
    return fitness.format_pace(seconds_per_mile)


# ---------------------------------------------------------------------------
# Phases
# ---------------------------------------------------------------------------
def phase_starts(total_weeks, taper=2):
    """First week number of each phase, e.g. {'recovery': 1, 'base': 4, ...}."""
    recovery, peak = 3, 2
    remaining = total_weeks - recovery - peak - taper
    base = remaining // 2
    build = remaining - base
    return {
        "recovery": 1,
        "base": recovery + 1,
        "build": recovery + base + 1,
        "peak": recovery + base + build + 1,
        "taper": recovery + base + build + peak + 1,
    }


def phase_for_week(week, total_weeks, taper=2):
    starts = phase_starts(total_weeks, taper)
    current = "recovery"
    for name in ("recovery", "base", "build", "peak", "taper"):
        if week >= starts[name]:
            current = name
    return current


def is_cutback_week(week, phase):
    """Every 4th week is a cutback, but never in the peak or taper."""
    return phase in ("recovery", "base", "build") and week % CUTBACK_EVERY == 0


# ---------------------------------------------------------------------------
# Weekly mileage
# ---------------------------------------------------------------------------
# Taper week sizes as a share of peak, by taper length (race week is the
# last taper week and is built day by day, so it isn't listed).
TAPER_SHARES = {2: [0.70], 3: [0.80, 0.60]}
TAPER_LONG_SHARES = {2: [0.65], 3: [0.75, 0.50]}


def weekly_mileage_targets(total_weeks, start_miles, peak_miles, taper=2):
    """
    Planned miles for each week as a list (index 0 = week 1). The last entry
    (race week) is None, because race week is built day by day instead.
    """
    starts = phase_starts(total_weeks, taper)
    phases = [phase_for_week(w, total_weeks, taper)
              for w in range(1, total_weeks + 1)]
    peak_week = starts["peak"]

    # "Loading" weeks are the ones that build volume (everything up to the
    # first peak week except the cutbacks).
    loading = [w for w in range(1, peak_week + 1)
               if not is_cutback_week(w, phases[w - 1])]
    steps = len(loading) - 1
    growth = (peak_miles / start_miles) ** (1 / steps) if steps else 1.0
    growth = min(growth, MAX_WEEKLY_GROWTH)

    targets = {}
    for index, week in enumerate(loading):
        targets[week] = round_half(start_miles * growth ** index)
    for week in range(1, peak_week + 1):
        if week not in targets:                       # a cutback week
            targets[week] = round_half(CUTBACK_FACTOR * targets[week - 1])

    # Remaining peak weeks, then the taper.
    for week in range(peak_week + 1, starts["taper"]):
        targets[week] = round_half(0.95 * targets[peak_week])
    for offset, share in enumerate(TAPER_SHARES[taper]):
        targets[starts["taper"] + offset] = round_half(
            share * targets[peak_week])

    result = [targets.get(w) for w in range(1, total_weeks + 1)]
    result[-1] = None            # race week is filled in later
    return result


def long_run_miles(week, phase, total_weeks, weekly_miles, cap, taper=2,
                   share_cap=0.35):
    """Distance of the long run for a normal (non-race) week."""
    starts = phase_starts(total_weeks, taper)
    if phase == "peak":
        target = cap if week == starts["peak"] else cap - 2.0
    elif phase == "taper":
        shares = TAPER_LONG_SHARES[taper]
        index = min(week - starts["taper"], len(shares) - 1)
        target = round_half(cap * shares[index])
    else:
        share = LONG_RUN_SHARE[phase]
        return max(3.0, min(cap, round_half(weekly_miles * share)))
    # Peak and taper weeks aim for the targets above, but never more than 35%
    # of that week's miles (matters only if a short timeline kept the weekly
    # mileage lower than planned).
    return max(3.0, min(target, round_half(weekly_miles * share_cap)))


# ---------------------------------------------------------------------------
# Weekly layout: which day gets which kind of workout
# ---------------------------------------------------------------------------
def layout_week(run_days, long_day):
    """
    Decide the role of each weekday. Returns {weekday_number: role}.

    Roles: long, quality1, quality2, easy, strength, cross, rest.

    The pattern is built from the long run day, counting days after it:
        +1 is always a rest day (recovery after the long run)
        quality sessions sit 2 days after the long run and later in the week,
        never next to each other, and the day before the long run is easy.
    Because it is built this way, you can pick any long run day and
    the rest of the week falls into place around it.

    All three patterns keep the hard sessions in the SAME places (+2 and +4
    days after the long run). That matters when a week switches from 4 to 5
    run days: the hard days still never end up side by side across the
    boundary between two weeks.
    """
    if run_days not in (4, 5, 6):
        raise ValueError("run_days must be 4, 5 or 6.")
    if not 0 <= long_day <= 6:
        raise ValueError("long_day must be 0 (Monday) to 6 (Sunday).")

    patterns = {
        6: {0: "long", 1: "rest", 2: "quality1", 3: "easy",
            4: "quality2", 5: "easy", 6: "easy"},
        5: {0: "long", 1: "rest", 2: "quality1", 3: "easy",
            4: "quality2", 5: "strength", 6: "easy"},
        4: {0: "long", 1: "rest", 2: "quality1", 3: "cross",
            4: "quality2", 5: "strength", 6: "easy"},
    }[run_days]
    return {(long_day + offset) % 7: role for offset, role in patterns.items()}


def quality_kinds(week, phase, total_weeks, taper=2):
    """
    Which hard sessions this week gets, in order: [] / ['tempo'] /
    ['tempo', 'intervals'] (intervals may become downhill repeats later).
    """
    starts = phase_starts(total_weeks, taper)
    if phase == "recovery":
        return []
    if phase == "base":
        # First 4 base weeks stay easy; tempo starts once base is established.
        return ["tempo"] if week - starts["base"] >= 4 else []
    if phase in ("build", "peak"):
        return ["tempo", "intervals"]
    return ["tempo"]                       # taper


# ---------------------------------------------------------------------------
# Building individual workouts
# ---------------------------------------------------------------------------
def _tempo_session(weekly_miles, scale, paces, phase):
    """Warm-up + tempo block + cool-down. Returns (total_miles, workout dict)."""
    fraction = 0.08 if phase == "taper" else 0.10
    pace = paces["tempo"]
    # Never longer than MAX_TEMPO_MINUTES at tempo pace, however high the mileage.
    # (rounded DOWN to a half mile, so the cap is never exceeded)
    time_cap = math.floor(MAX_TEMPO_MINUTES * 60 / pace * 2) / 2
    tempo_miles = max(1.0, min(5.0, time_cap,
                               round_half(fraction * weekly_miles * scale)))
    total = tempo_miles + 2.0
    return total, {
        "workout_type": "tempo",
        "target_pace_secs": int(round(pace)),
        "description": (f"Tempo: 1 mi easy, {tempo_miles:g} mi at tempo pace "
                        f"({_pace(pace)}/mi, comfortably hard), 1 mi easy."),
    }


def _rep_lengths(week, phase, total_weeks, taper=2):
    """(repeat length, jog recovery length) in meters; reps get longer."""
    if phase == "maintain":
        return 800, 400
    if phase == "build":
        index = week - phase_starts(total_weeks, taper)["build"]
        if index < 3:
            return 400, 200
        if index < 6:
            return 800, 400
    return 1000, 400


def _is_downhill_week(week, phase, total_weeks, taper=2):
    """Three build weeks swap intervals for downhill repeats."""
    if phase != "build":
        return False
    return week - phase_starts(total_weeks, taper)["build"] in (3, 5, 7)


def _interval_session(weekly_miles, scale, paces, week, phase, total_weeks,
                      taper=2, downhill=True):
    hard_miles = max(1.5, min(5.0, round_half(0.08 * weekly_miles * scale)))

    if downhill and _is_downhill_week(week, phase, total_weeks, taper):
        reps = max(4, min(8, round(hard_miles / 0.5)))
        total = 2.0 + reps * 0.5
        return total, {
            "workout_type": "intervals",
            "target_pace_secs": None,
            "description": (f"Downhill repeats: 1 mi easy, {reps} x 60-90 sec "
                            "on a gentle downhill (relaxed, quick, light "
                            "feet), easy jog back up, 1 mi easy. Builds "
                            "quad strength for the downhill race course."),
        }

    rep_m, rec_m = _rep_lengths(week, phase, total_weeks, taper)
    reps = max(3, min(12, round(hard_miles / (rep_m / fitness.MILE_METERS))))
    total = round_half(2.0 + reps * (rep_m + rec_m) / fitness.MILE_METERS)
    pace = paces["interval"]
    return total, {
        "workout_type": "intervals",
        "target_pace_secs": int(round(pace)),
        "description": (f"Intervals: 1 mi easy, {reps} x {rep_m} m at interval "
                        f"pace ({_pace(pace)}/mi) with {rec_m} m easy jog "
                        "between, 1 mi easy."),
    }


def _easy_workout(miles, paces):
    return {"workout_type": "easy", "distance_miles": miles,
            "target_pace_secs": int(round(paces["easy"])),
            "description": (f"Easy run, conversational pace "
                            f"({_pace(paces['easy_fast'])}-"
                            f"{_pace(paces['easy_slow'])}/mi).")}


def _long_workout(miles, paces):
    minutes = miles * paces["easy"] / 60
    note = ""
    if minutes >= 75:
        note = (f" About {minutes:.0f} min: practice your race-day fueling "
                "on this run.")
    return {"workout_type": "long", "distance_miles": miles,
            "target_pace_secs": int(round(paces["easy"])),
            "description": ("Long run, steady and relaxed "
                            f"({_pace(paces['easy_fast'])}-"
                            f"{_pace(paces['easy_slow'])}/mi)." + note)}


def _non_run_workout(kind):
    descriptions = {
        "strength": "Strength: 25-30 min of glutes, hips, core and "
                    "single-leg work.",
        "cross": "Cross-training: 30-45 min easy bike, swim or elliptical.",
        "rest": "Rest day.",
    }
    return {"workout_type": kind, "distance_miles": None,
            "target_pace_secs": None, "description": descriptions[kind]}


def _split_miles(total, parts):
    """
    Split `total` miles (a multiple of 0.5) into `parts` pieces that are
    multiples of 0.5 and add up exactly. Any leftover half miles go to the
    earlier days, e.g. split_miles(7.0, 3) -> [2.5, 2.5, 2.0].
    """
    units = int(round(total * 2))
    base, extra = divmod(units, parts)
    return [(base + (1 if i < extra else 0)) / 2 for i in range(parts)]


def _choose_sessions(weekly_miles, long_miles, kinds, easy_slots, builder):
    """
    Find a workable mix of hard sessions and easy runs for the week.

    First try the full set of hard sessions at full size. If the easy runs
    would be too short (or longer than the long run), shrink the hard
    sessions, then drop the second one, then drop them all. This only
    matters for very low mileage weeks, but it keeps every week valid.

    `builder(kind, scale)` returns (total_miles, workout_dict) for a session.
    Returns (hard_sessions, easy_miles_list) where hard_sessions is a list of
    (kind, total_miles, workout_dict); kinds that were dropped become easy.
    """
    for minimum in (2.0, 1.5, 1.0):
        for use_kinds in (kinds, kinds[:1], []):
            for scale in (1.0, 0.75, 0.5):
                sessions = []
                for kind in use_kinds:
                    total, workout = builder(kind, scale)
                    sessions.append((kind, total, workout))
                easy_count = easy_slots + (len(kinds) - len(use_kinds))
                easy_total = weekly_miles - long_miles - sum(
                    s[1] for s in sessions)
                if easy_count == 0:
                    if abs(easy_total) > 1e-9:
                        continue
                    return sessions, []
                easy = _split_miles(easy_total, easy_count) \
                    if easy_total > 0 else []
                if not easy:
                    continue
                longest_other = max([max(easy)] + [s[1] for s in sessions])
                if min(easy) >= minimum and longest_other <= long_miles:
                    return sessions, easy
    raise ValueError(
        f"Can't fit a valid week into {weekly_miles} miles with a "
        f"{long_miles}-mile long run. Try a higher long_run_cap or "
        "fewer run days.")


def _build_normal_week(week, phase, total_weeks, weekly_miles, long_miles,
                       run_days, long_day, week_start, paces, taper=2,
                       downhill=True, kinds=None):
    """Return the list of 7 workouts for a regular (non-race) week."""
    roles = layout_week(run_days, long_day)
    if kinds is None:
        kinds = quality_kinds(week, phase, total_weeks, taper)

    # Map the quality roles onto the kinds this week actually has.
    quality_roles = [d for d, r in sorted(roles.items(),
                     key=lambda item: (item[0] - long_day) % 7)
                     if r.startswith("quality")]
    easy_days = [d for d, r in roles.items() if r == "easy"]
    easy_slots = len(easy_days) + len(quality_roles) - len(kinds)
    extra_easy_days = quality_roles[len(kinds):]     # unused quality slots

    def builder(kind, scale):
        if kind == "tempo":
            return _tempo_session(weekly_miles, scale, paces, phase)
        return _interval_session(weekly_miles, scale, paces, week, phase,
                                 total_weeks, taper, downhill)

    sessions, easy_miles = _choose_sessions(
        weekly_miles, long_miles, kinds, easy_slots, builder)

    # Hand out the days. Sessions that were dropped become easy days.
    by_day = {}
    kept_days = quality_roles[:len(sessions)]
    for day, (kind, total, workout) in zip(kept_days, sessions):
        workout = dict(workout, distance_miles=total)
        by_day[day] = workout
    dropped_days = quality_roles[len(sessions):]
    all_easy_days = sorted(set(easy_days + dropped_days),
                           key=lambda d: (d - long_day) % 7)
    for day, miles in zip(all_easy_days, easy_miles):
        by_day[day] = _easy_workout(miles, paces)

    for day, role in roles.items():
        if role == "long":
            by_day[day] = _long_workout(long_miles, paces)
        elif role in ("strength", "cross", "rest"):
            by_day[day] = _non_run_workout(role)

    return _in_date_order(by_day, week_start)


def _in_date_order(by_day, week_start):
    """Turn {weekday: workout} into a Monday-to-Sunday list with dates."""
    workouts = []
    for day in range(7):
        workout = dict(by_day[day])
        workout["date"] = (week_start + timedelta(days=day)).isoformat()
        workouts.append(workout)
    return workouts


def _race_workout(race_miles, race_pace, goal_seconds, downhill, label):
    """The race itself as a workout dict."""
    miles = round(race_miles, 1)
    if goal_seconds:
        goal_text = (f"Goal {fitness.format_time(goal_seconds)} "
                     f"({_pace(race_pace)}/mi).")
    else:
        goal_text = (f"Target about {_pace(race_pace)}/mi, based on your "
                     "current fitness.")
    ending = ", and enjoy the downhill." if downhill else "."
    return {
        "workout_type": "race", "distance_miles": miles,
        "target_pace_secs": int(round(race_pace)),
        "description": (f"{label} {goal_text} Start conservatively, follow "
                        f"your fueling plan{ending}"),
    }


def _build_race_week(week_start, race_date, paces, goal_seconds,
                     race_miles=None, race_pace=None, downhill=True,
                     easy_miles=(3.0, 3.0, 2.0)):
    """Race week: easy and short, then the race itself."""
    race_day = race_date.weekday()
    race_miles = race_miles or RACE_DISTANCE_MILES
    if race_pace is None:
        race_pace = goal_seconds / fitness.HALF_MARATHON_MILES
    first, second, shake = easy_miles

    def easy(miles, note):
        workout = _easy_workout(miles, paces)
        workout["description"] += " " + note
        return workout

    tempo_miles = 1.5
    tempo = {
        "workout_type": "tempo", "distance_miles": tempo_miles + 2.0,
        "target_pace_secs": int(round(paces["tempo"])),
        "description": (f"Short tempo to stay sharp: 1 mi easy, "
                        f"{tempo_miles:g} mi at tempo pace "
                        f"({_pace(paces['tempo'])}/mi), 1 mi easy."),
    }
    race = _race_workout(race_miles, race_pace, goal_seconds, downhill,
                         "RACE DAY!")
    if race_miles == RACE_DISTANCE_MILES:
        race["distance_miles"] = RACE_DISTANCE_MILES
    plan_by_offset = {
        -5: easy(first, "Keep it relaxed."),
        -4: tempo,
        -3: _non_run_workout("rest"),
        -2: easy(second, "Finish with 4 short strides."),
        -1: easy(shake, "Shakeout: very easy, plus 4 short strides. Lay out "
                        "your race kit tonight."),
        0: race,
    }

    by_day = {}
    for day in range(7):
        offset = day - race_day
        if offset in plan_by_offset:
            by_day[day] = plan_by_offset[offset]
        elif offset > 0:
            by_day[day] = dict(_non_run_workout("rest"),
                               description="Rest and recover. You did it!")
        else:
            by_day[day] = _non_run_workout("rest")
    return _in_date_order(by_day, week_start)


# ---------------------------------------------------------------------------
# The main function
# ---------------------------------------------------------------------------
def _fit_run_days(wanted, weekly_miles, long_miles):
    """
    Use `wanted` run days, adjusted only if the week can't work as asked:
      * too few miles for that many days (a 6-day week of 8 miles) -> fewer
      * so many miles that the other runs would be longer than the long run
        (a 4-day week of 45 miles) -> more
    Always stays between 4 and 6.
    """
    while wanted > 4 and weekly_miles - long_miles < (wanted - 1) * 1.5:
        wanted -= 1
    while wanted < 6 and (weekly_miles - long_miles) / (wanted - 1) > long_miles:
        wanted += 1
    return wanted


def total_run_miles(workouts):
    """Sum of the miles in a list of workouts (running types only)."""
    return sum(w["distance_miles"] or 0 for w in workouts
               if w["workout_type"] in RUN_TYPES)


def _fix_week_boundaries(plan, paces):
    """
    Keep hard days apart ACROSS the Sunday/Monday boundary between weeks.

    Each week's layout is built around its own long run day, so when the long
    run day differs between two weeks, Sunday of one week can end up next to
    Monday of the next, for example a long run on Sunday followed by a tempo
    run on Monday. When that happens the tempo or interval session is turned
    into an easy run of the same distance (so weekly miles don't change).

    Two long runs on back-to-back days can't be fixed that way, so that raises
    a ValueError that names the two days.
    """
    schedule = pace_progress.as_schedule(paces)
    for this_week, next_week in zip(plan, plan[1:]):
        last = this_week["workouts"][6]
        first = next_week["workouts"][0]
        if not (last["workout_type"] in HARD_TYPES
                and first["workout_type"] in HARD_TYPES):
            continue
        quality = ("tempo", "intervals")
        if first["workout_type"] in quality:
            target = first
        elif last["workout_type"] in quality:
            target = last
        else:
            raise ValueError(
                "That would put two long runs on back-to-back days "
                f"({date.fromisoformat(last['date']):%a %b %d} and "
                f"{date.fromisoformat(first['date']):%a %b %d}). "
                "Choose a different long run day.")
        easy = _easy_workout(target["distance_miles"],
                             schedule.for_date(target["date"]))
        easy["description"] += (" (Replaces a hard session so it isn't next "
                                "to another hard day.)")
        target.update(easy)


# ---------------------------------------------------------------------------
# Plans for different race distances
# ---------------------------------------------------------------------------
def race_profile(race_miles):
    """
    The training "shape" for a race distance: how much weekly mileage to
    build to, how long the long run gets, how many weeks are needed and how
    long the taper is. Ultras also get back-to-back long runs.
    """
    miles = race_miles or RACE_DISTANCE_MILES
    if miles < 10:
        return {"name": "short", "start_miles": 10.0, "peak_miles": 28.0,
                "long_cap": 8.0, "min_weeks": 8, "taper": 2,
                "share_cap": 0.35, "easy_miles": (2.5, 2.5, 1.5),
                "back_to_back": False}
    if miles < 20:
        return {"name": "half", "start_miles": START_MILES,
                "peak_miles": PEAK_MILES, "long_cap": LONG_RUN_CAP,
                "min_weeks": MIN_WEEKS, "taper": 2, "share_cap": 0.35,
                "easy_miles": (3.0, 3.0, 2.0), "back_to_back": False}
    if miles < 30:
        return {"name": "marathon", "start_miles": 20.0, "peak_miles": 50.0,
                "long_cap": 20.0, "min_weeks": 14, "taper": 3,
                "share_cap": 0.40, "easy_miles": (4.0, 4.0, 2.0),
                "back_to_back": False}
    if miles < 45:
        peak, cap, weeks = 52.0, 22.0, 16
    elif miles < 75:
        peak, cap, weeks = 60.0, 26.0, 18
    else:
        peak, cap, weeks = 68.0, 30.0, 20
    return {"name": "ultra", "start_miles": 25.0, "peak_miles": peak,
            "long_cap": cap, "min_weeks": weeks, "taper": 3,
            "share_cap": 0.42, "easy_miles": (4.0, 4.0, 2.0),
            "back_to_back": True}


def predicted_race_pace(vdot, race_miles):
    """
    Seconds per mile you could run for this distance at this fitness. Up to a
    marathon this is the VDOT race-time equation; beyond a marathon it
    slows down further with distance (ultras are run well below VDOT pace).
    """
    marathon = fitness.DISTANCES["Marathon"]
    if race_miles <= marathon:
        return fitness.time_from_vdot(vdot, race_miles) / race_miles
    base = fitness.time_from_vdot(vdot, marathon)
    return base * (race_miles / marathon) ** 1.15 / race_miles


def _add_back_to_backs(plan, profile, paces):
    """
    Ultra training: in build and peak weeks the rest day after the long run
    becomes a second, shorter run on tired legs, and a hard session the day
    after THAT is made easy.
    """
    if not profile["back_to_back"]:
        return
    schedule = pace_progress.as_schedule(paces)
    by_date = {w["date"]: w for week in plan for w in week["workouts"]}
    for week in plan[:-1]:
        if week["phase"] not in ("build", "peak") or week["is_cutback"]:
            continue
        long_run = next((w for w in week["workouts"]
                         if w["workout_type"] == "long"), None)
        if long_run is None:
            continue
        day = date.fromisoformat(long_run["date"]) + timedelta(days=1)
        second = by_date.get(day.isoformat())
        in_week = any(w["date"] == day.isoformat()
                      for w in week["workouts"])
        if second is None or not in_week or second["workout_type"] != "rest":
            continue
        miles = max(3.0, round_half(0.4 * long_run["distance_miles"]))
        workout = _easy_workout(miles, schedule.for_date(day.isoformat()))
        workout["description"] = (
            f"Back-to-back run: {miles:g} mi easy on tired legs the day "
            "after your long run. Practice eating and moving when you are "
            "already fatigued.")
        second.update(workout)
        after = by_date.get((day + timedelta(days=1)).isoformat())
        if after is not None and after["workout_type"] in (
                "tempo", "intervals"):
            easy = _easy_workout(after["distance_miles"],
                                 schedule.for_date(after["date"]))
            easy["description"] += " (Easy because of the back-to-back.)"
            after.update(easy)
        week["target_miles"] = total_run_miles(week["workouts"])


def apply_tune_ups(plan, tune_ups, paces):
    """
    Build shorter "tune-up" races into a plan. Each tune-up is a dict with
    date (ISO text), miles, name and goal_seconds (or None). The race
    replaces that day's workout, hard sessions two days either side become
    easy, the day before is a short shakeout and the day after is a rest day.
    A tune-up in the final (race) week, or outside the plan, is ignored.
    """
    schedule = pace_progress.as_schedule(paces)
    by_date = {}
    owner = {}
    for week in plan:
        for workout in week["workouts"]:
            by_date[workout["date"]] = workout
            owner[workout["date"]] = week
    last_week = plan[-1]

    def easy_if_hard(day, note):
        workout = by_date.get(day.isoformat())
        if workout and workout["workout_type"] in ("tempo", "intervals",
                                                   "long"):
            easy = _easy_workout(workout["distance_miles"],
                                 schedule.for_date(workout["date"]))
            easy["description"] += " " + note
            workout.update(easy)

    for tune in tune_ups:
        race_day = date.fromisoformat(tune["date"])
        workout = by_date.get(tune["date"])
        if workout is None or owner[tune["date"]] is last_week:
            continue
        pace = (tune["goal_seconds"] / tune["miles"]
                if tune.get("goal_seconds")
                else schedule.for_date(tune["date"])["tempo"])
        workout.update({
            "workout_type": "race",
            "distance_miles": round(tune["miles"], 1),
            "target_pace_secs": int(round(pace)),
            "description": (f"Tune-up race: {tune['name']}. A fitness check "
                            "on the way to your bigger goal. Run it hard "
                            "but controlled, then recover well."),
        })
        for back, note in ((2, "Easy to be fresh for your tune-up race."),
                           (1, "")):
            day = race_day - timedelta(days=back)
            easy_if_hard(day, note)
        shake = by_date.get((race_day - timedelta(days=1)).isoformat())
        if shake is not None and shake["workout_type"] in RUN_TYPES \
                and shake["workout_type"] != "race":
            shake.update(_easy_workout(
                min(2.0, shake["distance_miles"] or 2.0),
                schedule.for_date(shake["date"])))
            shake["description"] += " Shakeout before your tune-up race."
        after = by_date.get((race_day + timedelta(days=1)).isoformat())
        if after is not None and after["workout_type"] != "race":
            after.update(_non_run_workout("rest"))
            after["description"] = "Rest and recover after your tune-up race."
        easy_if_hard(race_day + timedelta(days=2), "Easy while you recover.")
    for week in plan:
        week["target_miles"] = total_run_miles(week["workouts"])


# ---------------------------------------------------------------------------
# The main function
# ---------------------------------------------------------------------------
def generate_plan(start_date, race_date, vdot, goal_seconds,
                  start_miles=None, peak_miles=None,
                  long_run_cap=None, long_day=DEFAULT_LONG_DAY,
                  run_days=None, week_overrides=None, race_miles=None,
                  downhill=True, tune_ups=None, progress_from_week=None,
                  progress_start_gain=0.0, hold_weeks=None):
    """
    Build the whole plan.

    start_date    a Monday (date or 'YYYY-MM-DD'), the first day of week 1
    race_date     race day; it falls in the final week
    vdot          fitness score used for every training pace
    goal_seconds  goal finish time (None = use a pace from your fitness)
    race_miles    race distance (default: half marathon). It picks the
                  training shape: weekly mileage, long run size, taper
                  length, minimum weeks, back-to-back runs for ultras
    downhill      True adds downhill repeats and the "enjoy the downhill"
                  note (for a net-downhill course)
    tune_ups      shorter races to build in, see apply_tune_ups
    start_miles / peak_miles / long_run_cap   override the distance defaults
    run_days      4, 5 or 6 to ask for that many run days every week (a week
                  that can't physically fit them is adjusted); leave as None
                  to use 4 days on low-mileage weeks and 5 otherwise
    week_overrides  {week_number: {"long_day": 0-6, "run_days": 4/5/6/None}}
                  your weekly setup choices; they beat `long_day` and
                  `run_days` for those weeks. Race week ignores them.
    progress_from_week  None (the default) gives every week the same paces.
                  A week number turns on the week-by-week speed-up (see
                  pace_progress.py): paces stay at `progress_start_gain` up
                  to and including that week, then get slightly faster each
                  week, sized by the gap between your predicted race time
                  and `goal_seconds` and capped for safety. Cutback weeks,
                  taper, race week and `hold_weeks` do not climb.

    Returns a list of week dicts: week_number, start_date, phase,
    target_miles, long_run_day, run_days, is_cutback, pace_gain (how much
    faster than your current fitness paces that week's targets are),
    base_vdot, workouts (7 per week,
    each with date, workout_type, distance_miles, target_pace_secs,
    description).
    """
    start = _to_date(start_date)
    race = _to_date(race_date)
    profile = race_profile(race_miles)
    taper = profile["taper"]
    start_miles = profile["start_miles"] if start_miles is None \
        else start_miles
    peak_miles = profile["peak_miles"] if peak_miles is None else peak_miles
    long_run_cap = profile["long_cap"] if long_run_cap is None \
        else long_run_cap
    if start.weekday() != 0:
        raise ValueError("The plan must start on a Monday.")
    if race <= start:
        raise ValueError("The race must be after the start date.")
    total_weeks = (race - start).days // 7 + 1
    if total_weeks < profile["min_weeks"]:
        raise ValueError(f"Need at least {profile['min_weeks']} weeks; only "
                         f"{total_weeks} between start and race.")
    if start_miles <= 0 or peak_miles <= start_miles:
        raise ValueError("peak_miles must be greater than start_miles.")
    if run_days not in (None, 4, 5, 6):
        raise ValueError("run_days must be 4, 5, 6 or None.")
    week_overrides = week_overrides or {}
    for number, choice in week_overrides.items():
        if not 0 <= choice["long_day"] <= 6:
            raise ValueError(f"Week {number}: long_day must be 0 to 6.")
        if choice.get("run_days") not in (None, 4, 5, 6):
            raise ValueError(f"Week {number}: run_days must be 4, 5, 6 or "
                             "None.")

    base_paces = fitness.training_paces(vdot)
    miles = race_miles or RACE_DISTANCE_MILES
    pace_miles = race_miles or fitness.HALF_MARATHON_MILES
    race_pace = (goal_seconds / pace_miles if goal_seconds
                 else predicted_race_pace(vdot, pace_miles))
    targets = weekly_mileage_targets(total_weeks, start_miles, peak_miles,
                                     taper)

    # Week-by-week speed-up of the target paces (all zero when switched off).
    gains = [0.0] * total_weeks
    if progress_from_week is not None and goal_seconds:
        predicted = predicted_race_pace(vdot, pace_miles) * pace_miles
        hold = set(hold_weeks or ())
        for number in range(1, total_weeks + 1):
            phase = phase_for_week(number, total_weeks, taper)
            if (phase == "taper" or number == total_weeks
                    or is_cutback_week(number, phase)):
                hold.add(number)
        gains = pace_progress.weekly_gains(
            total_weeks, progress_from_week, progress_start_gain,
            pace_progress.goal_gap(predicted, goal_seconds), hold)
    paces = pace_progress.PaceSchedule(base_paces, gains, start)

    plan = []
    for week in range(1, total_weeks + 1):
        phase = phase_for_week(week, total_weeks, taper)
        week_start = start + timedelta(days=7 * (week - 1))

        week_paces = paces.for_week(week)
        if week == total_weeks:                          # race week
            workouts = _build_race_week(
                week_start, race, week_paces, goal_seconds, race_miles=miles,
                race_pace=race_pace, downhill=downhill,
                easy_miles=profile["easy_miles"])
            target = total_run_miles(workouts)
            days_running = sum(1 for w in workouts
                               if w["workout_type"] in RUN_TYPES)
            week_long_day = race.weekday()
        else:
            target = targets[week - 1]
            choice = week_overrides.get(week, {})
            week_long_day = choice.get("long_day", long_day)
            week_run_days = choice.get("run_days") or run_days
            long_miles = long_run_miles(week, phase, total_weeks, target,
                                        long_run_cap, taper,
                                        profile["share_cap"])
            days_running = _fit_run_days(
                week_run_days or (4 if target < 20 else 5), target,
                long_miles)
            workouts = _build_normal_week(
                week, phase, total_weeks, target, long_miles, days_running,
                week_long_day, week_start, week_paces, taper, downhill)

        plan.append({
            "week_number": week,
            "start_date": week_start.isoformat(),
            "phase": phase,
            "target_miles": target,
            "long_run_day": week_long_day,
            "run_days": days_running,
            "is_cutback": is_cutback_week(week, phase),
            "pace_gain": paces.gain(week),
            "base_vdot": vdot,
            "workouts": workouts,
        })
    _fix_week_boundaries(plan, paces)
    _add_back_to_backs(plan, profile, paces)
    if tune_ups:
        apply_tune_ups(plan, tune_ups, paces)
    return plan


# ---------------------------------------------------------------------------
# Maintenance plans and short-notice plans
# ---------------------------------------------------------------------------
def _maintenance_week(week, phase, weekly_miles, cap, run_days, long_day,
                      week_start, paces, kinds):
    if phase == "taper":
        long_miles = max(3.0, min(cap, round_half(weekly_miles * 0.30)))
    else:
        long_miles = long_run_miles(week, phase, 99, weekly_miles, cap)
    days_running = _fit_run_days(run_days or (4 if weekly_miles < 20 else 5),
                                 weekly_miles, long_miles)
    workouts = _build_normal_week(
        week, phase, 99, weekly_miles, long_miles, days_running, long_day,
        week_start, paces, 2, False, kinds)
    return workouts, days_running


def generate_maintenance_plan(start_date, weeks, vdot, weekly_miles,
                              long_run_cap=None, long_day=DEFAULT_LONG_DAY,
                              run_days=None, week_overrides=None, race=None):
    """
    A steady plan that keeps your fitness: the same weekly miles every week
    (every 4th week is a lighter 80% week), one quality session a week
    (tempo and intervals take turns) and a long run.

    With `race` (a dict: date, miles, goal_seconds, downhill) this becomes a
    SHORT-NOTICE plan for a race that is too close for a full build: the
    same steady weeks, a lighter week before, then race week.

    Returns the same week dicts as generate_plan.
    """
    start = _to_date(start_date)
    if start.weekday() != 0:
        raise ValueError("The plan must start on a Monday.")
    if weekly_miles < 4:
        raise ValueError("Weekly miles must be at least 4.")
    week_overrides = week_overrides or {}
    race_day = None
    if race is not None:
        race_day = _to_date(race["date"])
        if race_day < start:
            raise ValueError("The race must be after the start date.")
        weeks = (race_day - start).days // 7 + 1
    if weeks < 1:
        raise ValueError("A plan needs at least one week.")

    cap = long_run_cap or max(6.0, min(16.0, round_half(0.4 * weekly_miles)))
    if race is not None:
        cap = max(cap, min(race_profile(race["miles"])["long_cap"],
                           round_half(0.4 * weekly_miles)))
    paces = fitness.training_paces(vdot)
    plan = []
    for week in range(1, weeks + 1):
        week_start = start + timedelta(days=7 * (week - 1))
        choice = week_overrides.get(week, {})
        week_long_day = choice.get("long_day", long_day)
        week_run_days = choice.get("run_days") or run_days

        if race_day is not None and week == weeks:      # race week
            profile = race_profile(race["miles"])
            miles = race["miles"]
            goal = race.get("goal_seconds")
            pace = goal / miles if goal else predicted_race_pace(vdot, miles)
            workouts = _build_race_week(
                week_start, race_day, paces, goal, race_miles=miles,
                race_pace=pace, downhill=race.get("downhill", False),
                easy_miles=profile["easy_miles"])
            target = total_run_miles(workouts)
            days_running = sum(1 for w in workouts
                               if w["workout_type"] in RUN_TYPES)
            plan.append({"week_number": week,
                         "start_date": week_start.isoformat(),
                         "phase": "taper", "target_miles": target,
                         "long_run_day": race_day.weekday(),
                         "run_days": days_running, "is_cutback": False,
                         "workouts": workouts})
            continue

        pre_race = race_day is not None and week == weeks - 1 and weeks >= 3
        cutback = race_day is None and week % CUTBACK_EVERY == 0
        if pre_race:
            phase, target, kinds = "taper", round_half(0.8 * weekly_miles), \
                ["tempo"]
        elif cutback:
            phase, target, kinds = "maintain", \
                round_half(CUTBACK_FACTOR * weekly_miles), []
        else:
            phase, target = "maintain", weekly_miles
            kinds = ["tempo"] if week % 2 == 1 else ["intervals"]
        if weekly_miles < 10:
            kinds = []
        workouts, days_running = _maintenance_week(
            week, phase, target, cap, week_run_days, week_long_day,
            week_start, paces, kinds)
        plan.append({"week_number": week,
                     "start_date": week_start.isoformat(),
                     "phase": phase, "target_miles": target,
                     "long_run_day": week_long_day, "run_days": days_running,
                     "is_cutback": cutback, "workouts": workouts})
    _fix_week_boundaries(plan, paces)
    return plan
