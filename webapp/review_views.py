"""
webapp/review_views.py - The Weekly Review page.

All the numbers come from weekly_review.py (plain Python, no web code). This
file only reads ?week= from the address and hands the result to the template.
The charts are drawn in the browser by static/charts.js, the same way the
Charts page does it.
"""

from flask import Blueprint, render_template, request

import weekly_review
from webapp.helpers import db_path, today

bp = Blueprint("review", __name__, url_prefix="/review")


@bp.route("")
def review_page():
    data = weekly_review.review_page(db_path(), request.args.get("week"),
                                     today())
    return render_template("review.html", page="Weekly Review", d=data,
                           stamp=today().isoformat())
