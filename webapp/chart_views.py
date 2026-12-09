"""
webapp/chart_views.py - The Charts page.

The numbers come from charts.py. On the page, each chart is drawn in the
browser from a "spec" (chart_spec.py) by static/charts.js, so you can hover for
details and click a chart to open a big version with summary numbers.

The older PNG pictures (/charts/<name>.png, drawn by chart_draw.py with
matplotlib) are kept as the fallback shown
if JavaScript is switched off.
"""

import io
import threading

from flask import (Blueprint, Response, abort, render_template, request,
                   url_for)
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

import chart_draw
import chart_spec
import charts
import fitness
import planedit
import runlog
from webapp.helpers import db_path, today

bp = Blueprint("charts", __name__, url_prefix="/charts")

# chart_draw's colours are module-level names, so two requests drawing at the
# same moment in different themes could mix colours. One lock avoids that.
_draw_lock = threading.Lock()

CHART_NAMES = ("mileage", "pace", "predicted", "fueling")
SIZE = (6.6, 3.9)        # inches; saved at 200 dpi so it stays sharp


def _draw(name, data, fig):
    goal_pace = (data["goal_seconds"] / data["race_miles"]
                 if data["goal_seconds"] else None)
    if name == "mileage":
        chart_draw.draw_mileage(fig, data["mileage"])
    elif name == "pace":
        chart_draw.draw_pace(fig, charts.windowed_pace_data(data["run_logs"]),
                             goal_pace)
    elif name == "predicted":
        chart_draw.draw_predicted(fig, data["predicted"], data["goal_seconds"],
                                  _race_word(data))
    else:
        chart_draw.draw_fueling(fig, data["fueling"],
                               data.get("fuel_goal", 60))


def _race_word(data):
    """'half-marathon', 'marathon', '50K' ... for chart titles."""
    label = data["race_label"]
    return "half-marathon" if label == "Half Marathon" else label.lower() \
        if label == "Marathon" else label


def render_png(name, data, theme):
    """Draw one chart and return the PNG bytes."""
    if name not in CHART_NAMES:
        raise KeyError(name)
    fig = Figure(figsize=SIZE)
    FigureCanvasAgg(fig)                       # gives the Figure a renderer
    with _draw_lock:
        chart_draw.set_theme("web-dark" if theme == "dark" else "web-light")
        try:
            _draw(name, data, fig)
            buffer = io.BytesIO()
            fig.savefig(buffer, format="png", dpi=200,
                        facecolor=fig.get_facecolor())
        finally:
            chart_draw.set_theme(None)         # back to the default colours
    return buffer.getvalue()


def _tables(data):
    """Plain-text versions of each chart, for the 'view as table' sections."""
    mileage = [[planedit.week_range(r["start"]), f"{r['planned']:.1f}",
                "" if r["is_future"] else f"{r['actual']:.1f}"]
               for r in data["mileage"]]
    pace_rows = sorted(
        [(d, fitness.format_pace(p), "Easy/long") for d, p in
         data["pace"]["steady"]] +
        [(d, fitness.format_pace(p), "Tempo/race") for d, p in
         data["pace"]["hard"]])
    pace = [[d.isoformat(), kind, text] for d, text, kind in pace_rows]
    predicted = [[d.isoformat(), fitness.format_time(t)]
                 for d, t in data["predicted"]]
    fueling = [[d.isoformat(), f"{c:.0f}",
                {"none": "Fine", "mild": "Mild",
                 "severe": "Severe"}.get(g, g)]
               for d, c, g in data["fueling"]]
    return {
        "mileage": (["Week", "Planned (mi)", "Actual (mi)"], mileage),
        "pace": (["Date", "Run type", "Pace (/mi)"], pace),
        "predicted": (["Date", "Predicted " + _race_word(data)], predicted),
        "fueling": (["Date", "Carbs (g/hour)", "Stomach"], fueling),
    }


def _alts(data):
    predicted = data["predicted"]
    against = (f" against a goal of "
               f"{fitness.format_time(data['goal_seconds'])}"
               if data["goal_seconds"] else "")
    latest = (f" The latest prediction is "
              f"{fitness.format_time(predicted[-1][1])}{against}."
              if predicted else "")
    return {
        "mileage": f"Bar chart of planned versus actual miles for each of "
                   f"{len(data['mileage'])} plan weeks.",
        "pace": f"Chart of {len(data['pace']['steady']) + len(data['pace']['hard'])}"
                " logged run paces over time, zoomed to where most of your "
                "runs are, with the goal race pace line when it is in range.",
        "predicted": f"Line chart of your predicted {_race_word(data)} time "
                     "over time." + latest,
        "fueling": f"Chart of carbs per hour on {len(data['fueling'])} fueled "
                   "runs, marked by how your stomach felt.",
    }


@bp.route("")
def charts_page():
    data = charts.load_all(db_path(), today())
    specs = chart_spec.build_all(data, _race_word(data))
    for spec in specs:                       # titles follow the goal's distance
        spec["title"] = {"predicted": "Predicted " + _race_word(data)}.get(
            spec["id"], spec["title"])
        for run in spec.get("outliers", []):   # each outlier links to its run
            run["href"] = url_for("log.log_page", run=run["id"]) + f"#run-{run['id']}"
    return render_template("charts.html", page="Charts", names=CHART_NAMES,
                           specs=specs,
                           tables=_tables(data), alts=_alts(data),
                           predicted_title="Predicted " + _race_word(data),
                           stamp=today().isoformat())


@bp.route("/<name>.png")
def chart_image(name):
    if name not in CHART_NAMES:
        abort(404)
    theme = "dark" if request.args.get("theme") == "dark" else "light"
    data = charts.load_all(db_path(), today())
    response = Response(render_png(name, data, theme), mimetype="image/png")
    response.headers["Cache-Control"] = "no-cache"
    return response
