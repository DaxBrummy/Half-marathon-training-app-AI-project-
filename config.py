"""
config.py - Race settings and small helpers that don't involve any GUI.

Keeping these out of the window code means we can test them on their own.
"""

from datetime import date

import db

# --- Your race and goal (from the spec) ------------------------------------
RACE_NAME = "Salt Lake City Half Marathon"
RACE_DATE = "2027-04-24"          # Saturday, April 24, 2027
GOAL_TIME_SECONDS = 2 * 3600      # 2:00:00
PLAN_START_DATE = "2026-11-16"    # a Monday


def days_until(date_str, today=None):
    """
    Whole days from today until date_str ("YYYY-MM-DD").
    Returns a negative number if the date has already passed.
    `today` can be passed in for testing; otherwise the real date is used.
    """
    today = today or date.today()
    target = date.fromisoformat(date_str)
    return (target - today).days


def format_hms(total_seconds):
    """Turn 7200 into '2:00:00' (hours:minutes:seconds)."""
    total_seconds = int(round(total_seconds))
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}"


def ensure_default_profile(db_path=db.DB_PATH):
    """
    On first launch there is no profile row yet, so create one from the
    constants above. If a profile already exists it is left untouched, so
    anything saved later is never overwritten.
    Returns the profile as a dict.
    """
    profile = db.get_profile(db_path)
    if profile is None:
        db.save_profile(RACE_NAME, RACE_DATE, GOAL_TIME_SECONDS,
                        PLAN_START_DATE, db_path=db_path)
        profile = db.get_profile(db_path)
    return profile
