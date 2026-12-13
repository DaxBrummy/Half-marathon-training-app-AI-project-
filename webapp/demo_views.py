"""
demo_views.py - The one extra page the public demo has: "Reset sample data".

Visitors can change things in the demo (log a run, edit the plan). Pressing
the button in the banner throws their changes away and builds the made-up
runner's data again (demo_data.py). Only the demo registers this page.
"""

from flask import Blueprint, current_app, flash, redirect

import demo_data

bp = Blueprint("demo", __name__, url_prefix="/demo")


@bp.route("/reset", methods=["POST"])
def reset():
    demo_data.build_demo_db(current_app.config["DB_PATH"])
    flash("The sample data is back to how it started.", "ok")
    return redirect("/")
