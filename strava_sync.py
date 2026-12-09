"""
strava_sync.py - Bring your runs in from Strava automatically.

How it works (the short version):
  * Once, you make a free "API application" on Strava's site for your own use
    and paste its two keys into the app's Strava page, then press Connect and
    approve on Strava. Strava hands back a token the app keeps in your
    database. Nothing is sent anywhere except to Strava.
  * About every 15 minutes (and whenever you press "Sync now") the app asks Strava
    for your recent activities and adds EVERY one to your Training Log:
    runs (Run, Trail Run, Virtual Run) as runs, and everything else as
    "Strength" (weights, CrossFit, HIIT, Pilates) or
    "Cross-training" (rides, swims, walks, hikes, yoga, Strava's generic
    "Workout"...). Non-run workouts are
    logged with no distance (their time and heart rate are kept, and the
    sport and distance go in the notes), so they never count as running miles.
  * Which one counts for the plan is decided later (plan_store.
    link_logs_to_workouts): the closest to each planned workout. The others
    stay in the Training Log only.
  * Every activity is remembered by its Strava id, so nothing is added twice,
    and a workout you delete is never added back.
  * The first sync after this feature arrived goes back over your first
    window once more to pick up the cross-training and strength activities that
    used to be skipped (see `other_backfill_done`).
  * It never edits your plan directly. New runs feed the same fitness checks
    as any logged run, and the plan then updates itself (see plan_changes.py).

Temperature: Strava does not know the weather (and a watch's own sensor reads
high from body heat), so for each run the app takes the start place and local
start time Strava recorded and asks a free weather-history service (see
weather_lookup.py) what the air temperature was. Runs from this week that are
missing a temperature are filled in on every sync. A temperature you typed
yourself is never replaced. A run with no GPS (a treadmill) has no place to
look up, so it is left without a temperature (about 75 F indoors counts as no
adjustment). Only when a lookup was possible but failed does the Log page ask
you for a temperature ("Add temp").

This file talks to Strava but has no web-page code. Every call to Strava goes
through one small function (`fetch`) so the tests can swap in a pretend Strava
and never touch the internet.
"""

import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

import activity_import
import db
import plan_store
import weather_lookup

AUTHORIZE_URL = "https://www.strava.com/oauth/authorize"
TOKEN_URL = "https://www.strava.com/oauth/token"
DEAUTH_URL = "https://www.strava.com/oauth/deauthorize"
ACTIVITIES_URL = "https://www.strava.com/api/v3/athlete/activities"

# "activity:read_all" also lets the app see runs you set to "Only You".
SCOPES = "read,activity:read_all"

# Activity kinds that count as running (Strava's "sport_type").
RUN_KINDS = {"Run", "TrailRun", "VirtualRun"}

# Non-run activities. Everything that is not a run is logged as "cross"
# (cross-training) unless it is one of these, which are logged as "strength".
# Yoga and Strava's generic "Workout" are deliberately NOT here: they are
# cross-training.
STRENGTH_KINDS = {"WeightTraining", "Crossfit",
                  "HighIntensityIntervalTraining", "Pilates"}
MIN_OTHER_SECONDS = 120   # shorter recordings are almost always accidents
MAX_OTHER_SECONDS = 24 * 3600
DUPLICATE_SECONDS = 600   # a hand-logged workout this close in time is the same one

# Strava's "workout_type" for runs: 0 normal, 1 race, 2 long run, 3 workout.
WORKOUT_RACE, WORKOUT_LONG, WORKOUT_SESSION = 1, 2, 3

OVERLAP_DAYS = 3          # look a little before the last sync (late uploads)
PAGE_SIZE = 100
MAX_PAGES = 10            # at most 1000 activities in one sync
SYNC_EVERY_SECONDS = 900   # every 15 minutes (about 96 checks a day; Strava allows 1,000)
START_DAY_CHOICES = (14, 30, 90, 180, 365)

_lock = threading.Lock()        # one sync at a time (button + background)


class StravaProblem(Exception):
    """Something went wrong talking to Strava; the message says what, in plain
    words. `reconnect` is True when you need to connect again."""

    def __init__(self, message, reconnect=False):
        super().__init__(message)
        self.reconnect = reconnect


