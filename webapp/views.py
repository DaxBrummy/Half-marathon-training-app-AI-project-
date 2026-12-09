"""
webapp/views.py - The pages (routes).

Each function below is a "route": Flask calls it when the browser asks for
that address, and whatever it returns is sent back as the page.
@bp.route("/") means "run this for the home page".
render_template() fills in an HTML file from webapp/templates/.
"""

from flask import Blueprint, render_template

import dashboard
import db
import timeoff
from webapp.calendar_views import reminder_for
from webapp import BUILT_STEPS, NAV
from webapp.helpers import db_path, today
from webapp.viewmodels import dashboard_view, new_changes

bp = Blueprint("main", __name__)


@bp.route("/")
def dashboard_page():
    data = dashboard.build_dashboard(today=today(), db_path=db_path())
    return render_template("dashboard.html", page="Dashboard",
                           v=dashboard_view(data),
                           new_changes=new_changes(db_path()),
                           calendar_reminder=reminder_for(db_path(), today()),
                           timeoff_note=timeoff.current_note(
                               db.get_time_off(db_path()), today()))


def _placeholder(url, label, step):
    """A temporary page for a screen not built yet (none are left)."""
    def view():
        return render_template(
            "message.html", title=label,
            message=f"This page is not available yet (planned for step {step}).")
    view.__name__ = "placeholder_" + label.lower().replace(" ", "_")
    return view


for _url, _label, _step in NAV:
    if _step not in BUILT_STEPS:
        bp.add_url_rule(_url, view_func=_placeholder(_url, _label, _step))
