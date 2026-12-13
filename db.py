"""
db.py - Database layer for the half marathon training app.

This file is the ONLY place that talks to the database. The rest of the app
(plan generator, screens, etc.) calls the functions here instead of writing
SQL themselves. That keeps things tidy and easy to test.

How storage works (conventions used everywhere in this app):
  * SQLite is a database that lives in a single file on your computer
    (half_marathon.db). Python includes it in the standard library as the
    `sqlite3` module, so nothing extra needs to be installed.
  * Dates are stored as text in ISO format: "2026-11-16".
  * Times/durations are stored as whole SECONDS (a 2:00:00 half = 7200).
  * Paces are stored as SECONDS PER MILE (9:09/mile = 549).
  * Distances are stored in MILES.
"""

import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

# The database file sits next to this script, in the project folder.
DB_PATH = Path(__file__).parent / "half_marathon.db"


# ---------------------------------------------------------------------------
# Schema: one CREATE TABLE statement per table in the spec.
# "IF NOT EXISTS" means running this again later never wipes existing data.
# ---------------------------------------------------------------------------
SCHEMA = """
-- One row only (id is always 1): race info, goal, and current fitness estimate.
CREATE TABLE IF NOT EXISTS profile (
    id                INTEGER PRIMARY KEY CHECK (id = 1),
    race_name         TEXT    NOT NULL,
    race_date         TEXT    NOT NULL,
    goal_time_seconds INTEGER NOT NULL,
    plan_start_date   TEXT    NOT NULL,
    vdot              REAL,           -- your CURRENT fitness estimate (Best Times)
    plan_vdot         REAL            -- fitness the saved PLAN was built from
);

-- Training goals: a race to train for, or "maintain my fitness". Which one
-- drives the training plan is decided by goals.py (the soonest race that is
-- a half marathon or longer, otherwise the soonest race, otherwise a
-- maintenance goal).
CREATE TABLE IF NOT EXISTS goals (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    name                TEXT    NOT NULL,
    kind                TEXT    NOT NULL CHECK (kind IN ('race', 'maintain')),
    distance_label      TEXT,           -- race goals: "Marathon", "Custom", ...
    distance_miles      REAL,           -- race goals only
    race_date           TEXT,           -- race goals only
    goal_time_seconds   INTEGER,        -- optional (NULL = just finish/PR)
    target_weekly_miles REAL,           -- maintenance goals: NULL = suggest
    downhill            INTEGER NOT NULL DEFAULT 0,   -- net-downhill course
    plan_start          TEXT,           -- Monday the plan began (set when built)
    start_miles         REAL,           -- weekly miles the plan began at
    status              TEXT    NOT NULL DEFAULT 'active'
                        CHECK (status IN ('active', 'archived')),
    created_at          TEXT    NOT NULL
);

-- Personal bests / race results at any distance.
CREATE TABLE IF NOT EXISTS best_times (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    distance_label TEXT    NOT NULL,   -- e.g. "5K", "Half Marathon"
    distance_miles REAL    NOT NULL,
    time_seconds   INTEGER NOT NULL,
    date           TEXT    NOT NULL,
    notes          TEXT
);

-- One row per training week.
CREATE TABLE IF NOT EXISTS plan_weeks (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    week_number   INTEGER NOT NULL UNIQUE,   -- 1 to 23
    start_date    TEXT    NOT NULL,          -- the Monday of that week
    phase         TEXT    NOT NULL,          -- recovery/base/build/peak/taper
    target_miles  REAL    NOT NULL,
    long_run_day  INTEGER,                   -- 0=Monday ... 6=Sunday; chosen weekly
    run_days      INTEGER                    -- how many days to run (4-6)
);

-- Planned workouts. is_edited = 1 means I changed it by hand, so the plan
-- generator must not overwrite it later.
CREATE TABLE IF NOT EXISTS workouts (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_week_id       INTEGER NOT NULL REFERENCES plan_weeks(id) ON DELETE CASCADE,
    date               TEXT    NOT NULL,
    workout_type       TEXT    NOT NULL,     -- easy/long/tempo/intervals/cross/strength/rest
    distance_miles     REAL,
    target_pace_secs   INTEGER,              -- seconds per mile
    description        TEXT,
    is_edited          INTEGER NOT NULL DEFAULT 0
);

-- Completed workouts. workout_id is optional: an unplanned run has none.
CREATE TABLE IF NOT EXISTS run_logs (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    workout_id       INTEGER REFERENCES workouts(id) ON DELETE SET NULL,
    date             TEXT    NOT NULL,
    workout_type     TEXT    NOT NULL,
    distance_miles   REAL    NOT NULL,
    duration_seconds INTEGER NOT NULL,
    avg_hr           INTEGER,                -- average heart rate (optional)
    notes            TEXT
);

-- Fueling details for a long run (linked to its run log).
CREATE TABLE IF NOT EXISTS fueling_logs (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    run_log_id        INTEGER NOT NULL REFERENCES run_logs(id) ON DELETE CASCADE,
    carbs_per_hour_g  REAL,
    gels_taken        INTEGER,
    first_fuel_minute INTEGER,               -- minutes into the run
    fluids_oz         REAL,
    used_electrolytes INTEGER NOT NULL DEFAULT 0,
    gi_rating         TEXT NOT NULL DEFAULT 'none'
                      CHECK (gi_rating IN ('none', 'mild', 'severe')),
    notes             TEXT,
    -- Added later so a log can be edited and recalculated later:
    carbs_per_gel_g   REAL,                  -- grams of carbs in one gel
    drink_carbs_g     REAL,                  -- total carbs from sports drink
    product           TEXT,                  -- gel / drink brand and flavour
    change_note       TEXT                   -- "what I'd change next time"
);

-- A fueling amount (grams of carbs per hour) chosen by hand for one planned
-- run. Kept by DATE, not by workout id, so rebuilding the plan remembers it.
CREATE TABLE IF NOT EXISTS fuel_overrides (
    run_date       TEXT    PRIMARY KEY,
    carbs_per_hour INTEGER NOT NULL
);

-- Weekly setup choices: which day is the long run, and how many
-- days to run. run_days NULL means "automatic". Kept in their own table so
-- that rebuilding the plan remembers them.
CREATE TABLE IF NOT EXISTS week_setups (
    week_number INTEGER PRIMARY KEY,
    long_day    INTEGER NOT NULL CHECK (long_day BETWEEN 0 AND 6),
    run_days    INTEGER CHECK (run_days IS NULL OR run_days BETWEEN 4 AND 6)
);

-- Suggested plan changes waiting for my approval.
CREATE TABLE IF NOT EXISTS proposals (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at   TEXT NOT NULL,
    trigger_type TEXT NOT NULL,              -- new_best_time/missed_workouts/high_hr/fueling
    reason       TEXT NOT NULL,              -- plain-English explanation
    before_json  TEXT,                       -- what the plan looks like now
    after_json   TEXT,                       -- what it would look like if approved
    status       TEXT NOT NULL DEFAULT 'pending'
                 CHECK (status IN ('pending', 'approved', 'rejected')),
    resolved_at  TEXT
);

-- Changes the app made to the plan on its own (new fitness, missed runs...).
-- snapshot_json is the whole plan as it was BEFORE the change, so the change
-- can be reverted; it is emptied for old rows (see trim_plan_change_snapshots).
CREATE TABLE IF NOT EXISTS plan_changes (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at    TEXT NOT NULL,
    change_key    TEXT NOT NULL,             -- e.g. "fitness:31.5"; never repeated
    trigger_type  TEXT NOT NULL,             -- new_best_time/missed_workouts/high_hr
    title         TEXT NOT NULL,
    reason        TEXT NOT NULL,
    before_json   TEXT,                      -- {"lines": [...]} how the plan was
    after_json    TEXT,                      -- {"lines": [...]} how it is now
    result        TEXT,                      -- one sentence on what was done
    snapshot_json TEXT,                      -- the plan before the change
    status        TEXT NOT NULL DEFAULT 'applied'
                  CHECK (status IN ('applied', 'reverted')),
    reverted_at   TEXT,
    seen          INTEGER NOT NULL DEFAULT 0 -- 1 once you have opened the page
);

-- Runs read from an uploaded file, held while the person reviews them
-- Deleted once saved or after a day.
CREATE TABLE IF NOT EXISTS import_staging (
    token      TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    source     TEXT NOT NULL,
    data_json  TEXT NOT NULL
);

-- The link to Strava (one row, id = 1). The keys are the ones you create on
-- Strava's site for your own use; the tokens are what Strava hands back when
-- you approve. They never leave this computer except to go back to Strava.
CREATE TABLE IF NOT EXISTS strava_connection (
    id               INTEGER PRIMARY KEY CHECK (id = 1),
    client_id        TEXT,
    client_secret    TEXT,
    access_token     TEXT,
    refresh_token    TEXT,
    expires_at       INTEGER,                -- when the access token ends (epoch)
    athlete_name     TEXT,
    start_days       INTEGER NOT NULL DEFAULT 30,   -- first sync looks this far back
    auto_sync        INTEGER NOT NULL DEFAULT 1,
    oauth_state      TEXT,                   -- one-time value while connecting
    last_sync_epoch  INTEGER,                -- last SUCCESSFUL sync
    last_attempt_epoch INTEGER,
    last_message     TEXT,
    needs_reconnect  INTEGER NOT NULL DEFAULT 0,
    other_backfill_done INTEGER NOT NULL DEFAULT 0, -- cross-training catch-up ran
    workout_recat_done  INTEGER NOT NULL DEFAULT 0  -- generic Workouts moved to cross-training
);

-- Every Strava activity the sync has looked at (runs it added, other
-- activities it ignored, runs it skipped as duplicates), so a run you delete
-- later is never added again.
CREATE TABLE IF NOT EXISTS strava_seen (
    strava_id INTEGER PRIMARY KEY
);

-- Days off (sick, traveling...) that the plan works around.
CREATE TABLE IF NOT EXISTS time_off (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    kind       TEXT NOT NULL,                 -- sick / travel / break
    start_date TEXT NOT NULL,
    end_date   TEXT NOT NULL,
    created_at TEXT NOT NULL
);

-- One saved copy of the plan from just before it last changed (a switch to
-- another goal, a rebuild...), so the change can be undone.
CREATE TABLE IF NOT EXISTS plan_snapshots (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,                -- ISO date
    summary    TEXT NOT NULL,                -- e.g. 'switched to "Spring 10K"'
    data_json  TEXT NOT NULL
);
"""