# ---------------------------------------------------------------------------
# talking to Strava
# ---------------------------------------------------------------------------
def fetch(url, data=None, token=None):
    """
    Ask Strava something and return its answer as a dict or list.
    `data` (a dict) makes it a POST (used to log in); `token` is sent as
    "Authorization: Bearer ...". This is the only function that touches the
    internet, so tests replace it.
    """
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    request = urllib.request.Request(url, data=body)
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    request.add_header("Accept", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=30) as reply:
            return json.loads(reply.read().decode("utf-8") or "null")
    except urllib.error.HTTPError as error:
        if error.code == 429:
            raise StravaProblem("Strava says too many requests were made. "
                                "It will try again later.") from None
        if error.code in (400, 401, 403):
            raise StravaProblem(
                "Strava didn't accept the login. Connect to Strava again "
                "(or check the Client ID and Secret).",
                reconnect=True) from None
        raise StravaProblem(f"Strava had a problem (error {error.code}). "
                            "It will try again later.") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise StravaProblem("Couldn't reach Strava (is the internet "
                            "connected?). It will try again later.") from None
    except ValueError:
        raise StravaProblem("Strava sent an answer I couldn't read.") from None


def authorize_url(client_id, redirect_uri, state):
    """The Strava page where you approve the connection."""
    query = urllib.parse.urlencode({
        "client_id": client_id, "response_type": "code",
        "redirect_uri": redirect_uri, "approval_prompt": "auto",
        "scope": SCOPES, "state": state})
    return f"{AUTHORIZE_URL}?{query}"


def _athlete_name(reply):
    athlete = (reply or {}).get("athlete") or {}
    name = f"{athlete.get('firstname') or ''} {athlete.get('lastname') or ''}"
    return name.strip() or "your Strava account"


def _save_tokens(reply, db_path):
    try:
        fields = {"access_token": reply["access_token"],
                  "refresh_token": reply["refresh_token"],
                  "expires_at": int(reply["expires_at"]),
                  "needs_reconnect": 0}
    except (KeyError, TypeError, ValueError):
        raise StravaProblem("Strava's answer was missing the login "
                            "details.") from None
    if reply.get("athlete"):
        fields["athlete_name"] = _athlete_name(reply)
    db.save_strava(db_path, **fields)


def connect_with_code(code, granted_scope, db_path, fetch=fetch):
    """Finish connecting: swap the one-time `code` Strava sent back for
    tokens. `granted_scope` is what you approved (you can untick things)."""
    link = db.get_strava(db_path)
    if not link["client_id"] or not link["client_secret"]:
        raise StravaProblem("Enter your Client ID and Secret first.")
    if granted_scope and "activity:read" not in granted_scope:
        raise StravaProblem(
            "Strava wasn't given permission to read your activities. Connect "
            "again and leave \"View data about your activities\" ticked.")
    reply = fetch(TOKEN_URL, data={
        "client_id": link["client_id"], "client_secret": link["client_secret"],
        "code": code, "grant_type": "authorization_code"})
    _save_tokens(reply, db_path)
    return db.get_strava(db_path)["athlete_name"]


def _fresh_token(db_path, now, fetch):
    """A working access token, refreshing it (they last 6 hours) if needed."""
    link = db.get_strava(db_path)
    if not link["refresh_token"]:
        raise StravaProblem("Not connected to Strava yet.", reconnect=True)
    if link["access_token"] and (link["expires_at"] or 0) > now + 120:
        return link["access_token"]
    reply = fetch(TOKEN_URL, data={
        "client_id": link["client_id"], "client_secret": link["client_secret"],
        "grant_type": "refresh_token", "refresh_token": link["refresh_token"]})
    _save_tokens(reply, db_path)
    return db.get_strava(db_path)["access_token"]


def disconnect(db_path, fetch=fetch):
    """Forget the login (and tell Strava, if we can). The keys stay so you can
    connect again; already-imported runs stay in your log."""
    link = db.get_strava(db_path)
    if link["access_token"]:
        try:
            fetch(DEAUTH_URL, data={"access_token": link["access_token"]})
        except StravaProblem:
            pass                       # forgetting it here is what matters
    db.save_strava(db_path, access_token=None, refresh_token=None,
                   expires_at=None, athlete_name=None, oauth_state=None,
                   needs_reconnect=0)


# ---------------------------------------------------------------------------
# turning a Strava activity into a run
# ---------------------------------------------------------------------------
def _kind(activity):
    return activity.get("sport_type") or activity.get("type") or ""


