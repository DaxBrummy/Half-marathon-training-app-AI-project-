"""
activity_import.py - Read runs out of files exported from other apps.

Supported:
  * Strava      activities.csv (or the whole export .zip)
  * Garmin      the activities .csv from Garmin Connect's "Export CSV"
  * Apple Health  export.xml (or the whole export.zip)
  * any other .csv that has date, distance and time columns

Nothing here touches the database or the web: parse_upload() turns the bytes
of a file into a list of plain run dictionaries, and the web page shows them
for review before anything is saved.

Units used everywhere else in the app: miles, seconds.
"""

import csv
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

METERS_PER_MILE = 1609.344
KM_PER_MILE = 1.609344

MAX_CSV_BYTES = 60 * 1024 * 1024
MAX_XML_BYTES = 800 * 1024 * 1024
MAX_RUNS_SHOWN = 500

# Reasonable limits so a mistyped unit or a GPS glitch is not imported.
MIN_MILES, MAX_MILES = 0.1, 100.0
MIN_SECONDS = 60
FASTEST_PACE, SLOWEST_PACE = 180, 1800          # seconds per mile

DEFAULT_ZONE = "America/Denver"


class ImportProblem(ValueError):
    """The file could not be read; the message says why, in plain words."""


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
def _number(text):
    text = (text or "").strip().replace(",", "")
    if text in ("", "--", "-"):
        return None
    try:
        return float(text)
    except ValueError:
        return None


def parse_duration(text):
    """'1:02:03', '48:30', '00:48:30.5' or plain seconds ('2910') -> seconds."""
    text = (text or "").strip()
    if text in ("", "--"):
        return None
    if ":" not in text:
        value = _number(text)
        return int(round(value)) if value is not None else None
    try:
        parts = [float(p) for p in text.split(":")]
    except ValueError:
        return None
    seconds = 0.0
    for part in parts:
        seconds = seconds * 60 + part
    return int(round(seconds))


_DATE_FORMATS = ("%b %d, %Y, %I:%M:%S %p",      # Strava: Nov 14, 2026, 7:30:12 AM
                 "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M",
                 "%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M", "%m/%d/%Y",
                 "%Y-%m-%d")


def parse_datetime(text):
    """A date/time cell -> datetime (no time zone), or None."""
    text = (text or "").strip()
    for form in _DATE_FORMATS:
        try:
            return datetime.strptime(text, form)
        except ValueError:
            continue
    try:                                          # ISO with Z or an offset
        stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return stamp.replace(tzinfo=None)
    except ValueError:
        return None


def guess_type(title, miles):
    """Best guess at the workout type from the run's title and length. The
    review page lets you change it, which matters most for races."""
    name = (title or "").lower()
    if re.search(r"\brace\b|\bracing\b", name):
        return "race"
    if re.search(r"\btempo\b|threshold", name):
        return "tempo"
    if re.search(r"interval|repeats|\btrack\b|fartlek|\bspeed\b|\d+\s*x\s*\d+",
                 name):
        return "intervals"
    if re.search(r"\blong\b", name) or miles >= 10:
        return "long"
    return "easy"


def _usable(miles, seconds):
    if miles is None or seconds is None:
        return False
    if not MIN_MILES <= miles <= MAX_MILES or seconds < MIN_SECONDS:
        return False
    return FASTEST_PACE <= seconds / miles <= SLOWEST_PACE


def _make_run(day, miles, seconds, hr, title, source, today, since,
              temp_f=None):
    """One cleaned run dict, or None when it is out of range / unusable."""
    if day is None or day > today or (since and day < since):
        return None
    if not _usable(miles, seconds):
        return None
    hr = int(round(hr)) if hr and 30 <= hr <= 230 else None
    title = (title or "").strip()[:120]
    miles = round(miles, 2)
    if temp_f is not None and not -20 <= temp_f <= 120:
        temp_f = None                 # not a believable temperature
    return {"date": day.isoformat(), "miles": miles, "seconds": int(seconds),
            "hr": hr, "title": title, "type": guess_type(title, miles),
            "source": source, "temp": temp_f}


# ---------------------------------------------------------------------------
# CSV (Strava, Garmin, generic)
# ---------------------------------------------------------------------------
DATE_NAMES = ("activity date", "date", "start time", "start", "begin timestamp")
TYPE_NAMES = ("activity type", "type", "sport")
DIST_NAMES = ("distance", "distance (mi)", "distance (km)", "distance (miles)",
              "distance (m)")
TIME_NAMES = ("moving time", "time", "elapsed time", "duration", "total time")
HR_NAMES = ("average heart rate", "avg hr", "average hr", "avg heart rate")
TITLE_NAMES = ("activity name", "title", "name")


def _indices(header, names):
    wanted = set(names)
    return [i for i, h in enumerate(header) if h in wanted]


def _decode(raw):
    for encoding in ("utf-8-sig", "utf-16", "latin-1"):
        try:
            return raw.decode(encoding)
        except (UnicodeDecodeError, UnicodeError):
            continue
    raise ImportProblem("That file isn't readable text.")