# ---------------------------------------------------------------------------
# Connection helper
# ---------------------------------------------------------------------------
@contextmanager
def connect(db_path=DB_PATH):
    """
    Open the database, hand it to the caller, then save and close it.

    Use it like:   with connect() as conn:
                       conn.execute(...)

    If anything inside the `with` block raises an error, all of its changes
    are undone (rolled back) so the database is never left half-updated.
    """
    conn = sqlite3.connect(db_path)
    # Row lets us read columns by name (row["date"]) instead of position.
    conn.row_factory = sqlite3.Row
    # SQLite ignores FOREIGN KEY rules unless you turn them on per connection.
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# Columns added to a table after its first release. init_db adds any that an
# older database file is missing (CREATE TABLE IF NOT EXISTS can't do this).
ADDED_COLUMNS = {
    "profile": {"plan_vdot": "REAL", "plan_goal_id": "INTEGER",
                "goals_migrated": "INTEGER NOT NULL DEFAULT 0",
                "calendar_time": "TEXT",       # start time for calendar events
                "calendar_week": "TEXT",       # latest Monday added or skipped
                "calendar_reminder": "INTEGER NOT NULL DEFAULT 1",
                # your carbs-per-hour fueling goal and how the plan uses it
                # (see fueling.py); blank = the defaults
                "fuel_goal": "INTEGER",
                "fuel_mode": "TEXT",
                # fitness points the weekly score has added to (or taken
                # from) your fitness when the plan's paces were last built
                # (see scoring.py); blank = none
                "score_offset": "REAL"},
    "fueling_logs": {"carbs_per_gel_g": "REAL", "drink_carbs_g": "REAL",
                     "product": "TEXT", "change_note": "TEXT"},
    # Air temperature (degrees F) when the run or race happened; optional.
    # weather_adjust.py uses it so days hotter than 75 F or colder than 50 F don't lower fitness.
    # strava_id: set when the Strava sync added the run (a hint, never required).
    # start_lat/start_lng/start_local: where and when (local clock) a Strava run
    # started, kept so its temperature can be looked up (weather_lookup.py).
    # temp_source: "weather" when temp_f came from the weather service (blank
    # when you typed it). weather_status: blank = not looked at yet, "pending" =
    # has a start place and waits for a lookup, "ok" = found, "failed" = the
    # lookup didn't work (the Log page then asks you), "indoor" = no GPS so
    # nothing to look up (treadmill).
    "run_logs": {"temp_f": "REAL", "strava_id": "INTEGER",
                 "start_lat": "REAL", "start_lng": "REAL",
                 "start_local": "TEXT", "temp_source": "TEXT",
                 "weather_status": "TEXT"},
    "best_times": {"temp_f": "REAL"},
    # other_backfill_done: 1 once the Strava sync has caught up on the
    # cross-training and strength activities it used to ignore.
    # workout_recat_done: 1 once earlier "Workout" imports were moved from
    # Strength to Cross-training.
    "strava_connection": {"other_backfill_done": "INTEGER NOT NULL DEFAULT 0",
                          "workout_recat_done": "INTEGER NOT NULL DEFAULT 0"},
    # pace_gain: how much faster than the current-fitness paces this week's
    # targets are (a fraction, see pace_progress.py); base_vdot: the fitness
    # those paces were built from. Used so a rebuild continues the climb.
    "plan_weeks": {"pace_gain": "REAL", "base_vdot": "REAL"},
}