def convert(activity, today):
    """
    One Strava activity -> (run dict, "") or (None, reason).
    reason is "not_run" (a ride, walk...) or "unusable" (missing or odd
    numbers). The run dict has the same shape as the file importers make
    (date, miles, seconds, hr, title, type, source, temp).
    """
    if _kind(activity) not in RUN_KINDS:
        return None, "not_run"
    local = str(activity.get("start_date_local") or
                activity.get("start_date") or "")[:10]
    try:
        day = date.fromisoformat(local)
        miles = float(activity["distance"]) / activity_import.METERS_PER_MILE
        seconds = float(activity["moving_time"])
    except (ValueError, KeyError, TypeError):
        return None, "unusable"
    hr = activity.get("average_heartrate")
    run = activity_import._make_run(
        day, miles, seconds, hr if isinstance(hr, (int, float)) else None,
        activity.get("name"), "Strava", today, None)
    if run is None:
        return None, "unusable"
    marked = activity.get("workout_type")
    if marked == WORKOUT_RACE:
        run["type"] = "race"
    elif marked == WORKOUT_LONG:
        run["type"] = "long"
    # Strava's "workout" (3) could be tempo or intervals; the title decides
    # (done already by _make_run), and unclear ones stay easy.
    run["latlng"] = _start_place(activity)
    run["start_local"] = _start_time(activity)
    return run, ""


def _sport_words(kind):
    """'WeightTraining' -> 'Weight training'."""
    words = "".join(f" {c.lower()}" if c.isupper() else c
                    for c in kind).strip()
    return words[:1].upper() + words[1:]


def convert_other(activity, today):
    """
    A Strava activity that is NOT a run (a ride, swim, walk, weights...) ->
    a run-like dict with type "cross" or "strength" and NO distance (so it never
    adds running miles), or None when it can't be used (no time, in the
    future, absurd length). The sport and its distance go in the title/notes.
    """
    kind = _kind(activity)
    if not kind or kind in RUN_KINDS:
        return None
    local = str(activity.get("start_date_local") or
                activity.get("start_date") or "")[:10]
    try:
        day = date.fromisoformat(local)
        seconds = float(activity.get("moving_time")
                        or activity.get("elapsed_time") or 0)
    except (ValueError, TypeError):
        return None
    if day > today or not MIN_OTHER_SECONDS <= seconds <= MAX_OTHER_SECONDS:
        return None
    hr = activity.get("average_heartrate")
    hr = int(round(hr)) if isinstance(hr, (int, float)) and 30 <= hr <= 230 \
        else None
    sport = _sport_words(kind)
    try:
        miles = float(activity.get("distance") or 0) / activity_import.METERS_PER_MILE
    except (ValueError, TypeError):
        miles = 0.0
    detail = f"{sport}, {miles:.1f} mi" if miles >= 0.1 else sport
    name = (activity.get("name") or "").strip()
    title = (f"{name} ({detail})" if name and name.lower() != sport.lower()
             else detail)[:120]
    return {"date": day.isoformat(), "miles": 0.0, "seconds": int(seconds),
            "hr": hr, "title": title,
            "type": "strength" if kind in STRENGTH_KINDS else "cross",
            "source": "Strava", "temp": None, "latlng": None,
            "start_local": _start_time(activity)}


def _already_logged_by_hand(other, logged):
    """True when you already typed in this workout yourself (same day, same
    kind, about the same length), so Strava's copy isn't added twice."""
    return any(l["date"] == other["date"]
               and l["workout_type"] == other["type"]
               and not l.get("strava_id")
               and abs((l["duration_seconds"] or 0) - other["seconds"])
               <= DUPLICATE_SECONDS
               for l in logged)


def _start_place(activity):
    """(latitude, longitude) where the activity started, or None (no GPS)."""
    place = activity.get("start_latlng")
    try:
        lat, lng = float(place[0]), float(place[1])
    except (TypeError, ValueError, IndexError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lng <= 180) or (lat, lng) == (0, 0):
        return None
    return lat, lng


def _start_time(activity):
    """The local clock time the activity started, as '2026-11-17T07:15:00', or
    None. (Strava's start_date_local ends in a Z, but it is wall-clock time.)"""
    moment = weather_lookup.parse_local_time(
        activity.get("start_date_local") or "")
    if moment is None or len(str(activity.get("start_date_local"))) < 16:
        return None
    return moment.isoformat()


