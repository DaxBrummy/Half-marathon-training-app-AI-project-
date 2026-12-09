"""
webapp/helpers.py - Small shared helpers for the page code.
"""

from datetime import date, timedelta

from flask import current_app


def db_path():
    """The database this app is using."""
    return current_app.config["DB_PATH"]


def today():
    """
    Today's date. Tests (and screenshots) can set app.config["TODAY"] to
    pretend it is another day; normally this is just the real date.
    """
    return current_app.config.get("TODAY") or date.today()


def week_number_for(weeks, day_iso):
    """The plan week number whose Monday-Sunday contains this date, or None."""
    day = date.fromisoformat(day_iso)
    for week in weeks:
        start = date.fromisoformat(week["start_date"])
        if start <= day <= start + timedelta(days=6):
            return week["week_number"]
    return None
