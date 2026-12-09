"""
backup.py - Back up, export and restore your training data.

Your data is ONE file (half_marathon.db). These helpers make safe copies:

  * backup_database  - a full copy of the database (best for restoring)
  * auto_backup      - one copy per day, keeping only the newest few
  * weekly_backup    - a copy whenever the newest one is a week old (runs while the app stays open)
  * export_csv       - spreadsheet-friendly files you can open in Excel/Numbers
  * check_database   - asks SQLite whether the file is healthy
  * restore_database - put a backup back (after saving a safety copy)

How the copy works: sqlite3's backup() method copies a database page by page
while keeping it consistent, which is safer than copying the file by hand.
"""

import csv
import shutil
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

PREFIX = "half_marathon_backup_"
SUFFIX = ".db"
DEFAULT_KEEP = 10
INTERVAL_DAYS = 7
DEFAULT_FOLDER = Path.home() / "HalfMarathonBackupsWeb"   # the app's own backup folder

# Tables exported to CSV (the data you'd want in a spreadsheet).
EXPORT_TABLES = ("run_logs", "workouts", "plan_weeks", "fueling_logs",
                 "best_times", "proposals")


def _stamp(now=None):
    return (now or datetime.now()).strftime("%Y%m%d_%H%M%S")


def backup_database(db_path, folder=DEFAULT_FOLDER, now=None):
    """Copy the database into `folder`. Returns the new file's path."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{PREFIX}{_stamp(now)}{SUFFIX}"
    # Two copies in the same second must never share a name (a restore saves
    # a safety copy of the current data first, and that must not overwrite
    # the very backup being restored).
    extra = 2
    while target.exists():
        target = folder / f"{PREFIX}{_stamp(now)}_{extra}{SUFFIX}"
        extra += 1
    source = sqlite3.connect(db_path)
    destination = sqlite3.connect(target)
    try:
        source.backup(destination)       # consistent copy, page by page
    except sqlite3.Error:
        destination.close()
        source.close()
        target.unlink(missing_ok=True)   # don't leave a half-written file
        raise
    finally:
        destination.close()
        source.close()
    return target


def list_backups(folder=DEFAULT_FOLDER):
    """Backup files in `folder`, newest first."""
    folder = Path(folder)
    if not folder.is_dir():
        return []
    return sorted(folder.glob(f"{PREFIX}*{SUFFIX}"), reverse=True)


def prune_backups(folder=DEFAULT_FOLDER, keep=DEFAULT_KEEP):
    """Delete all but the newest `keep` backups. Returns how many were deleted."""
    old = list_backups(folder)[keep:]
    for path in old:
        path.unlink()
    return len(old)


def auto_backup(db_path, folder=DEFAULT_FOLDER, today=None, keep=DEFAULT_KEEP):
    """
    Make today's backup unless one already exists, then trim old ones.
    Returns the new path, or None if today already had a backup (or there is
    no database yet).
    """
    if not Path(db_path).exists():
        return None
    today_text = (today or date.today()).strftime("%Y%m%d")
    if any(p.name.startswith(PREFIX + today_text) for p in list_backups(folder)):
        return None
    # Name the file with the given day (the real day, when used normally).
    now = datetime.combine(today or date.today(), datetime.now().time())
    path = backup_database(db_path, folder, now)
    prune_backups(folder, keep)
    return path


def backup_day(path):
    """The date a backup file was made (from its name), or None."""
    text = Path(path).name[len(PREFIX):len(PREFIX) + 8]
    try:
        return datetime.strptime(text, "%Y%m%d").date()
    except ValueError:
        return None


def next_backup_due(folder=DEFAULT_FOLDER, interval=INTERVAL_DAYS):
    """The day the next automatic backup is due: `interval` days after the
    newest backup (manual ones count too). None if there is no backup yet,
    meaning one is due right away."""
    days = [d for d in (backup_day(p) for p in list_backups(folder)) if d]
    return max(days) + timedelta(days=interval) if days else None


def weekly_backup(db_path, folder=DEFAULT_FOLDER, today=None,
                  keep=DEFAULT_KEEP, interval=INTERVAL_DAYS):
    """
    Make a backup if the newest one is `interval` days old or older (or there
    is none), then trim old ones. Safe to call as often as you like.
    Returns the new path, or None if nothing was due.
    """
    if not Path(db_path).exists():
        return None
    today = today or date.today()
    due = next_backup_due(folder, interval)
    if due is not None and today < due:
        return None
    now = datetime.combine(today, datetime.now().time())
    path = backup_database(db_path, folder, now)
    prune_backups(folder, keep)
    return path


def export_csv(db_path, folder, now=None):
    """
    Write one CSV file per table into a new dated sub-folder of `folder`.
    Returns (sub_folder, {table_name: row_count}).
    """
    target = Path(folder) / f"half_marathon_export_{_stamp(now)}"
    target.mkdir(parents=True, exist_ok=True)
    counts = {}
    conn = sqlite3.connect(db_path)
    try:
        for table in EXPORT_TABLES:
            try:
                cursor = conn.execute(f"SELECT * FROM {table}")
            except sqlite3.OperationalError:
                continue                 # table missing in an old database
            rows = cursor.fetchall()
            headers = [col[0] for col in cursor.description]
            with open(target / f"{table}.csv", "w", newline="",
                      encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(headers)
                writer.writerows(rows)
            counts[table] = len(rows)
    finally:
        conn.close()
    return target, counts


def check_database(db_path):
    """
    Returns (True, "ok") for a healthy file with our tables, else
    (False, explanation).
    """
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            result = conn.execute("PRAGMA integrity_check").fetchone()[0]
            tables = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            conn.close()
    except sqlite3.Error as error:
        return False, f"Can't open it as a database ({error})."
    if result != "ok":
        return False, f"The file is damaged ({result})."
    missing = {"profile", "workouts", "run_logs"} - tables
    if missing:
        return False, "This isn't a Run Planner database."
    return True, "ok"


def restore_database(backup_path, db_path, safety_folder=DEFAULT_FOLDER):
    """
    Replace the current database with a backup. The current one is saved
    first (as a normal backup in `safety_folder`), so nothing is ever lost.
    Returns the path of that safety copy. Raises ValueError if the chosen
    file isn't a healthy Run Planner database.
    """
    healthy, message = check_database(backup_path)
    if not healthy:
        raise ValueError(message)
    safety = None
    if Path(db_path).exists():
        try:
            safety = backup_database(db_path, safety_folder)
        except sqlite3.Error:
            # The current file is damaged (the usual reason to restore), so
            # SQLite can't copy it properly. Keep the raw file anyway.
            folder = Path(safety_folder)
            folder.mkdir(parents=True, exist_ok=True)
            safety = folder / f"{PREFIX}{_stamp()}_damaged{SUFFIX}"
            shutil.copyfile(db_path, safety)
    shutil.copyfile(backup_path, db_path)
    return safety