# ---------------------------------------------------------------------------
# the sync
# ---------------------------------------------------------------------------
def _fetch_activities(token, after, fetch):
    """Every activity since `after` (epoch seconds), page by page."""
    found = []
    for page in range(1, MAX_PAGES + 1):
        query = urllib.parse.urlencode({"after": int(after), "page": page,
                                        "per_page": PAGE_SIZE})
        batch = fetch(f"{ACTIVITIES_URL}?{query}", token=token)
        if not isinstance(batch, list):
            raise StravaProblem("Strava sent an answer I couldn't read.")
        found.extend(a for a in batch if isinstance(a, dict))
        if len(batch) < PAGE_SIZE:
            break
    return found


def _summary(added, dupes, others, odd, weather=None, extra_work=()):
    parts = []
    if added:
        miles = sum(r["miles"] for r in added)
        parts.append(f"{len(added)} run{'s' if len(added) != 1 else ''} "
                     f"({miles:.1f} mi)")
    if extra_work:
        n = len(extra_work)
        parts.append(f"{n} cross-training or strength workout"
                     f"{'s' if n != 1 else ''}")
    text = (f"Added {' and '.join(parts)} from Strava." if parts
            else "No new workouts on Strava.")
    extra = []
    if dupes:
        extra.append(f"{dupes} already in your log")
    if others:
        extra.append(f"{others} activit{'ies' if others != 1 else 'y'} "
                     "ignored (too short to count)")
    if odd:
        extra.append(f"{odd} run{'s' if odd != 1 else ''} with odd numbers "
                     "skipped")
    if weather and weather["filled"]:
        n = weather["filled"]
        extra.append(f"temperature added to {n} run{'s' if n != 1 else ''} "
                     "from weather data")
    if weather and weather["failed"]:
        n = weather["failed"]
        extra.append(f"couldn't get the temperature for {n} run"
                     f"{'s' if n != 1 else ''} (add it on the Log page)")
    if extra:
        text += " " + "; ".join(extra) + "."
    return text


# Titles the importer gave to Strava's generic "Workout" activities:
# "Workout", "Morning workout (Workout)" or "Name (Workout, 1.2 mi)". The
# sport is always the last thing in brackets (or the whole title), so this
# cannot match a weights session that merely has "workout" in its name.
_GENERIC_WORKOUT_TITLE = re.compile(
    r"^Workout$|\(Workout(, \d+(\.\d+)? mi)?\)$")


def recategorize_generic_workouts(db_path):
    """
    One-time fix for workouts imported before Strava's generic "Workout" became
    cross-training: those were saved as Strength. Changes them (only ones that
    came from Strava, with that sport in their title) to Cross-training and
    re-checks which log counts for each planned day. Returns how many changed.
    """
    changed = 0
    for log in db.get_run_logs(db_path=db_path):
        if (log.get("strava_id") and log["workout_type"] == "strength"
                and _GENERIC_WORKOUT_TITLE.search(log["notes"] or "")):
            db.update_run_log(log["id"], db_path=db_path,
                              workout_type="cross")
            changed += 1
    if changed:
        plan_store.link_logs_to_workouts(db_path)
    return changed


