"""
preview_plan.py - Print the generated training plan in the terminal.

This only PRINTS the plan. It does not save anything or change your database,
so you can run it as often as you like while we tune the plan.

Usage (from the project folder):
    python preview_plan.py                  summary table, then every day
    python preview_plan.py --summary        just the one-line-per-week table
    python preview_plan.py > my_plan.txt    save the output to a text file

Optional settings to experiment with:
    --start-miles 14   --peak-miles 35   --long-cap 11
    --long-day sun     --run-days 5      --vdot 32.0
By default your fitness comes from your Best Times; if none are
entered yet, a 5:00 marathon is used as the example.
"""

import argparse
from datetime import date

import config
import db
import fitness
import plan_generator as pg

DAY_CODES = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4,
             "sat": 5, "sun": 6}
TYPE_LABELS = {"easy": "Easy", "long": "Long", "tempo": "Tempo",
               "intervals": "Intervals", "race": "RACE", "strength": "Strength",
               "cross": "Cross", "rest": "Rest"}


def get_fitness(vdot_override):
    """Return (vdot, explanation) from the override, the database, or a default."""
    if vdot_override:
        return vdot_override, f"VDOT {vdot_override:.1f} (set on command line)"
    results = db.get_best_times()
    summary = fitness.fitness_summary(results, config.GOAL_TIME_SECONDS)
    if summary["has_data"]:
        source = summary["source"]
        return summary["vdot"], (
            f"VDOT {summary['vdot']:.1f}, from your {source['distance_label']} "
            f"{fitness.format_time(source['time_seconds'])}")
    example = fitness.vdot_from_performance(
        5 * 3600, fitness.DISTANCES["Marathon"])
    return example, (f"VDOT {example:.1f} (example: a 5:00 marathon; add "
                     "real results on the Best Times tab)")


def print_summary(plan):
    print("WEEK  STARTS      PHASE      MILES  LONG RUN  RUN DAYS")
    print("-" * 56)
    for week in plan:
        long_run = max((w["distance_miles"] or 0) for w in week["workouts"]
                       if w["workout_type"] in ("long", "race"))
        start = date.fromisoformat(week["start_date"]).strftime("%b %d")
        flag = "  (cutback)" if week["is_cutback"] else ""
        print(f"{week['week_number']:>3}   {start:<10}  {week['phase']:<9} "
              f"{week['target_miles']:>6.1f}  {long_run:>7.1f}  "
              f"{week['run_days']:>6}{flag}")


def print_details(plan):
    for week in plan:
        start = date.fromisoformat(week["start_date"]).strftime("%b %d")
        print(f"\nWEEK {week['week_number']}  ({start})  "
              f"{week['phase'].upper()}  {week['target_miles']:.1f} miles"
              f"{'  [cutback]' if week['is_cutback'] else ''}")
        for workout in week["workouts"]:
            day = date.fromisoformat(workout["date"])
            miles = workout["distance_miles"]
            miles_text = f"{miles:>4.1f} mi" if miles else "       "
            print(f"  {pg.WEEKDAY_NAMES[day.weekday()]} {day.strftime('%b %d')}"
                  f"  {TYPE_LABELS[workout['workout_type']]:<9}{miles_text}  "
                  f"{workout['description']}")


def main():
    parser = argparse.ArgumentParser(description="Preview the training plan.")
    parser.add_argument("--summary", action="store_true",
                        help="show only the one-line-per-week table")
    parser.add_argument("--start-miles", type=float, default=pg.START_MILES)
    parser.add_argument("--peak-miles", type=float, default=pg.PEAK_MILES)
    parser.add_argument("--long-cap", type=float, default=pg.LONG_RUN_CAP)
    parser.add_argument("--long-day", choices=DAY_CODES, default="sat")
    parser.add_argument("--run-days", type=int, choices=(4, 5, 6))
    parser.add_argument("--vdot", type=float)
    args = parser.parse_args()

    db.init_db()
    profile = config.ensure_default_profile()
    vdot, fitness_note = get_fitness(args.vdot)

    plan = pg.generate_plan(
        profile["plan_start_date"], profile["race_date"], vdot,
        profile["goal_time_seconds"],
        start_miles=args.start_miles, peak_miles=args.peak_miles,
        long_run_cap=args.long_cap, long_day=DAY_CODES[args.long_day],
        run_days=args.run_days)

    print(f"{profile['race_name']} - {profile['race_date']}")
    print(f"Goal: {fitness.format_time(profile['goal_time_seconds'])}")
    print(f"Fitness used for paces: {fitness_note}")
    print(f"Plan: {len(plan)} weeks starting {profile['plan_start_date']}\n")

    print_summary(plan)
    if not args.summary:
        print_details(plan)


if __name__ == "__main__":
    main()
