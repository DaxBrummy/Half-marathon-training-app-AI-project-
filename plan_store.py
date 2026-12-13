"""
plan_store.py - Saves the training plan to the database and changes it safely
(no GUI code in here).

plan_generator.py only BUILDS a plan in memory. This file puts it into the
database and handles the tricky part: what happens when the plan is built
AGAIN later (after a new best time, or when you tweak a setting)?

THE GOLDEN RULE OF REGENERATING
Some workouts are "frozen" and never touched:
  * workouts dated before today (the past is history)
  * workouts you edited by hand (is_edited = 1)
  * workouts you've already completed (a logged run is attached)
Everything else dated today or later is thrown away and replaced by the new
plan. If any workout on a date is frozen, nothing new is added for that date,
so you never end up with two workouts on one day.

Also: a plan never gets workouts dated before today. If you generate the plan
a few days after it starts, the earlier days are simply left empty instead of
showing up as "missed".

One workout per day: swapping two days exchanges their contents, and
"delete" turns the day into a rest day.
"""

from datetime import date, timedelta

import db
import results
import fitness
import goals
import plan_generator
import runlog
import scoring
import timeoff

PLAN_FIELDS = ("workout_type", "distance_miles", "target_pace_secs",
               "description")


# ---------------------------------------------------------------------------
# Saving a generated plan
# ---------------------------------------------------------------------------
def plan_exists(db_path=db.DB_PATH):
    return bool(db.get_plan_weeks(db_path))


def frozen_dates(today=None, db_path=db.DB_PATH):
    """
    Dates whose workouts must never be replaced: anything before today, any
    workout you edited by hand, and any workout with a logged run attached.
    """
    today_iso = (today or date.today()).isoformat()
    completed = completed_workout_ids(db_path)
    return {w["date"] for w in db.get_workouts(db_path=db_path)
            if w["date"] < today_iso or w["is_edited"]
            or w["id"] in completed}


def apply_plan(plan, today=None, db_path=db.DB_PATH):
    """
    Put a generated plan into the database, following the golden rule above.
    Works for the very first save and for every regeneration after it.
    Returns the number of workouts added.
    """
    today_iso = (today or date.today()).isoformat()

    # 1. Make sure each week exists (update it if it's already saved).
    saved_weeks = {w["week_number"]: w for w in db.get_plan_weeks(db_path)}
    week_ids = {}
    for week in plan:
        number = week["week_number"]
        row = saved_weeks.get(number)
        if row is None:
            week_ids[number] = db.add_plan_week(
                number, week["start_date"], week["phase"],
                week["target_miles"], week["long_run_day"], week["run_days"],
                db_path=db_path, pace_gain=week.get("pace_gain"),
                base_vdot=week.get("base_vdot"))
        else:
            if row["start_date"] != week["start_date"]:
                raise ValueError(
                    "The plan's start date changed, so the saved plan can't "
                    "be updated in place.")
            fields = dict(phase=week["phase"],
                          target_miles=week["target_miles"],
                          long_run_day=week["long_run_day"],
                          run_days=week["run_days"])
            # A week that is already over keeps the paces it was run at.
            ends = date.fromisoformat(row["start_date"]) + timedelta(days=6)
            if ends >= (today or date.today()):
                fields["pace_gain"] = week.get("pace_gain")
                fields["base_vdot"] = week.get("base_vdot")
            db.update_plan_week(row["id"], db_path=db_path, **fields)
            week_ids[number] = row["id"]

    # 2. Work out which dates are frozen.
    frozen = frozen_dates(today, db_path)
    existing = db.get_workouts(db_path=db_path)

    # 3. Remove the old, unfrozen workouts.
    for workout in existing:
        if workout["date"] not in frozen:
            db.delete_workout(workout["id"], db_path)

    # 4. Add the new ones, skipping frozen dates and the past.
    added = 0
    for week in plan:
        for w in week["workouts"]:
            if w["date"] in frozen or w["date"] < today_iso:
                continue
            db.add_workout(week_ids[week["week_number"]], w["date"],
                           w["workout_type"], w["distance_miles"],
                           w["target_pace_secs"], w["description"],
                           db_path=db_path)
            added += 1

    link_logs_to_workouts(db_path)
    return added