def init_db(db_path=DB_PATH):
    """
    Create all tables if they don't exist yet. Safe to call every launch.
    It also upgrades database files made by earlier steps: new tables are
    added by the schema above, and new columns on existing tables are added
    with ALTER TABLE, using the ADDED_COLUMNS list.
    """
    with connect(db_path) as conn:
        conn.executescript(SCHEMA)
        for table, columns in ADDED_COLUMNS.items():
            existing = {row["name"] for row in
                        conn.execute(f"PRAGMA table_info({table})")}
            for name, column_type in columns.items():
                if name not in existing:
                    conn.execute(
                        f"ALTER TABLE {table} ADD COLUMN {name} {column_type}")


def _rows_to_dicts(rows):
    """Turn sqlite3.Row objects into plain dicts (easier to work with)."""
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# profile
# ---------------------------------------------------------------------------
def save_profile(race_name, race_date, goal_time_seconds, plan_start_date,
                 vdot=None, db_path=DB_PATH):
    """
    Create the single profile row, or update it if it exists. (An update
    leaves plan_vdot alone, so re-saving your race details never forgets
    which fitness the plan was built from.)
    """
    with connect(db_path) as conn:
        conn.execute(
            """INSERT INTO profile
               (id, race_name, race_date, goal_time_seconds, plan_start_date, vdot)
               VALUES (1, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET
                   race_name = excluded.race_name,
                   race_date = excluded.race_date,
                   goal_time_seconds = excluded.goal_time_seconds,
                   plan_start_date = excluded.plan_start_date,
                   vdot = excluded.vdot""",
            (race_name, race_date, goal_time_seconds, plan_start_date, vdot),
        )


def _ensure_profile_row(conn):
    """A fresh install has no profile row (the first goal is added on the
    Goals page), but the plan's bookkeeping (fitness, which goal it follows,
    calendar settings) lives there. Make an empty one, marked as already
    migrated so it is not mistaken for an old race profile."""
    conn.execute(
        "INSERT OR IGNORE INTO profile (id, race_name, race_date, "
        "goal_time_seconds, plan_start_date, goals_migrated) "
        "VALUES (1, '', '', 0, '', 1)")


def get_calendar_settings(db_path=DB_PATH):
    """{'time': 'HH:MM', 'week': ISO Monday or None, 'reminder': bool}."""
    with connect(db_path) as conn:
        row = conn.execute(
            "SELECT calendar_time, calendar_week, calendar_reminder "
            "FROM profile WHERE id = 1").fetchone()
    if row is None:
        return {"time": "07:00", "week": None, "reminder": True}
    return {"time": row["calendar_time"] or "07:00",
            "week": row["calendar_week"],
            "reminder": bool(row["calendar_reminder"])}


def save_calendar_settings(db_path=DB_PATH, **fields):
    """Change any of time, week, reminder."""
    columns = {"time": "calendar_time", "week": "calendar_week",
               "reminder": "calendar_reminder"}
    with connect(db_path) as conn:
        _ensure_profile_row(conn)
        for key, value in fields.items():
            conn.execute(f"UPDATE profile SET {columns[key]} = ? WHERE id = 1",
                         (int(value) if key == "reminder" else value,))


def get_fuel_goal(db_path=DB_PATH):
    """
    {'goal': carbs per hour or None, 'mode': 'gradual' | 'exact' or None}.
    None means "not chosen": fueling.py then uses its defaults.
    """
    with connect(db_path) as conn:
        row = conn.execute(
            "SELECT fuel_goal, fuel_mode FROM profile WHERE id = 1").fetchone()
    if row is None:
        return {"goal": None, "mode": None}
    return {"goal": row["fuel_goal"], "mode": row["fuel_mode"]}


def save_fuel_goal(goal, mode, db_path=DB_PATH):
    """Remember the fueling goal (g of carbs per hour) and the mode."""
    with connect(db_path) as conn:
        _ensure_profile_row(conn)
        conn.execute("UPDATE profile SET fuel_goal = ?, fuel_mode = ? "
                     "WHERE id = 1", (goal, mode))


def get_fuel_overrides(db_path=DB_PATH):
    """Fueling amounts chosen by hand for single runs: {'2027-02-27': 70}."""
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT run_date, carbs_per_hour FROM fuel_overrides").fetchall()
    return {r["run_date"]: r["carbs_per_hour"] for r in rows}


