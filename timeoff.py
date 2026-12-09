"""
timeoff.py - "I'm sick / traveling": mark days off and ease back afterwards.

A time-off period is stored on its own (db table time_off) and applied to the
plan whenever the plan is built, so it survives rebuilding the plan and can be
cancelled again. Applying it does two things to a built plan:

  * days inside the period become rest days (a race day is never touched);
  * for a few days after it, runs are shortened to 70% and hard workouts
    (tempo, intervals) are swapped for easy runs, so you ease back in
    instead of jumping straight to where the plan was.

Missed miles are NOT made up later; the plan carries on from where it is.
"""

from datetime import date, timedelta

import fitness
import pace_progress
import plan_generator

EASE_FACTOR = 0.7
MAX_PERIOD_DAYS = 60

KINDS = {
    "sick": {"label": "Sick or injured",
             "rest": "Rest: you marked yourself sick or injured. Get well "
                     "first; the plan eases you back in afterwards."},
    "travel": {"label": "Traveling",
               "rest": "Traveling: no planned workout. Run if you feel like "
                       "it, and log it on the Log tab."},
    "break": {"label": "Taking a break",
              "rest": "Planned break: no workout today."},
}


def ease_days(kind, off_days):
    """How many days of lighter running follow a period."""
    if kind == "sick":
        return min(7, off_days)
    if kind == "travel":
        return min(3, off_days // 2)
    return min(7, off_days // 2)


def off_days(period):
    start = date.fromisoformat(period["start_date"])
    end = date.fromisoformat(period["end_date"])
    return (end - start).days + 1


def ease_range(period):
    """(first, last) date of the easing-back days, or None if there are none."""
    end = date.fromisoformat(period["end_date"])
    n = ease_days(period["kind"], off_days(period))
    return (end + timedelta(days=1), end + timedelta(days=n)) if n else None


def last_affected(period):
    """The final date this period changes anything."""
    easing = ease_range(period)
    return easing[1] if easing else date.fromisoformat(period["end_date"])


def validate(kind, start_text, end_text, today=None):
    """-> (kind, start, end). Raises ValueError with a friendly message."""
    today = today or date.today()
    if kind not in KINDS:
        raise ValueError("Choose sick, traveling or a break.")
    try:
        start = date.fromisoformat((start_text or "").strip())
        end = date.fromisoformat((end_text or "").strip())
    except ValueError:
        raise ValueError("Enter both dates like 2026-11-20.")
    if end < start:
        raise ValueError("The last day can't be before the first day.")
    if (end - start).days + 1 > MAX_PERIOD_DAYS:
        raise ValueError(f"That is more than {MAX_PERIOD_DAYS} days. Use a "
                         "shorter period, or rebuild your plan from the "
                         "Goals page.")
    if end < today - timedelta(days=14):
        raise ValueError("That period ended more than two weeks ago.")
    if start > today + timedelta(days=365):
        raise ValueError("That is more than a year away.")
    return kind, start, end


def _distance_after_easing(miles):
    return max(1.0, plan_generator.round_half(miles * EASE_FACTOR))


def apply_time_off(plan, periods, vdot):
    """
    Change a built plan (list of weeks) for the given time-off periods, in
    place, and return it. Days off beat easing days when periods overlap.
    """
    if not periods:
        return plan
    paces = fitness.training_paces(vdot)
    off, easing = {}, {}
    for p in periods:
        start = date.fromisoformat(p["start_date"])
        for i in range(off_days(p)):
            off[(start + timedelta(days=i)).isoformat()] = p
        window = ease_range(p)
        if window:
            day = window[0]
            while day <= window[1]:
                easing.setdefault(day.isoformat(), p)
                day += timedelta(days=1)

    for week in plan:
        changed = False
        week_paces = pace_progress.scale_paces(paces,
                                               week.get("pace_gain") or 0)
        for w in week["workouts"]:
            day, kind = w["date"], w["workout_type"]
            if day in off and kind != "race":
                if kind != "rest":
                    changed = True
                w.update(workout_type="rest", distance_miles=None,
                         target_pace_secs=None,
                         description=KINDS[off[day]["kind"]]["rest"])
            elif day in easing and day not in off:
                if kind in ("tempo", "intervals") and w["distance_miles"]:
                    w.update(plan_generator._easy_workout(
                        _distance_after_easing(w["distance_miles"]),
                        week_paces))
                    w["description"] = "Easing back: " + w["description"]
                    changed = True
                elif kind in ("easy", "long") and w["distance_miles"]:
                    w["distance_miles"] = _distance_after_easing(
                        w["distance_miles"])
                    w["description"] = "Easing back: " + (w["description"] or "")
                    changed = True
        if changed:
            week["target_miles"] = round(sum(
                w["distance_miles"] or 0 for w in week["workouts"]), 1)
    return plan


def describe(period, today=None):
    """One plain-English line about a period, for the screens."""
    today = today or date.today()
    start = date.fromisoformat(period["start_date"])
    end = date.fromisoformat(period["end_date"])

    def short(d):
        return d.strftime("%b %d").replace(" 0", " ")
    span = short(start) if start == end else f"{short(start)} – {short(end)}"
    text = f"{KINDS[period['kind']]['label']}: {span}"
    window = ease_range(period)
    if window:
        text += f" · easing back {short(window[0])} – {short(window[1])}" \
            if window[0] != window[1] else f" · easing back {short(window[0])}"
    return text


def current_note(periods, today=None):
    """A sentence for the dashboard when today falls in a period or its
    easing-back days, otherwise ''."""
    today = today or date.today()
    for p in periods:
        start = date.fromisoformat(p["start_date"])
        end = date.fromisoformat(p["end_date"])
        window = ease_range(p)
        if start <= today <= end:
            return (f"{KINDS[p['kind']]['label']} through "
                    f"{end.strftime('%b %d').replace(' 0', ' ')}. Your plan "
                    "has these days off"
                    + (f" and eases you back until "
                       f"{window[1].strftime('%b %d').replace(' 0', ' ')}."
                       if window else "."))
        if window and window[0] <= today <= window[1]:
            return ("Easing back from time off until "
                    f"{window[1].strftime('%b %d').replace(' 0', ' ')}: "
                    "shorter, easier runs.")
    return ""