def default_plan_start(today, race_day=None):
    """
    The Monday a new plan starts: this week's Monday when it's early in the
    week (Mon-Wed), otherwise next Monday. A race too soon for that starts
    this week.
    """
    monday = today - timedelta(days=today.weekday())
    start = monday if today.weekday() <= 2 else monday + timedelta(days=7)
    if race_day is not None and race_day < start:
        start = monday
    return start


def _plan_start(goal, today, db_path):
    """The goal's plan start, chosen (and remembered) the first time."""
    if goal["plan_start"]:
        return date.fromisoformat(goal["plan_start"])
    race_day = date.fromisoformat(goal["race_date"]) \
        if goal["race_date"] else None
    start = default_plan_start(today, race_day)
    db.update_goal(goal["id"], db_path=db_path, plan_start=start.isoformat())
    return start


def plan_settings(target, today, db_path):
    """
    The numbers a new plan will be built from, for showing on screen:
    start_miles (race plans) or weekly_miles (maintenance), and whether they
    came from your recent running ('recent'), your own entry ('goal') or a
    default ('default').
    """
    goal = target["goal"]
    suggested = goals.suggest_weekly_miles(db.get_run_logs(db_path=db_path),
                                           today)
    if target["kind"] == "maintain":
        if goal["target_weekly_miles"]:
            return {"weekly_miles": goal["target_weekly_miles"],
                    "source": "goal"}
        if suggested:
            return {"weekly_miles": suggested, "source": "recent"}
        return {"weekly_miles": goals.DEFAULT_MAINTAIN_MILES,
                "source": "default"}
    profile = plan_generator.race_profile(target["miles"])
    if goal["start_miles"]:
        return {"start_miles": goal["start_miles"], "source": "goal"}
    if suggested:
        low = max(6.0, 0.5 * profile["start_miles"])
        return {"start_miles": max(low, min(suggested,
                                            0.8 * profile["peak_miles"])),
                "source": "recent"}
    return {"start_miles": profile["start_miles"], "source": "default"}


def _time_off_weeks(db_path, start, total_weeks):
    """Week numbers touched by time off or the easing-back days after it;
    the target paces hold steady through them instead of climbing."""
    weeks = set()
    for period in db.get_time_off(db_path):
        day = date.fromisoformat(period["start_date"])
        last = timeoff.last_affected(period)
        while day <= last:
            number = (day - start).days // 7 + 1
            if 1 <= number <= total_weeks:
                weeks.add(number)
            day += timedelta(days=1)
    return weeks