def parse_csv(text, unit, zone, today, since):
    """-> (source name, runs, ignored_non_runs, unusable)"""
    try:
        rows = list(csv.reader(io.StringIO(text)))
    except csv.Error as problem:
        raise ImportProblem(f"That doesn't look like a CSV file ({problem}).")
    rows = [r for r in rows if any(c.strip() for c in r)]
    if len(rows) < 2:
        raise ImportProblem("The file has no rows of activities in it.")
    header = [h.strip().lower() for h in rows[0]]

    date_cols = _indices(header, DATE_NAMES)
    dist_cols = _indices(header, DIST_NAMES)
    time_cols = _indices(header, TIME_NAMES)
    if not date_cols or not dist_cols or not time_cols:
        raise ImportProblem(
            "I couldn't find date, distance and time columns. Use the "
            "activities.csv from your Strava export, the CSV from Garmin "
            "Connect, or a CSV with columns named Date, Distance and Time.")
    type_cols = _indices(header, TYPE_NAMES)
    hr_cols = _indices(header, HR_NAMES)
    title_cols = _indices(header, TITLE_NAMES)

    strava = ("activity date" in header and "activity type" in header
              and "moving time" in header)
    source = "Strava" if strava else (
        "Garmin" if "activity type" in header and "avg hr" in header
        else "CSV file")

    date_i = date_cols[0]
    # Strava lists Distance twice: kilometres (or miles) rounded, then exact
    # metres. Take the metres one. Elsewhere there is one Distance column.
    dist_i = dist_cols[-1]
    meters = strava and len(dist_cols) > 1
    label = header[dist_i]
    file_unit = unit
    if "(km)" in label:
        file_unit = "kilometers"
    elif "(mi" in label:
        file_unit = "miles"
    # Strava: moving time (the second "time" column) when there is one;
    # otherwise the first time-like column.
    time_i = (_indices(header, ("moving time",)) or time_cols)[0]
    hr_i = hr_cols[0] if hr_cols else None
    title_i = title_cols[0] if title_cols else None
    type_i = type_cols[0] if type_cols else None

    try:
        tz = ZoneInfo(zone or DEFAULT_ZONE)
    except Exception:
        raise ImportProblem(f"\"{zone}\" isn't a time zone name I know. "
                            "Use a name like America/Denver.")

    runs, ignored, unusable = [], 0, 0
    width = len(header)
    for row in rows[1:]:
        row = row + [""] * (width - len(row))
        if type_i is not None:
            kind = row[type_i].strip().lower()
            if "run" not in kind or "walk" in kind:
                ignored += 1
                continue
        stamp = parse_datetime(row[date_i])
        if stamp is None:
            unusable += 1
            continue
        if strava:           # Strava writes UTC; show the local calendar day
            stamp = (stamp.replace(tzinfo=timezone.utc)
                     .astimezone(tz).replace(tzinfo=None))
        value = _number(row[dist_i])
        if value is None:
            miles = None
        elif meters:
            miles = value / METERS_PER_MILE
        elif file_unit == "kilometers":
            miles = value / KM_PER_MILE
        else:
            miles = value
        seconds = parse_duration(row[time_i])
        hr = _number(row[hr_i]) if hr_i is not None else None
        title = row[title_i] if title_i is not None else ""
        run = _make_run(stamp.date(), miles, seconds, hr, title, source,
                        today, since)
        if run is None:
            # out of the date range is not "unusable"; count real problems
            if (since is None or stamp.date() >= since) and stamp.date() <= today:
                unusable += 1
            continue
        runs.append(run)
    return source, runs, ignored, unusable


# ---------------------------------------------------------------------------
# Apple Health export.xml
# ---------------------------------------------------------------------------
_TIME_UNITS = {"s": 1, "sec": 1, "min": 60, "hr": 3600, "h": 3600}
_DIST_UNITS = {"mi": 1.0, "km": 1 / KM_PER_MILE, "m": 1 / METERS_PER_MILE}


def _apple_distance(workout):
    """Miles for a <Workout> element, old or new style."""
    value, unit = workout.get("totalDistance"), workout.get("totalDistanceUnit")
    if value is None:
        for stat in workout.findall("WorkoutStatistics"):
            if stat.get("type") == "HKQuantityTypeIdentifierDistanceWalkingRunning":
                value, unit = stat.get("sum"), stat.get("unit")
    number = _number(value)
    factor = _DIST_UNITS.get((unit or "mi").lower())
    return None if number is None or factor is None else number * factor


def _apple_hr(workout):
    for stat in workout.findall("WorkoutStatistics"):
        if stat.get("type") == "HKQuantityTypeIdentifierHeartRate":
            return _number(stat.get("average"))
    return None