def set_fuel_override(run_date, carbs_per_hour, db_path=DB_PATH):
    """Use this many g/h for the run on this date (replaces an earlier one)."""
    with connect(db_path) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO fuel_overrides (run_date, carbs_per_hour) "
            "VALUES (?, ?)", (run_date, carbs_per_hour))


def delete_fuel_override(run_date, db_path=DB_PATH):
    """Go back to the plan's own amount for the run on this date."""
    with connect(db_path) as conn:
        conn.execute("DELETE FROM fuel_overrides WHERE run_date = ?",
                     (run_date,))


def delete_old_fuel_overrides(before_date, db_path=DB_PATH):
    """Forget amounts for runs before this date (they can't matter any more)."""
    with connect(db_path) as conn:
        conn.execute("DELETE FROM fuel_overrides WHERE run_date < ?",
                     (before_date,))


def get_profile(db_path=DB_PATH):
    """Return the profile as a dict, or None if it hasn't been saved yet."""
    with connect(db_path) as conn:
        row = conn.execute("SELECT * FROM profile WHERE id = 1").fetchone()
    return dict(row) if row else None


def update_vdot(vdot, db_path=DB_PATH):
    """Store the current fitness estimate on the profile."""
    with connect(db_path) as conn:
        _ensure_profile_row(conn)
        conn.execute("UPDATE profile SET vdot = ? WHERE id = 1", (vdot,))


def set_plan_vdot(vdot, db_path=DB_PATH):
    """Remember which fitness score the saved plan's paces were built from."""
    with connect(db_path) as conn:
        _ensure_profile_row(conn)
        conn.execute("UPDATE profile SET plan_vdot = ? WHERE id = 1", (vdot,))


def set_score_offset(offset, db_path=DB_PATH):
    """Remember how far the weekly score has moved the plan's fitness score
    away from your real fitness (0 = not at all)."""
    with connect(db_path) as conn:
        _ensure_profile_row(conn)
        conn.execute("UPDATE profile SET score_offset = ? WHERE id = 1",
                     (offset,))