def _progression(target, vdot, db_path, today, start, total_weeks):
    """
    (week to start climbing from, the gain that week begins at) for a race
    plan being built today. A brand-new plan starts at week 1 with no gain. A
    rebuild of the plan you are already following continues from where the
    plan was, see _continued_gain.
    """
    today = today or date.today()
    current = min(max(1, (today - start).days // 7 + 1), total_weeks)
    return current, _continued_gain(target, vdot, db_path, start, current)


def _continued_gain(target, vdot, db_path, start, current):
    """
    How much faster than the NEW fitness paces this week's paces should
    start. The old plan asked for `old gain` faster than its own base paces.
    Compare that pace with what today's fitness paces say:
      * fitness did not change      -> keep the old gain (no jump, no reset)
      * fitness rose to meet it     -> the climb has been earned, so start at 0
      * fitness fell                -> keep at most the old gain
    so the projection can never get ahead of real results, and a rebuild
    never counts the same improvement twice.
    """
    goal = target["goal"]
    if goal is None or plan_goal_id(db_path) != goal["id"]:
        return 0.0
    for row in db.get_plan_weeks(db_path):
        if row["week_number"] != current:
            continue
        old_gain, old_base = row.get("pace_gain"), row.get("base_vdot")
        if not old_gain or not old_base:
            return 0.0
        if row["start_date"] != (start + timedelta(
                days=7 * (current - 1))).isoformat():
            return 0.0
        asked = fitness.training_paces(old_base)["tempo"] * (1 - old_gain)
        fresh = fitness.training_paces(vdot)["tempo"]
        return min(old_gain, max(0.0, 1 - asked / fresh))
    return 0.0


def _build_plan(target, vdot, db_path, today=None, overrides=None,
                **plan_options):
    """Build the plan, then work any time off (sick, traveling...) into it."""
    plan = _build_base_plan(target, vdot, db_path, today, overrides,
                            **plan_options)
    return timeoff.apply_time_off(plan, db.get_time_off(db_path), vdot)


def _build_base_plan(target, vdot, db_path, today=None, overrides=None,
                     **plan_options):
    """
    Build (but don't save) the plan for the app's current target. Race goals
    get a full build when there is time for one, a short-notice plan when
    there isn't; maintenance goals get steady weeks. Weekly setups are
    included unless `overrides` says otherwise.
    """
    today = today or date.today()
    goal = target["goal"]
    if goal is None:
        raise ValueError("Add a goal on the Goals page first.")
    if overrides is None:
        overrides = db.get_week_setups(db_path)
    start = _plan_start(goal, today, db_path)
    settings = plan_settings(target, today, db_path)
    long_day = plan_options.get("long_day", plan_generator.DEFAULT_LONG_DAY)
    run_days = plan_options.get("run_days")

    if target["kind"] == "maintain":
        weeks = max(12, (today - start).days // 7 + 13)
        weekly = plan_options.get("start_miles") or settings["weekly_miles"]
        return plan_generator.generate_maintenance_plan(
            start, weeks, vdot, weekly,
            long_run_cap=plan_options.get("long_run_cap"),
            long_day=long_day, run_days=run_days, week_overrides=overrides)

    race = target["race_date"]
    miles = target["miles"]
    profile = plan_generator.race_profile(miles)
    start_miles = plan_options.get("start_miles") or settings["start_miles"]
    peak = plan_options.get("peak_miles") or max(
        profile["peak_miles"], plan_generator.round_half(start_miles * 1.25))
    total_weeks = (race - start).days // 7 + 1
    if total_weeks >= profile["min_weeks"] and race > start:
        tune_ups = [{"date": g["race_date"], "miles": g["distance_miles"],
                     "name": g["name"],
                     "goal_seconds": g["goal_time_seconds"]}
                    for g in goals.tune_up_goals(db.get_goals(db_path), today)]
        progress_week, start_gain = _progression(
            target, vdot, db_path, today, start, total_weeks)
        return plan_generator.generate_plan(
            start, race, vdot, target["goal_seconds"], start_miles, peak,
            plan_options.get("long_run_cap"), long_day, run_days, overrides,
            race_miles=miles, downhill=target["downhill"],
            tune_ups=tune_ups, progress_from_week=progress_week,
            progress_start_gain=start_gain,
            hold_weeks=_time_off_weeks(db_path, start, total_weeks))
    return plan_generator.generate_maintenance_plan(
        start, 0, vdot, start_miles, long_day=long_day, run_days=run_days,
        week_overrides=overrides,
        race={"date": race, "miles": miles,
              "goal_seconds": target["goal_seconds"],
              "downhill": target["downhill"]})


def plan_is_short_notice(target, today, db_path):
    """True when the target race is too close for a full training build."""
    goal = target["goal"]
    if target["kind"] != "race" or goal is None:
        return False
    start = _plan_start(goal, today, db_path)
    weeks = (target["race_date"] - start).days // 7 + 1
    return weeks < plan_generator.race_profile(target["miles"])["min_weeks"]


def plan_goal_id(db_path=db.DB_PATH):
    profile = db.get_profile(db_path)
    return profile.get("plan_goal_id") if profile else None


def plan_mismatch(today=None, db_path=db.DB_PATH):
    """
    None when the saved plan follows the goal that should drive it. Otherwise
    {"target": the goal that should drive the plan now, "old": the goal the
    plan was built for (or None if it has since been deleted)}.
    """
    today = today or date.today()
    target = goals.active_target(db_path, today)
    if target["goal"] is None or not plan_exists(db_path):
        return None
    saved = plan_goal_id(db_path)
    if saved is None or saved == target["goal"]["id"]:
        return None
    return {"target": target, "old": db.get_goal(saved, db_path)}


class SwitchNeedsConfirmation(ValueError):
    """The plan follows one live goal, but another one is now the priority.
    Switching throws away the old plan's future, so it must be confirmed."""


def switch_needs_confirmation(mismatch, today=None):
    """
    True when a mismatch is one the person should decide on: the goal the
    plan follows is still live (active, and its race has not happened yet).
    If that goal was deleted, archived or its race is over, there is
    nothing to protect and the plan simply moves on.
    """
    if not mismatch or not mismatch["old"]:
        return False
    old = mismatch["old"]
    if old["status"] != "active":
        return False
    if old["kind"] == "race" and old["race_date"]:
        return old["race_date"] >= (today or date.today()).isoformat()
    return True


def _fitness_for(target, db_path, today=None):
    summary = fitness.fitness_summary(results.fitness_results(db_path, today),
                                      target["goal_seconds"], target["miles"])
    if not summary["has_data"]:
        raise ValueError(
            "Add at least one race result on the Best Times tab first, so "
            "your training paces are based on your fitness. (Two or more "
            "recent tempo runs also work.)")
    return summary


def stored_offset(profile):
    """How many fitness points the weekly score has added to (or taken from)
    the plan's paces (0 when it never has). See scoring.py."""
    return (profile or {}).get("score_offset") or 0.0


def _offset_for_build(fitness_vdot, asked, switching, db_path):
    """
    The score offset a rebuild should use.
      * `asked` (a number) is used as given: that is the weekly score
        deciding the new paces.
      * a brand new plan (switching goals) starts clean: 0.
      * otherwise the old offset is kept, unless your real fitness has moved
        since the plan was built (a new race or tempo result): then your
        results take over again and the offset starts from 0.
    """
    if asked is not None:
        return asked
    if switching:
        return 0.0
    profile = db.get_profile(db_path) or {}
    offset = stored_offset(profile)
    if not offset or profile.get("plan_vdot") is None:
        return 0.0
    built_on = profile["plan_vdot"] - offset
    if abs(fitness_vdot - built_on) >= scoring.FITNESS_MOVE:
        return 0.0
    return offset


def generate_and_apply(today=None, db_path=db.DB_PATH, confirmed=False,
                       snapshot=True, change_note=None, score_offset=None,
                       **plan_options):
    """
    Build a plan for your current goal (see goals.active_target) and your
    best times, then save it.
    Paces come from your CURRENT fitness, and that fitness is remembered as
    the one the plan was built from (see apply_week_setup for why).
    `plan_options` can include start_miles, peak_miles, long_run_cap,
    long_day and run_days (see plan_generator.generate_plan). Weekly setups
    you saved earlier are kept.
    `score_offset` is set only by the weekly score (see scoring.py and
    proposals.detect_score_streak): fitness points added to your real fitness
    so the paces come out about 3% faster or slower. Left out, the offset
    from the last time is kept until your real fitness changes.

    If the goal driving the plan is a different one than the saved plan was
    built for, the old plan is archived (its past workouts stay in your
    history) and a fresh plan is started.
    Switching away from a goal that is still live needs `confirmed=True`
    (SwitchNeedsConfirmation is raised otherwise). Before anything changes
    the old plan is saved so it can be undone (see undo_plan); pass
    snapshot=False for routine upkeep that is not worth an Undo.
    Raises ValueError if there is no goal or no best times yet (paces need a
    fitness score). Returns the number of weeks in the plan.
    """
    today = today or date.today()
    target = goals.active_target(db_path, today)
    if target["goal"] is None:
        raise ValueError("Add a goal on the Goals page first.")
    summary = _fitness_for(target, db_path, today)

    mismatch = plan_mismatch(today, db_path)
    switching = mismatch is not None
    if (switch_needs_confirmation(mismatch, today) and not confirmed):
        raise SwitchNeedsConfirmation(
            f"Your plan follows \"{mismatch['old']['name']}\", but "
            f"\"{target['name']}\" is now your priority goal. Review the "
            "switch on the Plan tab first.")
    offset = _offset_for_build(summary["vdot"], score_offset, switching,
                               db_path)
    paces_vdot = summary["vdot"] + offset          # what the paces come from
    plan = _build_plan(target, paces_vdot, db_path, today,
                       overrides={} if switching else None, **plan_options)
    if snapshot and plan_exists(db_path):
        db.save_plan_snapshot(
            today.isoformat(),
            f"switched to \"{target['name']}\"" if switching
            else (change_note or "rebuilt"), db_path)
    if switching:
        db.archive_plan(db_path)
    db.update_vdot(summary["vdot"], db_path)
    db.set_plan_vdot(paces_vdot, db_path)
    db.set_score_offset(offset, db_path)
    db.set_plan_goal(target["goal"]["id"], db_path)
    apply_plan(plan, today=today, db_path=db_path)
    _drop_extra_weeks(len(plan), db_path)
    return len(plan)


def _drop_extra_weeks(count, db_path):
    """Remove empty plan weeks past the end of a (now shorter) plan."""
    used = {w["plan_week_id"] for w in db.get_workouts(db_path=db_path)}
    for week in db.get_plan_weeks(db_path):
        if week["week_number"] > count and week["id"] not in used:
            db.delete_plan_week(week["id"], db_path)


def follow_goals(today=None, db_path=db.DB_PATH, changed=None):
    """
    Keep the saved plan following the right goal. Call it after goals
    change, and now and then in the background. Returns (message, category)
    for the screen, or None when nothing needed doing.

      * the plan follows an old goal but another one should drive it now
        (a sooner race was added, a race finished...): the plan switches
      * `changed` is a goal that was just added/edited/removed and it affects
        the plan (it IS the plan's goal, or it is a tune-up race): the plan
        is rebuilt in place
    A switch or rebuild needs at least one race result for paces; without one
    you get a message saying so instead.
    """
    today = today or date.today()
    target = goals.active_target(db_path, today)
    goal = target["goal"]
    if goal is None or not plan_exists(db_path):
        return None
    saved = plan_goal_id(db_path)
    switching = saved is not None and saved != goal["id"]
    if not switching and not changed:
        return None
    if switching and switch_needs_confirmation(
            plan_mismatch(today, db_path), today):
        return None                 # waits for the person's decision
    try:
        generate_and_apply(today, db_path, confirmed=True)
    except ValueError as problem:
        return (str(problem), "error") if switching or changed else None
    if switching:
        return (f"Your plan now follows \"{goal['name']}\". The old plan's "
                "past workouts are kept in your history.", "ok")
    return (f"Your plan was updated for \"{goal['name']}\".", "ok")


def _rebuild_for_time_off(today, db_path, summary):
    """Rebuild the plan after time off changed. Returns '' when the plan was
    updated, otherwise a sentence saying why it wasn't."""
    if not plan_exists(db_path):
        return " It will be built into your plan when you make one."
    try:
        generate_and_apply(today, db_path, change_note=summary)
    except SwitchNeedsConfirmation:
        return (" Your plan will include it once you decide about "
                "switching goals.")
    except ValueError as problem:
        return f" Your plan wasn't updated yet: {problem}"
    return ""


def add_time_off(kind, start_text, end_text, today=None, db_path=db.DB_PATH):
    """Record time off and work it into the plan. Returns the message to
    show. Raises ValueError for a bad entry (nothing is saved then)."""
    today = today or date.today()
    kind, start, end = timeoff.validate(kind, start_text, end_text, today)
    period_id = db.add_time_off(kind, start.isoformat(), end.isoformat(),
                                today.isoformat(), db_path)
    period = {"kind": kind, "start_date": start.isoformat(),
              "end_date": end.isoformat()}
    extra = _rebuild_for_time_off(
        today, db_path, f"changed for time off ({timeoff.describe(period).split(':')[0].lower()})")
    return f"Saved: {timeoff.describe(period, today)}." + extra


def cancel_time_off(period_id, today=None, db_path=db.DB_PATH):
    """Remove a period and put its days back into the plan."""
    today = today or date.today()
    db.delete_time_off(period_id, db_path)
    return "Time off removed." + _rebuild_for_time_off(
        today, db_path, "changed (time off removed)")


SNAPSHOT_DAYS = 14          # how long an Undo stays available


def undo_info(today=None, db_path=db.DB_PATH):
    """The saved snapshot ({'created_at', 'summary', 'date'}) while an Undo
    is still on offer, otherwise None (and an old snapshot is thrown away)."""
    today = today or date.today()
    snap = db.get_plan_snapshot(db_path)
    if snap is None:
        return None
    made = date.fromisoformat(snap["created_at"])
    if (today - made).days > SNAPSHOT_DAYS:
        db.delete_plan_snapshot(db_path)
        return None
    snap["date"] = made
    return snap


def undo_plan(db_path=db.DB_PATH):
    """Bring back the plan saved before the last change. Returns False when
    there is nothing to undo."""
    if not db.restore_plan_snapshot(db_path):
        return False
    link_logs_to_workouts(db_path)
    return True


def maintain_upkeep(today=None, db_path=db.DB_PATH):
    """
    A maintenance plan has no end, so it is built a few months at a time.
    When fewer than four weeks are left, extend it. Does nothing for race
    plans, when the plan follows another goal, or when fitness is unknown.
    Returns True if the plan was extended.
    """
    today = today or date.today()
    target = goals.active_target(db_path, today)
    if target["kind"] != "maintain" or plan_mismatch(today, db_path):
        return False
    weeks = db.get_plan_weeks(db_path)
    if not weeks or plan_goal_id(db_path) != target["goal"]["id"]:
        return False
    end = date.fromisoformat(weeks[-1]["start_date"]) + timedelta(days=7)
    if (end - today).days >= 28:
        return False
    try:
        generate_and_apply(today, db_path, snapshot=False)
    except ValueError:
        return False
    return True


# ---------------------------------------------------------------------------
# Weekly setup: long run day and number of run days, one week at a time
# ---------------------------------------------------------------------------
def _plan_vdot(profile, db_path, target=None):
    """
    The fitness score the saved plan was built from. Weekly setup uses THIS,
    not your newest fitness, so rearranging a week never changes its paces
    behind your back (paces only change when you rebuild the plan, or later
    when the app updates your paces on its own). Plans saved before this was tracked fall
    back to your current fitness.
    """
    if profile.get("plan_vdot"):
        return profile["plan_vdot"]
    if profile.get("vdot"):
        return profile["vdot"]
    summary = fitness.fitness_summary(
        results.fitness_results(db_path),
        target["goal_seconds"] if target else None,
        target["miles"] if target else None)
    if not summary["has_data"]:
        raise ValueError("Add a race result on the Best Times tab first.")
    return summary["vdot"]


def _week_row(week_number, db_path):
    weeks = db.get_plan_weeks(db_path)
    for week in weeks:
        if week["week_number"] == week_number:
            return week, len(weeks)
    raise ValueError("That week isn't in the plan yet. Generate the plan "
                     "first.")


def validate_week_setup(week_number, long_day, run_days, today=None,
                        db_path=db.DB_PATH):
    """
    Check that a weekly setup can be applied. Raises ValueError with a
    friendly message if not. Rules:
      * race week is fixed; weeks already over can't be changed
      * the new long run can't land on a day that has already passed
      * ...or on a day you've edited or completed (it would be skipped)
    """
    today = today or date.today()
    if long_day not in range(7):
        raise ValueError("Choose a long run day.")
    if run_days not in (None, 4, 5, 6):
        raise ValueError("Run days must be Automatic, 4, 5 or 6.")

    week, total = _week_row(week_number, db_path)
    if _has_race_week(today, db_path) and week_number == total:
        raise ValueError("Race week is fixed, so it can't be changed.")
    start = date.fromisoformat(week["start_date"])
    if start + timedelta(days=6) < today:
        raise ValueError("That week is already over.")
    long_date = start + timedelta(days=long_day)
    if long_date < today:
        raise ValueError(f"{long_date:%A %b %d} has already passed. Choose a "
                         "long run day from today onward.")
    if long_date.isoformat() in frozen_dates(today, db_path):
        raise ValueError(f"{long_date:%A %b %d} is a day you edited or "
                         "already completed, so a long run can't go there.")


def _has_race_week(today, db_path):
    """True when the plan ends with a race week that is fixed."""
    target = goals.active_target(db_path, today)
    return target["kind"] == "race"


def _weeks_for_setup(week_number, apply_to_later, today, db_path):
    """The week itself, plus every later week except race week if asked."""
    _, total = _week_row(week_number, db_path)
    last = total - 1 if _has_race_week(today, db_path) else total
    last = last if apply_to_later else week_number
    return list(range(week_number, last + 1))


def _proposed_overrides(week_number, long_day, run_days, apply_to_later,
                        today, db_path):
    """
    Existing setups plus the proposed ones. Returns (overrides, changed,
    skipped): `skipped` lists (week, reason) for later weeks that could not
    take the change (the chosen week itself must pass or this raises).
    """
    validate_week_setup(week_number, long_day, run_days, today, db_path)
    overrides = dict(db.get_week_setups(db_path))
    changed, skipped = [], []
    for number in _weeks_for_setup(week_number, apply_to_later, today,
                                   db_path):
        try:
            if number != week_number:
                validate_week_setup(number, long_day, run_days, today,
                                    db_path)
        except ValueError as error:
            skipped.append((number, str(error)))
            continue
        overrides[number] = {"long_day": long_day, "run_days": run_days}
        changed.append(number)
    return overrides, changed, skipped


def preview_week_setup(week_number, long_day, run_days=None,
                       apply_to_later=False, today=None, db_path=db.DB_PATH):
    """
    Show what a weekly setup WOULD do, without saving anything.
    Returns a list of 7 dicts for the chosen week (date, workout_type,
    distance_miles, description, kept) where kept=True means the day is
    frozen, so what's already there stays. Raises ValueError if the setup
    isn't allowed.
    """
    today = today or date.today()
    profile = db.get_profile(db_path)
    target = goals.active_target(db_path, today)
    overrides, _, _ = _proposed_overrides(
        week_number, long_day, run_days, apply_to_later, today, db_path)
    plan = _build_plan(target, _plan_vdot(profile, db_path, target), db_path,
                       today, overrides=overrides)
    frozen = frozen_dates(today, db_path)
    saved = {w["date"]: w for w in db.get_workouts(db_path=db_path)}
    result = []
    for workout in plan[week_number - 1]["workouts"]:
        kept = workout["date"] in frozen
        shown = saved[workout["date"]] if kept and workout["date"] in saved \
            else workout
        result.append({"date": workout["date"],
                       "workout_type": shown["workout_type"],
                       "distance_miles": shown["distance_miles"],
                       "description": shown["description"],
                       "kept": kept})
    return result


def apply_week_setup(week_number, long_day, run_days=None,
                     apply_to_later=False, today=None, db_path=db.DB_PATH):
    """
    Save a weekly setup and rearrange the plan to match.

    Only the future, untouched days are rearranged (the same frozen-day rules
    as any rebuild). Paces stay as they were. The choice is remembered, so
    rebuilding the plan later keeps it.

    With apply_to_later=True the same choice is also applied to every later
    week except race week; later weeks that can't take it are skipped.
    Returns {"weeks_changed": [...], "weeks_skipped": [(week, reason), ...]}.
    Raises ValueError (and saves nothing) if the setup isn't allowed.
    """
    today = today or date.today()
    profile = db.get_profile(db_path)
    target = goals.active_target(db_path, today)
    overrides, changed, skipped = _proposed_overrides(
        week_number, long_day, run_days, apply_to_later, today, db_path)

    # Build first: if the generator objects (e.g. two long runs in a row),
    # nothing has been saved yet.
    plan = _build_plan(target, _plan_vdot(profile, db_path, target), db_path,
                       today, overrides=overrides)

    for number in changed:
        db.set_week_setup(number, long_day, run_days, db_path)
    apply_plan(plan, today=today, db_path=db_path)
    return {"weeks_changed": changed, "weeks_skipped": skipped}


# ---------------------------------------------------------------------------
# Connecting logged runs to planned workouts
# ---------------------------------------------------------------------------
def link_logs_to_workouts(db_path=db.DB_PATH):
    """
    Decide which logged run counts as each planned workout, and save the link.

    For every planned workout, the candidates are the runs logged on its date
    that aren't already counted for a different workout. The CLOSEST one wins
    (same kind of run first, then nearest in miles; see runlog.closeness). If
    you log two runs one day, the closer one is "what you did" and the other
    is shown as an extra. A planned run day accepts any kind of run, so a
    tempo you planned and an easy run you did still counts as that day's run.

    Safe to call as often as you like: it only changes links that should
    change. Returns how many workouts gained or changed their link.
    """
    workouts = db.get_workouts(db_path=db_path)
    logs = {log["id"]: log for log in db.get_run_logs(db_path=db_path)}
    ids = {w["id"] for w in workouts}
    # Logs tied to a workout that no longer exists are free again.
    for log in logs.values():
        if log["workout_id"] is not None and log["workout_id"] not in ids:
            db.update_run_log(log["id"], db_path=db_path, workout_id=None)
            log["workout_id"] = None

    changed = 0
    for workout in sorted(workouts, key=lambda w: (w["date"], w["id"])):
        candidates = [log for log in logs.values()
                      if log["workout_id"] in (None, workout["id"])]
        best = runlog.best_log_for_workout(workout, candidates)
        for log in logs.values():
            if log["workout_id"] == workout["id"] and log is not best:
                db.update_run_log(log["id"], db_path=db_path, workout_id=None)
                log["workout_id"] = None
        if best is not None and best["workout_id"] != workout["id"]:
            db.update_run_log(best["id"], db_path=db_path,
                              workout_id=workout["id"])
            best["workout_id"] = workout["id"]
            changed += 1
    return changed


def completed_workout_ids(db_path=db.DB_PATH):
    """Ids of planned workouts that have a logged run attached."""
    return {log["workout_id"] for log in db.get_run_logs(db_path=db_path)
            if log["workout_id"] is not None}


# ---------------------------------------------------------------------------
# Editing single days
# ---------------------------------------------------------------------------
def _get_workout(workout_id, db_path):
    for workout in db.get_workouts(db_path=db_path):
        if workout["id"] == workout_id:
            return workout
    raise ValueError("That workout no longer exists.")


def edit_workout(workout_id, fields, db_path=db.DB_PATH):
    """
    Save edited fields (from planedit.validate_workout_edit). The workout is
    flagged as hand-edited, so regenerating the plan will leave it alone.
    """
    _get_workout(workout_id, db_path)           # raises if it's gone
    db.update_workout(workout_id, db_path=db_path, **fields)
    link_logs_to_workouts(db_path)


def make_rest_day(workout_id, db_path=db.DB_PATH):
    """Turn a day into a rest day (this is what 'delete' does)."""
    _get_workout(workout_id, db_path)
    if workout_id in completed_workout_ids(db_path):
        raise ValueError("That workout is already completed, so it can't "
                         "be removed.")
    db.update_workout(workout_id, db_path=db_path, workout_type="rest",
                      distance_miles=None, target_pace_secs=None,
                      description="Rest day.")


def swap_workouts(id_a, id_b, db_path=db.DB_PATH):
    """
    Exchange what's planned on two days (each keeps its own date). Both are
    flagged as hand-edited. Completed workouts can't be moved.
    """
    a = _get_workout(id_a, db_path)
    b = _get_workout(id_b, db_path)
    completed = completed_workout_ids(db_path)
    if id_a in completed or id_b in completed:
        raise ValueError("A completed workout can't be moved.")
    db.update_workout(id_a, db_path=db_path,
                      **{field: b[field] for field in PLAN_FIELDS})
    db.update_workout(id_b, db_path=db_path,
                      **{field: a[field] for field in PLAN_FIELDS})
    link_logs_to_workouts(db_path)