def _apple_temp(workout):
    """Air temperature in F recorded by Apple Watch for an outdoor workout
    (a <MetadataEntry key="HKWeatherTemperature" value="75 degF"/>), or None."""
    for entry in workout.findall("MetadataEntry"):
        if entry.get("key") != "HKWeatherTemperature":
            continue
        parts = (entry.get("value") or "").split()
        number = _number(parts[0]) if parts else None
        if number is None:
            return None
        unit = parts[1].lower() if len(parts) > 1 else "degf"
        if unit in ("degc", "c"):
            return round(number * 9 / 5 + 32, 1)
        return number if unit in ("degf", "f") else None
    return None


def parse_apple(stream, today, since):
    """stream: a file-like object with export.xml. -> (source, runs, ignored,
    unusable)"""
    runs, ignored, unusable = [], 0, 0
    try:
        for _event, element in ET.iterparse(stream, events=("end",)):
            if element.tag != "Workout":
                if element.tag in ("Record", "ActivitySummary", "Correlation"):
                    element.clear()          # a huge file stays small in memory
                continue
            if element.get("workoutActivityType") != "HKWorkoutActivityTypeRunning":
                ignored += 1
                element.clear()
                continue
            start = (element.get("startDate") or "")[:10]
            try:
                day = date.fromisoformat(start)
            except ValueError:
                unusable += 1
                element.clear()
                continue
            length = _number(element.get("duration"))
            factor = _TIME_UNITS.get((element.get("durationUnit") or "min").lower())
            seconds = length * factor if length is not None and factor else None
            run = _make_run(day, _apple_distance(element), seconds,
                            _apple_hr(element), "", "Apple Health", today,
                            since, temp_f=_apple_temp(element))
            if run is None:
                if (since is None or day >= since) and day <= today:
                    unusable += 1
            else:
                runs.append(run)
            element.clear()
    except ET.ParseError:
        raise ImportProblem("That XML file is damaged or isn't an Apple "
                            "Health export.")
    return "Apple Health", runs, ignored, unusable


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------
def _zip_member(archive):
    """Pick the file worth reading from an export .zip."""
    names = archive.namelist()
    lowered = {n.lower(): n for n in names}
    for wanted in ("activities.csv", "export.xml"):
        for low, real in lowered.items():
            if low.endswith("/" + wanted) or low == wanted:
                return real
    for low, real in lowered.items():
        if low.endswith((".csv", ".xml")) and not low.startswith("__macosx"):
            return real
    raise ImportProblem("That zip file doesn't contain activities.csv or "
                        "export.xml.")


def parse_upload(filename, raw, unit="miles", zone=DEFAULT_ZONE, today=None,
                 days_back=365):
    """
    Read an uploaded file. Returns a dict:
      source   "Strava", "Garmin", "Apple Health" or "CSV file"
      runs     list of {date, miles, seconds, hr, title, type, source},
               newest first, at most MAX_RUNS_SHOWN
      ignored  rows that were not runs (rides, walks...)
      unusable rows that looked like runs but had missing or odd numbers
      hidden   runs found beyond MAX_RUNS_SHOWN (not shown)
    days_back: how far back to read (None = everything in the file).
    Raises ImportProblem with a friendly message when it can't be read.
    """
    today = today or date.today()
    since = today - timedelta(days=days_back) if days_back else None
    name = (filename or "").lower()
    if not raw:
        raise ImportProblem("Choose a file first.")

    if name.endswith(".zip") or raw[:2] == b"PK":
        try:
            archive = zipfile.ZipFile(io.BytesIO(raw))
        except zipfile.BadZipFile:
            raise ImportProblem("That zip file is damaged.")
        member = _zip_member(archive)
        info = archive.getinfo(member)
        limit = MAX_XML_BYTES if member.lower().endswith(".xml") else MAX_CSV_BYTES
        if info.file_size > limit:
            raise ImportProblem("That file inside the zip is too large.")
        with archive.open(member) as inner:
            if member.lower().endswith(".xml"):
                result = parse_apple(inner, today, since)
            else:
                result = parse_csv(_decode(inner.read()), unit, zone, today,
                                   since)
    else:
        head = raw[:2048].lstrip().lower()
        if name.endswith(".xml") or head.startswith((b"<?xml", b"<healthdata")):
            if b"<!entity" in raw[:200000].lower():
                raise ImportProblem("That XML file has features I won't "
                                    "read for safety.")
            result = parse_apple(io.BytesIO(raw), today, since)
        else:
            if len(raw) > MAX_CSV_BYTES:
                raise ImportProblem("That CSV file is too large.")
            result = parse_csv(_decode(raw), unit, zone, today, since)

    source, runs, ignored, unusable = result
    runs.sort(key=lambda r: (r["date"], r["seconds"]), reverse=True)
    hidden = max(0, len(runs) - MAX_RUNS_SHOWN)
    return {"source": source, "runs": runs[:MAX_RUNS_SHOWN],
            "ignored": ignored, "unusable": unusable, "hidden": hidden}


def is_duplicate(run, logged):
    """True when an already-logged run (same day, nearly the same distance)
    exists. `logged` is a list of run_log dicts for that day or all days."""
    for log in logged:
        if (log["date"] == run["date"]
                and abs((log["distance_miles"] or 0) - run["miles"]) <= 0.05):
            return True
    return False
