"""
webapp/vdot_views.py - The "What is VDOT?" page.

Every number and sentence of substance comes from vdot_explainer.py (plain
Python, no web code). This file just hands it to the template. The "?" links
on the Dashboard and Best Times pages open this page.
"""

from flask import Blueprint, render_template

import vdot_explainer
from webapp.helpers import db_path, today

bp = Blueprint("vdot", __name__, url_prefix="/vdot")


@bp.route("")
def vdot_page():
    data = vdot_explainer.build(db_path(), today())
    return render_template("vdot.html", page="What is VDOT?", d=data)
