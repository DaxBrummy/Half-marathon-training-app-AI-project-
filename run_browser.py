"""
run_browser.py - Searching, sorting and totalling your past runs (no web code).

The Training Log page is mostly for LOOKING at what you have run: filter by
type or time period, search the notes, sort by date, distance or pace, and see
totals. This file does that work on the list of logged runs, so it can be
tested without a web page.

Totals count running miles only: cross-training and strength sessions are
shown in the list but their distance is not added to your running miles.
"""

from datetime import date, timedelta

import runlog

PAGE_SIZE = 20

PERIODS = [("all", "All time"), ("week", "This week"),
           ("30", "Last 30 days"), ("month", "This month"),
           ("year", "This year")]
SORTS = [("newest", "Newest first"), ("oldest", "Oldest first"),
         ("longest", "Longest first"), ("fastest", "Fastest pace first")]
KINDS = [("all", "All types")] + list(runlog.WORKOUT_TYPES.items())

DEFAULTS = {"kind": "all", "period": "all", "sort": "newest", "q": ""}


def parse_filters(args):
    """The filters in the page address (?kind=long&period=30...), with
    anything unknown or missing replaced by its default."""
    found = dict(DEFAULTS)
    if args.get("kind") in dict(KINDS):
        found["kind"] = args["kind"]
    if args.get("period") in dict(PERIODS):
        found["period"] = args["period"]
    if args.get("sort") in dict(SORTS):
        found["sort"] = args["sort"]
    found["q"] = (args.get("q") or "").strip()[:80]
    return found


def is_default(filters):
    return all(filters[key] == value for key, value in DEFAULTS.items())


def is_running(log):
    """True for a run that counts toward running miles."""
    return (log["workout_type"] not in runlog.NO_DISTANCE_TYPES
            and bool(log["distance_miles"]))


def _since(period, today):
    if period == "week":
        return runlog.week_start(today)
    if period == "30":
        return today - timedelta(days=29)
    if period == "month":
        return today.replace(day=1)
    if period == "year":
        return today.replace(month=1, day=1)
    return None


def filter_logs(logs, filters, today):
    """The logs that match the type, period and search words."""
    since = _since(filters["period"], today)
    words = filters["q"].lower().split()
    kept = []
    for log in logs:
        if filters["kind"] != "all" and log["workout_type"] != filters["kind"]:
            continue
        if since is not None and log["date"] < since.isoformat():
            continue
        if words:
            haystack = " ".join([
                log.get("notes") or "",
                runlog.WORKOUT_TYPES.get(log["workout_type"], ""),
                log["date"]]).lower()
            if not all(word in haystack for word in words):
                continue
        kept.append(log)
    return kept


def _pace(log):
    miles = log["distance_miles"]
    return log["duration_seconds"] / miles if miles else float("inf")


def sort_logs(logs, order):
    """Sorted copy. Ties keep newest first."""
    newest = sorted(logs, key=lambda l: (l["date"], l["id"]), reverse=True)
    if order == "oldest":
        return list(reversed(newest))
    if order == "longest":
        return sorted(newest, key=lambda l: -(l["distance_miles"] or 0))
    if order == "fastest":
        return sorted(newest, key=_pace)
    return newest


def totals(logs):
    """{"runs", "miles", "seconds", "pace"}: the number of runs, their miles
    and time, and the average pace in seconds per mile (None with no runs)."""
    runs = [l for l in logs if is_running(l)]
    miles = sum(l["distance_miles"] for l in runs)
    seconds = sum(l["duration_seconds"] or 0 for l in runs)
    return {"runs": len(runs), "miles": miles, "seconds": seconds,
            "pace": seconds / miles if miles else None}


def period_tiles(logs, today):
    """The four headline totals at the top of the page, whatever the filters:
    [(label, totals)] for this week, the last 30 days, this year, all time."""
    monday = runlog.week_start(today).isoformat()
    thirty = (today - timedelta(days=29)).isoformat()
    january = today.replace(month=1, day=1).isoformat()
    return [("This week", totals([l for l in logs if l["date"] >= monday])),
            ("Last 30 days", totals([l for l in logs if l["date"] >= thirty])),
            ("This year", totals([l for l in logs if l["date"] >= january])),
            ("All time", totals(logs))]


def page_count(count, size=PAGE_SIZE):
    return max(1, -(-count // size))


def page_slice(logs, page, size=PAGE_SIZE):
    """(the logs on that page, the page number actually used)."""
    page = min(max(1, page), page_count(len(logs), size))
    return logs[(page - 1) * size:page * size], page


def page_of(logs, log_id, size=PAGE_SIZE):
    """Which page holds the run with this id, or None if it isn't in `logs`."""
    for index, log in enumerate(logs):
        if log["id"] == log_id:
            return index // size + 1
    return None


def month_label(day_text):
    """'2026-11-17' -> 'November 2026' (for the list's month headings)."""
    day = date.fromisoformat(day_text)
    return day.strftime("%B %Y")