# ---------------------------------------------------------------------------
# best_times
# ---------------------------------------------------------------------------
def add_best_time(distance_label, distance_miles, time_seconds, date,
                  notes=None, db_path=DB_PATH, temp_f=None):
    """Add a race result (temp_f: race-time temperature in F, optional).
    Returns the new row's id."""
    with connect(db_path) as conn:
        cur = conn.execute(
            """INSERT INTO best_times
               (distance_label, distance_miles, time_seconds, date, notes,
                temp_f)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (distance_label, distance_miles, time_seconds, date, notes,
             temp_f),
        )
        return cur.lastrowid


def get_best_times(db_path=DB_PATH):
    """All results, newest first."""
    with connect(db_path) as conn:
        rows = conn.execute("SELECT * FROM best_times ORDER BY date DESC").fetchall()
    return _rows_to_dicts(rows)


def delete_best_time(best_time_id, db_path=DB_PATH):
    with connect(db_path) as conn:
        conn.execute("DELETE FROM best_times WHERE id = ?", (best_time_id,))


# ---------------------------------------------------------------------------
# plan_weeks
# ---------------------------------------------------------------------------
def add_plan_week(week_number, start_date, phase, target_miles,
                  long_run_day=None, run_days=None, db_path=DB_PATH,
                  pace_gain=None, base_vdot=None):
    """Add one training week. Returns the new row's id."""
    with connect(db_path) as conn:
        cur = conn.execute(
            """INSERT INTO plan_weeks
               (week_number, start_date, phase, target_miles, long_run_day,
                run_days, pace_gain, base_vdot)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (week_number, start_date, phase, target_miles, long_run_day,
             run_days, pace_gain, base_vdot),
        )
        return cur.lastrowid


# Weeks of an OLD plan (one built for an earlier goal) are kept so their past
# workouts stay in your history, but they are renumbered to ARCHIVE_OFFSET
# plus their old number so they never collide with the current plan.
ARCHIVE_OFFSET = 1000


def get_plan_weeks(db_path=DB_PATH, include_archived=False):
    """The current plan's weeks in order (week 1 first)."""
    query = "SELECT * FROM plan_weeks "
    if not include_archived:
        query += f"WHERE week_number < {ARCHIVE_OFFSET} "
    with connect(db_path) as conn:
        rows = conn.execute(query + "ORDER BY week_number").fetchall()
    return _rows_to_dicts(rows)


def archive_plan(db_path=DB_PATH):
    """
    Retire the current plan (used when the plan switches to a new goal):
    its weeks move out of the way, its past and frozen workouts stay in your
    history, and the weekly setups (which belong to the old plan) are
    cleared. Returns the number of weeks archived.
    """
    with connect(db_path) as conn:
        count = conn.execute(
            f"SELECT COUNT(*) FROM plan_weeks WHERE week_number < {ARCHIVE_OFFSET}"
        ).fetchone()[0]
        # Offset each old plan a further step so repeated switches never clash.
        step = conn.execute(
            "SELECT COALESCE(MAX(week_number), 0) FROM plan_weeks"
        ).fetchone()[0]
        base = max(ARCHIVE_OFFSET, (step // ARCHIVE_OFFSET + 1) * ARCHIVE_OFFSET)
        conn.execute(
            "UPDATE plan_weeks SET week_number = week_number + ? "
            f"WHERE week_number < {ARCHIVE_OFFSET}", (base,))
        conn.execute("DELETE FROM week_setups")
        conn.execute("DELETE FROM fuel_overrides")   # they belonged to that plan
    return count


def update_plan_week(plan_week_id, db_path=DB_PATH, **fields):
    """
    Change fields on a week, e.g. update_plan_week(3, long_run_day=6).
    Only these columns may be changed (protects against typos).
    """
    allowed = {"phase", "target_miles", "long_run_day", "run_days",
               "pace_gain", "base_vdot"}
    _update_row("plan_weeks", plan_week_id, fields, allowed, db_path)


def delete_plan_week(plan_week_id, db_path=DB_PATH):
    """Delete one plan week (and any workouts still attached to it)."""
    with connect(db_path) as conn:
        conn.execute("DELETE FROM plan_weeks WHERE id = ?", (plan_week_id,))


SNAPSHOT_TABLES = ("plan_weeks", "workouts", "week_setups")


def _capture_plan(conn):
    """The plan as plain data: every week and workout, the weekly setups,
    which goal and fitness it was built for, and which logged runs are tied
    to which workout. None when there is no plan."""
    data = {t: _rows_to_dicts(conn.execute(f"SELECT * FROM {t}"))
            for t in SNAPSHOT_TABLES}
    if not data["plan_weeks"]:
        return None
    profile = conn.execute(
        "SELECT plan_goal_id, plan_vdot, vdot, score_offset "
        "FROM profile WHERE id = 1"
    ).fetchone()
    data["profile"] = dict(profile) if profile else {}
    data["links"] = {
        str(r["id"]): r["workout_id"] for r in conn.execute(
            "SELECT id, workout_id FROM run_logs "
            "WHERE workout_id IS NOT NULL")}
    return data


def _restore_plan(conn, data):
    """Put the plan back the way _capture_plan saved it. Logged runs are
    never touched, except that they are tied back to their workouts."""
    conn.execute("DELETE FROM plan_weeks")        # workouts cascade
    conn.execute("DELETE FROM week_setups")
    for table in SNAPSHOT_TABLES:
        for record in data[table]:
            names = list(record)
            conn.execute(
                f"INSERT INTO {table} ({', '.join(names)}) VALUES "
                f"({', '.join('?' for _ in names)})",
                [record[n] for n in names])
    profile = data.get("profile") or {}
    if profile:
        conn.execute(
            "UPDATE profile SET plan_goal_id = ?, plan_vdot = ?, "
            "vdot = ?, score_offset = ? WHERE id = 1",
            (profile.get("plan_goal_id"), profile.get("plan_vdot"),
             profile.get("vdot"), profile.get("score_offset")))
    for log_id, workout_id in data["links"].items():
        conn.execute(
            "UPDATE run_logs SET workout_id = ? WHERE id = ? "
            "AND workout_id IS NULL "
            "AND EXISTS (SELECT 1 FROM workouts WHERE id = ?)",
            (workout_id, int(log_id), workout_id))


def capture_plan_state(db_path=DB_PATH):
    """The plan as a JSON text (for a plan_changes row), or None when there
    is no plan to remember."""
    import json
    with connect(db_path) as conn:
        data = _capture_plan(conn)
    return None if data is None else json.dumps(data)


def restore_plan_state(state_json, db_path=DB_PATH):
    """Put the plan back from capture_plan_state's text."""
    import json
    with connect(db_path) as conn:
        _restore_plan(conn, json.loads(state_json))


def save_plan_snapshot(created_at, summary, db_path=DB_PATH):
    """
    Remember the plan exactly as it is now (every week and workout, the
    weekly setups, which goal and fitness it was built for, and which logged
    runs are tied to which workout). Only the latest snapshot is kept.
    Returns False (and saves nothing) when there is no plan to remember.
    """
    import json
    with connect(db_path) as conn:
        data = _capture_plan(conn)
        if data is None:
            return False
        conn.execute("DELETE FROM plan_snapshots")
        conn.execute(
            "INSERT INTO plan_snapshots (created_at, summary, data_json) "
            "VALUES (?, ?, ?)", (created_at, summary, json.dumps(data)))
    return True


def get_plan_snapshot(db_path=DB_PATH):
    """{'created_at', 'summary'} of the saved snapshot, or None."""
    with connect(db_path) as conn:
        row = conn.execute(
            "SELECT created_at, summary FROM plan_snapshots").fetchone()
    return dict(row) if row else None


def delete_plan_snapshot(db_path=DB_PATH):
    with connect(db_path) as conn:
        conn.execute("DELETE FROM plan_snapshots")


def restore_plan_snapshot(db_path=DB_PATH):
    """
    Put the plan back the way the snapshot saved it, then forget the
    snapshot. Logged runs are never touched, except that they are tied back
    to the workouts they were tied to. Returns False if there is no snapshot.
    """
    import json
    with connect(db_path) as conn:
        row = conn.execute("SELECT data_json FROM plan_snapshots").fetchone()
        if row is None:
            return False
        _restore_plan(conn, json.loads(row["data_json"]))
        conn.execute("DELETE FROM plan_snapshots")
    return True


def add_time_off(kind, start_date, end_date, created_at, db_path=DB_PATH):
    with connect(db_path) as conn:
        return conn.execute(
            "INSERT INTO time_off (kind, start_date, end_date, created_at) "
            "VALUES (?, ?, ?, ?)", (kind, start_date, end_date, created_at)
        ).lastrowid


def get_time_off(db_path=DB_PATH):
    with connect(db_path) as conn:
        return _rows_to_dicts(conn.execute(
            "SELECT * FROM time_off ORDER BY start_date, id"))


def delete_time_off(time_off_id, db_path=DB_PATH):
    with connect(db_path) as conn:
        conn.execute("DELETE FROM time_off WHERE id = ?", (time_off_id,))


def stage_import(token, created_at, source, runs, db_path=DB_PATH):
    """Hold the runs read from a file until they are reviewed. Staged imports
    older than a day are thrown away."""
    import json
    with connect(db_path) as conn:
        conn.execute("DELETE FROM import_staging WHERE created_at < date(?, '-1 day')",
                     (created_at,))
        conn.execute("INSERT INTO import_staging VALUES (?, ?, ?, ?)",
                     (token, created_at, source, json.dumps(runs)))


def get_staged_import(token, db_path=DB_PATH):
    """{'source', 'runs'} for a staged import, or None."""
    import json
    with connect(db_path) as conn:
        row = conn.execute(
            "SELECT source, data_json FROM import_staging WHERE token = ?",
            (token,)).fetchone()
    return {"source": row["source"], "runs": json.loads(row["data_json"])} if row else None


def delete_staged_import(token, db_path=DB_PATH):
    with connect(db_path) as conn:
        conn.execute("DELETE FROM import_staging WHERE token = ?", (token,))


def clear_plan(db_path=DB_PATH):
    """Delete the whole plan (weeks and, via CASCADE, their workouts)."""
    with connect(db_path) as conn:
        conn.execute("DELETE FROM plan_weeks")


# ---------------------------------------------------------------------------
# goals
# ---------------------------------------------------------------------------
GOAL_FIELDS = {"name", "kind", "distance_label", "distance_miles",
               "race_date", "goal_time_seconds", "target_weekly_miles",
               "downhill", "plan_start", "start_miles", "status"}


def add_goal(name, kind, distance_label=None, distance_miles=None,
             race_date=None, goal_time_seconds=None, target_weekly_miles=None,
             downhill=0, plan_start=None, start_miles=None, db_path=DB_PATH):
    """Add a goal. Returns its id."""
    from datetime import datetime
    with connect(db_path) as conn:
        cur = conn.execute(
            """INSERT INTO goals
               (name, kind, distance_label, distance_miles, race_date,
                goal_time_seconds, target_weekly_miles, downhill, plan_start,
                start_miles, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (name, kind, distance_label, distance_miles, race_date,
             goal_time_seconds, target_weekly_miles, int(bool(downhill)),
             plan_start, start_miles,
             datetime.now().isoformat(timespec="seconds")))
        return cur.lastrowid


def get_goals(db_path=DB_PATH, include_archived=True):
    """All goals, oldest first."""
    query = "SELECT * FROM goals "
    if not include_archived:
        query += "WHERE status = 'active' "
    with connect(db_path) as conn:
        rows = conn.execute(query + "ORDER BY id").fetchall()
    return _rows_to_dicts(rows)


def get_goal(goal_id, db_path=DB_PATH):
    with connect(db_path) as conn:
        row = conn.execute("SELECT * FROM goals WHERE id = ?",
                           (goal_id,)).fetchone()
    return dict(row) if row else None


def update_goal(goal_id, db_path=DB_PATH, **fields):
    """Change fields on a goal (only the names in GOAL_FIELDS are allowed)."""
    _update_row("goals", goal_id, fields, GOAL_FIELDS, db_path)


def delete_goal(goal_id, db_path=DB_PATH):
    with connect(db_path) as conn:
        conn.execute("DELETE FROM goals WHERE id = ?", (goal_id,))


def mark_goals_migrated(db_path=DB_PATH):
    """Remember that the profile's race has been turned into a goal."""
    with connect(db_path) as conn:
        conn.execute("UPDATE profile SET goals_migrated = 1 WHERE id = 1")


def set_plan_goal(goal_id, db_path=DB_PATH):
    """Remember which goal the saved plan was built for."""
    with connect(db_path) as conn:
        _ensure_profile_row(conn)
        conn.execute("UPDATE profile SET plan_goal_id = ? WHERE id = 1",
                     (goal_id,))


# ---------------------------------------------------------------------------
# week_setups
# ---------------------------------------------------------------------------
def set_week_setup(week_number, long_day, run_days=None, db_path=DB_PATH):
    """Save (or replace) the setup chosen for one week. run_days None = auto."""
    with connect(db_path) as conn:
        conn.execute(
            """INSERT OR REPLACE INTO week_setups (week_number, long_day, run_days)
               VALUES (?, ?, ?)""",
            (week_number, long_day, run_days),
        )


def get_week_setups(db_path=DB_PATH):
    """All saved setups as {week_number: {'long_day': .., 'run_days': ..}}."""
    with connect(db_path) as conn:
        rows = conn.execute("SELECT * FROM week_setups").fetchall()
    return {r["week_number"]: {"long_day": r["long_day"],
                               "run_days": r["run_days"]} for r in rows}


def delete_week_setup(week_number, db_path=DB_PATH):
    with connect(db_path) as conn:
        conn.execute("DELETE FROM week_setups WHERE week_number = ?",
                     (week_number,))


# ---------------------------------------------------------------------------
# workouts
# ---------------------------------------------------------------------------
def add_workout(plan_week_id, date, workout_type, distance_miles=None,
                target_pace_secs=None, description=None, is_edited=0,
                db_path=DB_PATH):
    """Add a planned workout. Returns the new row's id."""
    with connect(db_path) as conn:
        cur = conn.execute(
            """INSERT INTO workouts
               (plan_week_id, date, workout_type, distance_miles,
                target_pace_secs, description, is_edited)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (plan_week_id, date, workout_type, distance_miles,
             target_pace_secs, description, is_edited),
        )
        return cur.lastrowid


def get_workouts(start_date=None, end_date=None, db_path=DB_PATH):
    """
    Planned workouts in date order. Give start_date and/or end_date
    (inclusive, "YYYY-MM-DD") to get just one week or range.
    """
    query = "SELECT * FROM workouts"
    clauses, params = [], []
    if start_date:
        clauses.append("date >= ?")
        params.append(start_date)
    if end_date:
        clauses.append("date <= ?")
        params.append(end_date)
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    query += " ORDER BY date"
    with connect(db_path) as conn:
        rows = conn.execute(query, params).fetchall()
    return _rows_to_dicts(rows)


def update_workout(workout_id, mark_edited=True, db_path=DB_PATH, **fields):
    """
    Change a planned workout, e.g. update_workout(12, distance_miles=6).
    By default this flags the workout as hand-edited so the plan generator
    leaves it alone later.
    """
    allowed = {"date", "workout_type", "distance_miles",
               "target_pace_secs", "description"}
    if mark_edited:
        fields["is_edited"] = 1
        allowed = allowed | {"is_edited"}
    _update_row("workouts", workout_id, fields, allowed, db_path)


def delete_workout(workout_id, db_path=DB_PATH):
    with connect(db_path) as conn:
        conn.execute("DELETE FROM workouts WHERE id = ?", (workout_id,))


# ---------------------------------------------------------------------------
# run_logs
# ---------------------------------------------------------------------------
def add_run_log(date, workout_type, distance_miles, duration_seconds,
                avg_hr=None, notes=None, workout_id=None, db_path=DB_PATH,
                temp_f=None, strava_id=None, start_lat=None, start_lng=None,
                start_local=None, temp_source=None, weather_status=None):
    """Log a completed run (temp_f: temperature in F, optional; strava_id and
    the start_*/weather_status fields: set by the Strava sync). Returns the new
    row's id."""
    with connect(db_path) as conn:
        cur = conn.execute(
            """INSERT INTO run_logs
               (workout_id, date, workout_type, distance_miles,
                duration_seconds, avg_hr, notes, temp_f, strava_id,
                start_lat, start_lng, start_local, temp_source, weather_status)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (workout_id, date, workout_type, distance_miles,
             duration_seconds, avg_hr, notes, temp_f, strava_id,
             start_lat, start_lng, start_local, temp_source, weather_status),
        )
        return cur.lastrowid


# ---------------------------------------------------------------------------
# Strava link
# ---------------------------------------------------------------------------
STRAVA_FIELDS = {"client_id", "client_secret", "access_token", "refresh_token",
                 "expires_at", "athlete_name", "start_days", "auto_sync",
                 "oauth_state", "last_sync_epoch", "last_attempt_epoch",
                 "last_message", "needs_reconnect", "other_backfill_done",
                 "workout_recat_done"}


def get_strava(db_path=DB_PATH):
    """The saved Strava link as a dict (every field None/default when
    nothing was saved yet)."""
    with connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM strava_connection WHERE id = 1").fetchone()
    if row is None:
        return {"id": 1, "client_id": None, "client_secret": None,
                "access_token": None, "refresh_token": None,
                "expires_at": None, "athlete_name": None, "start_days": 30,
                "auto_sync": 1, "oauth_state": None, "last_sync_epoch": None,
                "last_attempt_epoch": None, "last_message": None,
                "needs_reconnect": 0, "other_backfill_done": 0,
                "workout_recat_done": 0}
    return dict(row)


def save_strava(db_path=DB_PATH, **fields):
    """Change any of the STRAVA_FIELDS (creating the row if needed)."""
    unknown = set(fields) - STRAVA_FIELDS
    if unknown:
        raise ValueError(f"Unknown Strava field(s): {sorted(unknown)}")
    with connect(db_path) as conn:
        conn.execute("INSERT OR IGNORE INTO strava_connection (id) VALUES (1)")
        for key, value in fields.items():
            conn.execute(f"UPDATE strava_connection SET {key} = ? WHERE id = 1",
                         (value,))


def strava_seen(ids, db_path=DB_PATH):
    """Which of these Strava activity ids the sync has already looked at."""
    ids = list(ids)
    if not ids:
        return set()
    marks = ",".join("?" * len(ids))
    with connect(db_path) as conn:
        rows = conn.execute(
            f"SELECT strava_id FROM strava_seen WHERE strava_id IN ({marks})",
            ids).fetchall()
    return {r["strava_id"] for r in rows}


def mark_strava_seen(ids, db_path=DB_PATH):
    with connect(db_path) as conn:
        conn.executemany(
            "INSERT OR IGNORE INTO strava_seen (strava_id) VALUES (?)",
            [(i,) for i in ids])


def get_run_logs(start_date=None, end_date=None, db_path=DB_PATH):
    """Logged runs, newest first, optionally limited to a date range."""
    query = "SELECT * FROM run_logs"
    clauses, params = [], []
    if start_date:
        clauses.append("date >= ?")
        params.append(start_date)
    if end_date:
        clauses.append("date <= ?")
        params.append(end_date)
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    query += " ORDER BY date DESC, id DESC"
    with connect(db_path) as conn:
        rows = conn.execute(query, params).fetchall()
    return _rows_to_dicts(rows)


def update_run_log(run_log_id, db_path=DB_PATH, **fields):
    allowed = {"date", "workout_type", "distance_miles",
               "duration_seconds", "avg_hr", "notes", "workout_id", "temp_f",
               "strava_id", "start_lat", "start_lng", "start_local",
               "temp_source", "weather_status"}
    _update_row("run_logs", run_log_id, fields, allowed, db_path)


def delete_run_log(run_log_id, db_path=DB_PATH):
    """Delete a run (its fueling log is removed too, via CASCADE)."""
    with connect(db_path) as conn:
        conn.execute("DELETE FROM run_logs WHERE id = ?", (run_log_id,))


# ---------------------------------------------------------------------------
# fueling_logs
# ---------------------------------------------------------------------------
def add_fueling_log(run_log_id, carbs_per_hour_g=None, gels_taken=None,
                    first_fuel_minute=None, fluids_oz=None,
                    used_electrolytes=0, gi_rating="none", notes=None,
                    carbs_per_gel_g=None, drink_carbs_g=None, product=None,
                    change_note=None, db_path=DB_PATH):
    """Attach fueling details to a logged run. Returns the new row's id."""
    with connect(db_path) as conn:
        cur = conn.execute(
            """INSERT INTO fueling_logs
               (run_log_id, carbs_per_hour_g, gels_taken, first_fuel_minute,
                fluids_oz, used_electrolytes, gi_rating, notes,
                carbs_per_gel_g, drink_carbs_g, product, change_note)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (run_log_id, carbs_per_hour_g, gels_taken, first_fuel_minute,
             fluids_oz, int(used_electrolytes), gi_rating, notes,
             carbs_per_gel_g, drink_carbs_g, product, change_note),
        )
        return cur.lastrowid


def get_fueling_logs(db_path=DB_PATH):
    """
    Fueling logs joined with details of their run (date, distance, length,
    type), newest first. (A JOIN pulls matching rows from two tables into
    one result.)
    """
    with connect(db_path) as conn:
        rows = conn.execute(
            """SELECT f.*, r.date AS run_date,
                      r.distance_miles AS run_distance_miles,
                      r.duration_seconds AS run_duration_seconds,
                      r.workout_type AS run_type
               FROM fueling_logs f
               JOIN run_logs r ON r.id = f.run_log_id
               ORDER BY r.date DESC, f.id DESC"""
        ).fetchall()
    return _rows_to_dicts(rows)


def update_fueling_log(fueling_log_id, db_path=DB_PATH, **fields):
    """Change fields on a fueling log, e.g. update_fueling_log(3, gi_rating='mild')."""
    allowed = {"carbs_per_hour_g", "gels_taken", "first_fuel_minute",
               "fluids_oz", "used_electrolytes", "gi_rating", "notes",
               "carbs_per_gel_g", "drink_carbs_g", "product", "change_note"}
    if "used_electrolytes" in fields:
        fields["used_electrolytes"] = int(fields["used_electrolytes"])
    _update_row("fueling_logs", fueling_log_id, fields, allowed, db_path)


def delete_fueling_log(fueling_log_id, db_path=DB_PATH):
    with connect(db_path) as conn:
        conn.execute("DELETE FROM fueling_logs WHERE id = ?", (fueling_log_id,))


# ---------------------------------------------------------------------------
# proposals
# ---------------------------------------------------------------------------
def add_proposal(trigger_type, reason, before_json=None, after_json=None,
                 db_path=DB_PATH):
    """Create a new pending proposal. Returns the new row's id."""
    created_at = datetime.now().isoformat(timespec="seconds")
    with connect(db_path) as conn:
        cur = conn.execute(
            """INSERT INTO proposals
               (created_at, trigger_type, reason, before_json, after_json)
               VALUES (?, ?, ?, ?, ?)""",
            (created_at, trigger_type, reason, before_json, after_json),
        )
        return cur.lastrowid


def get_proposals(status=None, db_path=DB_PATH):
    """All proposals (newest first), or only 'pending'/'approved'/'rejected'."""
    query = "SELECT * FROM proposals"
    params = []
    if status:
        query += " WHERE status = ?"
        params.append(status)
    query += " ORDER BY created_at DESC, id DESC"
    with connect(db_path) as conn:
        rows = conn.execute(query, params).fetchall()
    return _rows_to_dicts(rows)


def delete_proposal(proposal_id, db_path=DB_PATH):
    """Remove a proposal (used for pending ones that no longer apply)."""
    with connect(db_path) as conn:
        conn.execute("DELETE FROM proposals WHERE id = ?", (proposal_id,))


def resolve_proposal(proposal_id, approved, db_path=DB_PATH):
    """Mark a proposal approved (True) or rejected (False)."""
    status = "approved" if approved else "rejected"
    resolved_at = datetime.now().isoformat(timespec="seconds")
    with connect(db_path) as conn:
        conn.execute(
            "UPDATE proposals SET status = ?, resolved_at = ? WHERE id = ?",
            (status, resolved_at, proposal_id),
        )


# ---------------------------------------------------------------------------
# plan_changes: what the app changed in the plan on its own
# ---------------------------------------------------------------------------
KEEP_CHANGE_SNAPSHOTS = 20      # only the newest changes can still be reverted


def add_plan_change(change_key, trigger_type, title, reason, before_json,
                    after_json, result, snapshot_json, db_path=DB_PATH):
    """Record a change the app just made. Returns the new row's id."""
    created_at = datetime.now().isoformat(timespec="seconds")
    with connect(db_path) as conn:
        cur = conn.execute(
            """INSERT INTO plan_changes
               (created_at, change_key, trigger_type, title, reason,
                before_json, after_json, result, snapshot_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (created_at, change_key, trigger_type, title, reason,
             before_json, after_json, result, snapshot_json))
        return cur.lastrowid


def get_plan_changes(db_path=DB_PATH):
    """Every change, newest first. The snapshot text is left out (it is big);
    `can_revert` says whether one is still stored."""
    with connect(db_path) as conn:
        rows = conn.execute(
            """SELECT id, created_at, change_key, trigger_type, title, reason,
                      before_json, after_json, result, status, reverted_at,
                      seen, snapshot_json IS NOT NULL AS can_revert
               FROM plan_changes ORDER BY created_at DESC, id DESC"""
        ).fetchall()
    return _rows_to_dicts(rows)


def get_plan_change_snapshot(change_id, db_path=DB_PATH):
    """The plan as it was before one change (JSON text), or None."""
    with connect(db_path) as conn:
        row = conn.execute("SELECT snapshot_json FROM plan_changes "
                           "WHERE id = ?", (change_id,)).fetchone()
    return row["snapshot_json"] if row else None


def mark_plan_change_reverted(change_id, db_path=DB_PATH):
    """Mark a change as reverted (its snapshot is no longer needed)."""
    when = datetime.now().isoformat(timespec="seconds")
    with connect(db_path) as conn:
        conn.execute(
            "UPDATE plan_changes SET status = 'reverted', reverted_at = ?, "
            "snapshot_json = NULL, seen = 1 WHERE id = ?", (when, change_id))


def mark_plan_changes_seen(db_path=DB_PATH):
    """You have opened the Plan Changes page: nothing is new any more."""
    with connect(db_path) as conn:
        conn.execute("UPDATE plan_changes SET seen = 1 WHERE seen = 0")


def trim_plan_change_snapshots(keep=KEEP_CHANGE_SNAPSHOTS, db_path=DB_PATH):
    """Empty the stored plan of all but the newest `keep` changes (the log
    line stays; only the Revert button goes)."""
    with connect(db_path) as conn:
        conn.execute(
            "UPDATE plan_changes SET snapshot_json = NULL WHERE id NOT IN "
            "(SELECT id FROM plan_changes ORDER BY created_at DESC, id DESC "
            "LIMIT ?)", (keep,))


# ---------------------------------------------------------------------------
# Internal helper for the update_* functions
# ---------------------------------------------------------------------------
def _update_row(table, row_id, fields, allowed, db_path=DB_PATH):
    """
    Build and run "UPDATE <table> SET col = ?, ... WHERE id = ?".
    Column names can't be passed as ? placeholders, so we only accept names
    from the `allowed` set. This prevents typos and SQL injection.
    """
    if not fields:
        return
    bad = set(fields) - allowed
    if bad:
        raise ValueError(f"Cannot update {table} column(s): {sorted(bad)}")
    assignments = ", ".join(f"{col} = ?" for col in fields)
    values = list(fields.values()) + [row_id]
    with connect(db_path) as conn:
        conn.execute(f"UPDATE {table} SET {assignments} WHERE id = ?", values)


# ---------------------------------------------------------------------------
# Running `python db.py` creates the real database file and lists its tables.
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    init_db()
    with connect() as conn:
        tables = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
    print(f"Database ready at: {DB_PATH}")
    print("Tables:", ", ".join(t["name"] for t in tables))
