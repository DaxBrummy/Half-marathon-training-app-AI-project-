"""
webapp/race_views.py - The Race Day page.

The start time and expected temperature are plain query-string values
(/race-day?start=8:30 AM&temp=50), so the form is a simple GET form and any
setting can be bookmarked.
"""

from flask import Blueprint, render_template, request

from webapp.helpers import db_path, today
from webapp.viewmodels import race_day_view

bp = Blueprint("race", __name__)


@bp.route("/race-day")
def race_day_page():
    view = race_day_view(db_path(), request.args.get("start", "").strip(),
                         request.args.get("temp", "").strip(), today())
    return render_template("race_day.html", page="Race Day", v=view)
