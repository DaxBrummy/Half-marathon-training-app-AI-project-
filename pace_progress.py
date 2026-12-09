"""
pace_progress.py - Week-by-week faster target paces (no web code, no database).

THE IDEA
A plan built from your fitness today would show the same target pace every
week. But if you train consistently you get fitter, so the plan nudges each
week's targets slightly faster than the week before. The size of the nudge
comes from the GAP between what you are predicted to run in your race today
and your goal time, spread over the weeks left, and it is CAPPED so the
targets never climb faster than is safe.

THE SAFETY RAILS (all in the settings below)
  * MAX_WEEKLY_GAIN  - a week's targets are never more than 1% faster than
                       the week before (about 5 seconds per mile at tempo
                       pace, 3 at easy-run pace, which only gets half).
  * MAX_TOTAL_GAIN   - however big the gap, the plan never asks for more than
                       10% faster than your current fitness paces.
  * Easy and long runs get only half the speed-up (EASY_SHARE): they should
    stay conversational.
  * Cutback weeks, the taper, race week and weeks with time off hold the
    pace where it was instead of climbing.
  * REAL RESULTS ALWAYS WIN. The speed-up is a projection. Whenever your
    fitness changes (a race, tempo-run evidence you approve, a rebuild) the
    plan is rebuilt from your CURRENT fitness, so the projection can never
    get ahead of what you have shown. See plan_store._start_gain for how a
    rebuild continues from where the plan was without counting gains twice.

Units: a "gain" is a fraction (0.02 = paces 2% faster than your current
fitness paces); paces are seconds per mile.
"""

MAX_WEEKLY_GAIN = 0.01
MAX_TOTAL_GAIN = 0.10
EASY_SHARE = 0.5
NOTICEABLE_GAP = 0.005          # a gap under 0.5% of the race time is ignored

# Paces that are easy or long-run paces; everything else is "quality".
EASY_KEYS = ("easy", "easy_slow", "easy_fast")


def goal_gap(predicted_seconds, goal_seconds):
    """
    How much faster than your predicted race time the goal is, as a fraction
    of the predicted time (0.10 = the goal is 10% faster). 0.0 when there is
    no goal, or when the goal is already within reach.
    """
    if not goal_seconds or not predicted_seconds:
        return 0.0
    gap = (predicted_seconds - goal_seconds) / predicted_seconds
    return gap if gap >= NOTICEABLE_GAP else 0.0


def weekly_gains(total_weeks, start_week, start_gain, gap, hold_weeks=()):
    """
    The gain for every week of the plan: a list where item 0 is week 1.

    Weeks up to and including `start_week` carry `start_gain` (a new plan:
    week 1, gain 0). After that each week adds one step, except weeks in
    `hold_weeks`, which keep the previous week's gain. The step is the room
    left up to the (capped) goal gap, shared evenly over the weeks that can
    climb, and never more than MAX_WEEKLY_GAIN.
    """
    start_gain = min(max(start_gain, 0.0), MAX_TOTAL_GAIN)
    goal = min(gap, MAX_TOTAL_GAIN)
    climbing = [w for w in range(start_week + 1, total_weeks + 1)
                if w not in hold_weeks]
    room = max(0.0, goal - start_gain)
    step = min(MAX_WEEKLY_GAIN, room / len(climbing)) if climbing else 0.0
    gains, gain = [], start_gain
    for week in range(1, total_weeks + 1):
        if week > start_week and week not in hold_weeks:
            gain += step
        gains.append(gain)
    return gains


def scale_paces(paces, gain):
    """The paces dict with every pace `gain` faster (easy paces by only
    EASY_SHARE of it). Returns a new dict."""
    if not gain:
        return dict(paces)
    scaled = {}
    for name, pace in paces.items():
        share = EASY_SHARE if name in EASY_KEYS else 1.0
        scaled[name] = pace * (1.0 - gain * share)
    return scaled


class PaceSchedule:
    """The training paces for each week of a plan. Ask for a week number or
    for a date; a date outside the plan gets the nearest week's paces."""

    def __init__(self, base, gains, start):
        self.base = base
        self.gains = list(gains)
        self.start = start                 # the plan's first Monday (a date)
        self._cache = {}

    def gain(self, week_number):
        index = min(max(week_number, 1), len(self.gains)) - 1
        return self.gains[index]

    def for_week(self, week_number):
        gain = round(self.gain(week_number), 6)
        if gain not in self._cache:
            self._cache[gain] = scale_paces(self.base, gain)
        return self._cache[gain]

    def for_date(self, iso_date):
        from datetime import date
        day = date.fromisoformat(iso_date)
        return self.for_week((day - self.start).days // 7 + 1)


class _FlatSchedule:
    """The same paces every week (what plans without a progression use)."""

    def __init__(self, paces):
        self.base = paces
        self.paces = paces

    def gain(self, week_number):
        return 0.0

    def for_week(self, week_number):
        return self.paces

    def for_date(self, iso_date):
        return self.paces


def as_schedule(paces_or_schedule):
    """Accept either a plain paces dict or a PaceSchedule."""
    if isinstance(paces_or_schedule, dict):
        return _FlatSchedule(paces_or_schedule)
    return paces_or_schedule


def effect_text(gain):
    """'1.2% faster than your current fitness paces', or '' when none."""
    if not gain or gain < 0.0005:
        return ""
    return f"{gain * 100:.1f}% faster than your current fitness paces"