def sync(db_path, today=None, now=None, fetch=fetch,
         weather_fetch=weather_lookup.fetch):
    """
    Look for new runs on Strava and add them to the log, then fill in the
    temperature of new runs and of this week's runs that don't have one.
    Returns {"added": [run dicts], "others": [cross/strength dicts],
    "temps": n, "no_temp": n, "message": text}.
    Raises StravaProblem when it can't (the problem is also saved so the
    Strava page can show it). Safe to call from a button and from the
    background timer at the same time: one waits for the other.
    """
    today = today or date.today()
    now = int(now if now is not None else time.time())
    with _lock:
        link = db.get_strava(db_path)
        db.save_strava(db_path, last_attempt_epoch=now)
        if not link.get("workout_recat_done"):
            recategorize_generic_workouts(db_path)
            db.save_strava(db_path, workout_recat_done=1)
        try:
            token = _fresh_token(db_path, now, fetch)
            if link["last_sync_epoch"]:
                after = link["last_sync_epoch"] - OVERLAP_DAYS * 86400
            else:
                after = now - (link["start_days"] or 30) * 86400
            if not link.get("other_backfill_done"):
                # One-time catch-up: look back over the first window again
                # for the non-run activities that used to be skipped.
                after = min(after, now - (link["start_days"] or 30) * 86400)
            activities = _fetch_activities(token, max(after, 0), fetch)
        except StravaProblem as problem:
            db.save_strava(db_path, last_message=str(problem),
                           needs_reconnect=1 if problem.reconnect else 0)
            raise

        seen = db.strava_seen([a.get("id") for a in activities
                               if a.get("id") is not None], db_path)
        logged = db.get_run_logs(db_path=db_path)
        added, extra_work, dupes, others, odd = [], [], 0, 0, 0
        done_ids = []
        catching_up = not link.get("other_backfill_done")
        have_ids = {l["strava_id"] for l in logged if l.get("strava_id")}
        # Oldest first, so the log fills in the order the runs happened.
        for activity in sorted(activities,
                               key=lambda a: str(a.get("start_date") or "")):
            strava_id = activity.get("id")
            if strava_id is None or strava_id in have_ids:
                continue
            # Non-run activities were all marked "seen" (and skipped) before
            # they were imported; during the one-time catch-up they are
            # looked at again. Anything else seen is left alone.
            is_run = _kind(activity) in RUN_KINDS
            if strava_id in seen and (is_run or not catching_up):
                continue
            done_ids.append(strava_id)
            run, reason = convert(activity, today)
            if run is None:
                if reason == "not_run":
                    other = convert_other(activity, today)
                    if other is None:
                        others += 1                  # too short, or odd
                    elif _already_logged_by_hand(other, logged):
                        dupes += 1
                    else:
                        db.add_run_log(
                            other["date"], other["type"], 0.0,
                            other["seconds"], avg_hr=other["hr"],
                            notes=other["title"] or None, db_path=db_path,
                            strava_id=strava_id,
                            start_local=other["start_local"],
                            weather_status="indoor")   # nothing to look up
                        logged.append({"date": other["date"],
                                       "workout_type": other["type"],
                                       "duration_seconds": other["seconds"],
                                       "distance_miles": 0.0,
                                       "strava_id": strava_id})
                        extra_work.append(other)
                else:
                    odd += 1
                continue
            if activity_import.is_duplicate(run, logged):
                dupes += 1
                continue
            place = run.get("latlng")
            db.add_run_log(
                run["date"], run["type"], run["miles"], run["seconds"],
                avg_hr=run["hr"], notes=run["title"] or None,
                db_path=db_path, strava_id=strava_id,
                start_lat=place[0] if place else None,
                start_lng=place[1] if place else None,
                start_local=run.get("start_local"),
                weather_status="pending" if place else "indoor")
            logged.append({"date": run["date"],
                           "distance_miles": run["miles"],
                           "workout_type": run["type"],
                           "duration_seconds": run["seconds"],
                           "strava_id": strava_id})
            added.append(run)
        db.mark_strava_seen(done_ids, db_path)
        if catching_up:
            db.save_strava(db_path, other_backfill_done=1)
        if added or extra_work:
            plan_store.link_logs_to_workouts(db_path)
        weather = fill_temperatures(db_path, today, now, token, fetch,
                                    weather_fetch)
        message = _summary(added, dupes, others, odd, weather, extra_work)
        db.save_strava(db_path, last_sync_epoch=now, last_message=message,
                       needs_reconnect=0)
        return {"added": added, "others": extra_work,
                "temps": weather["filled"],
                "no_temp": weather["failed"], "message": message}


# ---------------------------------------------------------------------------
# temperatures from the weather service
# ---------------------------------------------------------------------------
def _monday(day):
    return day - timedelta(days=day.weekday())


def _wants_weather(log, monday):
    """True for a Strava run with no temperature that should be looked up:
    one that just came in, or any from this week (including ones that failed
    before, so a bad moment doesn't stick). Never a run you gave a
    temperature, and never a treadmill run."""
    if not log.get("strava_id") or log.get("temp_f") is not None:
        return False
    status = log.get("weather_status")
    if status in ("indoor", "ok", "manual"):
        return False
    return status == "pending" or log["date"] >= monday.isoformat()


