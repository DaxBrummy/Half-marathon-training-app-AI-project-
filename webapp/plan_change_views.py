"""
webapp/plan_change_views.py - The Plan Changes page.

The app changes your plan on its own when your fitness changes, you miss
several runs, or your easy-run heart rate climbs (plan_changes.py does the
work). This page is the log of those changes, and each one can be reverted.
Opening the page marks everything as seen, which clears the dashboard notice.
"""

from flask import (Blueprint, flash, redirect, render_template, request,
                   url_for)

import plan_changes
from webapp.helpers import db_path
from webapp.viewmodels import plan_changes_view

bp = Blueprint("plan_changes", __name__, url_prefix="/plan-changes")
legacy = Blueprint("proposals", __name__)


@legacy.route("/proposals")
def old_address():
    """The page used to be called Proposals; keep old bookmarks working."""
    return redirect(url_for("plan_changes.log_page"), code=301)


@bp.route("")
def log_page():
    view = plan_changes_view(db_path())       # built first: it shows "New"
    import db
    db.mark_plan_changes_seen(db_path())
    return render_template("plan_changes.html", page="Plan Changes", v=view)


@bp.route("/<int:change_id>/revert", methods=["GET", "POST"])
def revert(change_id):
    try:
        info = plan_changes.revert_info(change_id, db_path())
    except ValueError as problem:
        flash(str(problem), "error")
        return redirect(url_for("plan_changes.log_page"))
    if request.method == "POST":
        try:
            message = plan_changes.revert(change_id, db_path())
        except ValueError as problem:
            flash(str(problem), "error")
        else:
            flash(message, "ok")
        return redirect(url_for("plan_changes.log_page"))
    change = info["change"]
    points = ["Your plan goes back exactly as it was before this change "
              "(workouts, paces and weekly setups).",
              "Runs you have logged are kept."]
    if info["also"]:
        points.append(
            "These later automatic changes were built on top of it, so they "
            "are undone too: " + "; ".join(c["title"] for c in info["also"])
            + ".")
    points += ["Plan edits you made by hand since the change are lost.",
               "This change will not be made again."]
    return render_template(
        "confirm.html", page="Plan Changes",
        title="Revert this plan change?",
        message=f"\"{change['title']}\" ({change['created_at'][:10]})",
        points=points, action=url_for("plan_changes.revert",
                                      change_id=change_id),
        button="Revert the plan", cancel=url_for("plan_changes.log_page"))
