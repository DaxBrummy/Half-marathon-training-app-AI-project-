"""
ics.py - Turn planned workouts into an iCalendar (.ics) file.

Every event gets a stable ID made from its date, so adding the same week
again after the plan changed updates the events in most calendar apps
instead of creating duplicates. Times are "floating" (no time zone), which
calendars read as your own local time.

No web or database code in here; pass it workout dictionaries.
"""

from datetime import datetime, timedelta

import fitness
import planedit

PRODID = "-//Run Planner//Training plan//EN"
EPOCH = datetime(2026, 1, 1)
DEFAULT_START = "07:00"
ALARM_MINUTES = 30


def parse_start_time(text):
    """'7:30' or '07:30' -> (hour, minute). Raises ValueError."""
    try:
        hour, minute = (int(p) for p in (text or "").strip().split(":"))
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError
    except ValueError:
        raise ValueError("Enter the start time like 07:00 or 18:30.")
    return hour, minute


def escape(text):
    """Escape text for a calendar field (backslash, semicolon, comma, newline)."""
    out = text.replace(chr(92), chr(92) * 2)
    out = out.replace(";", chr(92) + ";").replace(",", chr(92) + ",")
    return out.replace("\r\n", chr(92) + "n").replace("\n", chr(92) + "n")


def fold(line):
    """Wrap a content line at 75 bytes, as the calendar format requires."""
    data = line.encode("utf-8")
    if len(data) <= 75:
        return line
    parts, current = [], b""
    limit = 75
    for char in line:
        piece = char.encode("utf-8")
        if len(current) + len(piece) > limit:
            parts.append(current)
            current, limit = b"", 74            # continuation lines start with a space
        current += piece
    parts.append(current)
    return "\r\n ".join(p.decode("utf-8") for p in parts)


def duration_minutes(workout):
    miles, pace = workout["distance_miles"], workout["target_pace_secs"]
    if miles and pace:
        minutes = miles * pace / 60
    elif miles:
        minutes = miles * 10
    else:
        minutes = 45
    return max(30, int(5 * round(minutes / 5)))


def summary(workout):
    label = planedit.PLAN_TYPES.get(workout["workout_type"],
                                    workout["workout_type"])
    if workout["workout_type"] == "race":
        label = "RACE"
    if workout["distance_miles"]:
        return f"{label}: {workout['distance_miles']:g} mi"
    return label


def description(workout):
    parts = [workout["description"] or ""]
    if workout["target_pace_secs"]:
        parts.append("Target pace: "
                     f"{fitness.format_pace(workout['target_pace_secs'])}/mi.")
    parts.append("Planned by Run Planner.")
    return " ".join(p for p in parts if p)


def event_lines(workout, start_time, now):
    hour, minute = parse_start_time(start_time)
    day = datetime.fromisoformat(workout["date"])
    start = day.replace(hour=hour, minute=minute)
    end = start + timedelta(minutes=duration_minutes(workout))
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    sequence = max(0, int((now.replace(tzinfo=None) - EPOCH).total_seconds() // 60))
    return [
        "BEGIN:VEVENT",
        f"UID:runplanner-{workout['date']}@run-planner.local",
        f"DTSTAMP:{stamp}",
        f"LAST-MODIFIED:{stamp}",
        f"SEQUENCE:{sequence}",
        f"DTSTART:{start.strftime('%Y%m%dT%H%M%S')}",
        f"DTEND:{end.strftime('%Y%m%dT%H%M%S')}",
        f"SUMMARY:{escape(summary(workout))}",
        f"DESCRIPTION:{escape(description(workout))}",
        "TRANSP:TRANSPARENT",
        "BEGIN:VALARM",
        "ACTION:DISPLAY",
        f"DESCRIPTION:{escape(summary(workout))}",
        f"TRIGGER:-PT{ALARM_MINUTES}M",
        "END:VALARM",
        "END:VEVENT",
    ]


def calendar_text(workouts, start_time=DEFAULT_START, now=None,
                  name="Run Planner"):
    """The whole .ics file for the given planned workouts. Rest days are
    left out."""
    now = now or datetime.utcnow()
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", f"PRODID:{PRODID}",
             "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
             f"X-WR-CALNAME:{escape(name)}"]
    for workout in sorted(workouts, key=lambda w: w["date"]):
        if workout["workout_type"] == "rest":
            continue
        lines += event_lines(workout, start_time, now)
    lines.append("END:VCALENDAR")
    return "\r\n".join(fold(line) for line in lines) + "\r\n"