def _places_from_strava(db_path, logs, monday, token, fetch):
    """This week's imported runs saved before places were kept have no start
    place. Ask Strava for this week's activities again and fill them in.
    Runs Strava has no GPS for become "indoor". Never raises."""
    need = {l["strava_id"]: l for l in logs
            if l["weather_status"] is None and l.get("start_lat") is None}
    if not need:
        return
    after = datetime.combine(monday - timedelta(days=1), datetime.min.time())
    try:
        activities = _fetch_activities(
            token, int(after.replace(tzinfo=timezone.utc).timestamp()), fetch)
    except StravaProblem:
        return                              # try again at the next sync
    by_id = {a.get("id"): a for a in activities}
    for strava_id, log in need.items():
        activity = by_id.get(strava_id)
        if activity is None:
            continue                        # Strava no longer lists it
        place = _start_place(activity)
        fields = {"start_local": _start_time(activity)}
        if place:
            fields.update(start_lat=place[0], start_lng=place[1],
                          weather_status="pending")
        else:
            fields["weather_status"] = "indoor"
        db.update_run_log(log["id"], db_path=db_path, **fields)
        log.update(fields)


def fill_temperatures(db_path, today, now, token, fetch,
                      weather_fetch=weather_lookup.fetch):
    """
    Give every Strava run that is missing a temperature the air temperature at
    its start place and time. Covers runs that just came in and every Strava run
    from this week. Only blanks are filled. Returns
    {"filled": n, "failed": n} and never raises.
    """
    monday = _monday(today)
    logs = [l for l in db.get_run_logs(db_path=db_path)
            if _wants_weather(l, monday)]
    if not logs:
        return {"filled": 0, "failed": 0}
    _places_from_strava(db_path, logs, monday, token, fetch)
    filled = failed = 0
    service_down = False
    for log in logs:
        if log.get("weather_status") == "indoor" or log.get("start_lat") is None:
            continue
        if service_down:                       # don't wait on every run
            db.update_run_log(log["id"], db_path=db_path,
                              weather_status="failed")
            failed += 1
            continue
        try:
            temp = weather_lookup.run_temperature(
                log["start_lat"], log["start_lng"], log.get("start_local"),
                log["duration_seconds"], today=today, fetch=weather_fetch)
        except weather_lookup.WeatherProblem as problem:
            service_down = not problem.quiet
            db.update_run_log(log["id"], db_path=db_path,
                              weather_status="failed")
            failed += 1
            continue
        except Exception:                       # pragma: no cover - safety net
            service_down = True
            db.update_run_log(log["id"], db_path=db_path,
                              weather_status="failed")
            failed += 1
            continue
        # Re-check: you may have typed a temperature while this was running.
        current = [l for l in db.get_run_logs(db_path=db_path)
                   if l["id"] == log["id"]]
        if not current or current[0]["temp_f"] is not None:
            continue
        db.update_run_log(log["id"], db_path=db_path, temp_f=temp,
                          temp_source="weather", weather_status="ok")
        filled += 1
    return {"filled": filled, "failed": failed}


# ---------------------------------------------------------------------------
# the automatic check
# ---------------------------------------------------------------------------
def is_due(link, now, every=SYNC_EVERY_SECONDS):
    """True when automatic syncing is on, Strava is connected and 15 minutes
    have passed since the last try (so a failure isn't retried every minute)."""
    if not link["refresh_token"] or not link["auto_sync"]:
        return False
    if link["needs_reconnect"]:
        return False
    return now - (link["last_attempt_epoch"] or 0) >= every


def sync_if_due(db_path, now=None, fetch=fetch, every=SYNC_EVERY_SECONDS):
    """Sync only when it is time. Returns the sync() result, or None. Never
    raises: a failure is saved for the Strava page to show."""
    now = int(now if now is not None else time.time())
    try:
        if not is_due(db.get_strava(db_path), now, every):
            return None
        return sync(db_path, now=now, fetch=fetch)
    except StravaProblem:
        return None
    except Exception:                   # pragma: no cover - safety net
        return None


def start_background(db_path, check_every=60):
    """Start a background thread that calls sync_if_due every minute (cheap: it only reads the database unless 15 minutes have passed) for
    as long as the app runs. Returns the thread."""
    def loop():
        while True:
            sync_if_due(db_path)
            time.sleep(check_every)

    thread = threading.Thread(target=loop, name="strava-sync", daemon=True)
    thread.start()
    return thread
