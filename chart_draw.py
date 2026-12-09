"""
chart_draw.py - Draws the three charts with matplotlib.

HOW MATPLOTLIB WORKS (the short version):
  * A Figure is the whole picture (like a blank sheet of paper).
  * An Axes is one chart on that sheet: it owns the x/y axes, the grid and
    everything plotted on it.  fig.add_subplot() makes one.
  * You draw by calling methods on the Axes: ax.bar(...) for bars,
    ax.plot(...) for lines, ax.scatter(...) for dots, ax.axhline(...) for a
    horizontal reference line, ax.legend() for the key.
  * We build the Figure with `matplotlib.figure.Figure` directly instead of
    the usual `matplotlib.pyplot`. pyplot is meant for scripts and opens its
    own windows, which would clash with the web server. A plain Figure
    does nothing until we hand it to a canvas (the web app uses the Agg
    canvas to save a PNG; so do the tests).

Every draw_* function takes a Figure, clears it, and draws, so a chart
can be redrawn from scratch. The data comes ready-made from charts.py.

Colours: a blue and an orange picked so they stay distinguishable for people
with colour-blindness, grey for "reference" things (the plan, the goal).
Series are also told apart by shape/line style and are labelled directly, so
the charts never rely on colour alone.
"""

from datetime import date, timedelta

import matplotlib.dates as mdates
from matplotlib.ticker import FuncFormatter, MultipleLocator

import fitness

SURFACE = "#fcfcfb"     # chart background
INK = "#0b0b0b"         # titles and values
INK_SOFT = "#52514e"    # axis labels, legend text
GRID = "#e4e3df"        # faint grid lines
BLUE = "#2a78d6"        # main series (what you actually did)
ORANGE = "#eb6834"      # second series (harder runs)
PLAN_GREY = "#c4c3bb"   # the plan / reference bars
RED = "#c0392b"         # "severe" stomach trouble on the fueling chart

# Colour sets. The defaults above are the plain look. The web pages ask for
# "web-light" or "web-dark" (see set_theme) so the pictures match the page.
THEMES = {
    "web-light": dict(SURFACE="#ffffff", INK="#14181f", INK_SOFT="#5b6573",
                      GRID="#e3e6eb", BLUE="#1d6fd6", ORANGE="#e0612a",
                      PLAN_GREY="#c9ced6", RED="#c0392b"),
    "web-dark": dict(SURFACE="#171b21", INK="#eef0f3", INK_SOFT="#a0a9b6",
                     GRID="#2a303a", BLUE="#5b9bf0", ORANGE="#f08a5d",
                     PLAN_GREY="#4a5260", RED="#f0847c"),
}
_DEFAULT_THEME = dict(SURFACE=SURFACE, INK=INK, INK_SOFT=INK_SOFT, GRID=GRID,
                      BLUE=BLUE, ORANGE=ORANGE, PLAN_GREY=PLAN_GREY, RED=RED)


def set_theme(name=None):
    """
    Switch the module's colours: "web-light", "web-dark", or None for the
    original set. The drawing functions read these names when they run, so
    call this just before drawing (the web page does it under a lock).
    """
    globals().update(THEMES.get(name, _DEFAULT_THEME))


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------
def _new_axes(fig, title, ylabel):
    """Clear the figure and return one styled Axes."""
    fig.clear()
    fig.set_facecolor(SURFACE)
    ax = fig.add_subplot(111)
    ax.set_facecolor(SURFACE)
    ax.set_title(title, loc="left", fontsize=13, fontweight="bold", color=INK)
    ax.set_ylabel(ylabel, color=INK_SOFT)
    ax.grid(axis="y", color=GRID, linewidth=1)
    ax.set_axisbelow(True)               # grid behind the data
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(GRID)
    ax.tick_params(colors=INK_SOFT)
    return ax


def _message(fig, title, text):
    """An empty-state chart: just a title and a short explanation."""
    ax = _new_axes(fig, title, "")
    ax.set_xticks([])
    ax.set_yticks([])
    ax.grid(False)
    ax.text(0.5, 0.5, text, ha="center", va="center", color=INK_SOFT,
            fontsize=12, transform=ax.transAxes, wrap=True)


def _pace_label(value, _position=None):
    """Axis tick text: 560 seconds -> '9:20'."""
    return fitness.format_pace(value)


def _time_label(value, _position=None):
    """Axis tick text: 7500 seconds -> '2:05:00'."""
    return fitness.format_time(value)


def _date_axis(ax):
    """Readable month/day tick labels on the x axis."""
    locator = mdates.AutoDateLocator(maxticks=8)
    ax.xaxis.set_major_locator(locator)
    ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(locator))


def _legend(ax, below=False, **kwargs):
    """Draw the key. below=True puts it under the chart, out of the data's way."""
    if below:
        # Four entries in one row can run off a narrow picture: use two rows.
        handles, _labels = ax.get_legend_handles_labels()
        kwargs.update(loc="upper center", bbox_to_anchor=(0.5, -0.13),
                      ncol=3 if len(handles) <= 3 else 2)
    legend = ax.legend(frameon=False, fontsize=10, **kwargs)
    for text in legend.get_texts():
        text.set_color(INK_SOFT)


# ---------------------------------------------------------------------------
# Chart 1: weekly mileage, planned vs actual
# ---------------------------------------------------------------------------
def draw_mileage(fig, rows):
    title = "Weekly mileage: planned vs actual"
    if not rows:
        _message(fig, title, "No training plan yet.\nGenerate one on the "
                             "Plan tab and your weeks will appear here.")
        return
    ax = _new_axes(fig, title, "Miles")
    width = 0.4
    xs = [r["week_number"] for r in rows]

    # Bars are drawn side by side: shift planned left and actual right.
    # edgecolor=SURFACE gives each bar a thin gap between neighbours.
    ax.bar([x - width / 2 for x in xs], [r["planned"] for r in rows],
           width, color=PLAN_GREY, edgecolor=SURFACE, linewidth=1.5,
           label="Planned")
    # Weeks that have not happened yet get no "actual" bar.
    started = [r for r in rows if not r["is_future"]]
    ax.bar([r["week_number"] + width / 2 for r in started],
           [r["actual"] for r in started], width, color=BLUE,
           edgecolor=SURFACE, linewidth=1.5, label="Actual")

    current = next((r for r in rows if r["is_current"]), None)
    if current:
        ax.axvline(current["week_number"], color=INK_SOFT, linestyle=":",
                   linewidth=1)
        # Inside the plot, top edge, so it never runs into the title.
        ax.annotate("this week", (current["week_number"], ax.get_ylim()[1]),
                    textcoords="offset points", xytext=(4, -4), ha="left",
                    va="top", fontsize=9, color=INK_SOFT)

    ax.set_xlabel("Week starting", color=INK_SOFT)
    step = max(1, -(-len(rows) // 9))          # about nine labels at most
    ticks = list(range(0, len(rows), step))
    ax.set_xticks([xs[i] for i in ticks])
    ax.set_xticklabels(
        [date.fromisoformat(rows[i]["start"]).strftime("%b %d").replace(
            " 0", " ") for i in ticks])
    ax.tick_params(axis="x", labelsize=8)
    _legend(ax, loc="upper left")
    fig.tight_layout()


# ---------------------------------------------------------------------------
# Chart 2: pace trend
# ---------------------------------------------------------------------------
def draw_pace(fig, pace, goal_pace):
    title = "Pace per mile"
    if not pace["steady"] and not pace["hard"]:
        _message(fig, title, "No runs logged yet.\nLog easy, long or tempo "
                             "runs and your pace trend will appear here.")
        return
    ax = _new_axes(fig, title, "Pace (min/mile)  -  faster is higher")

    if pace["steady"]:
        ax.scatter([d for d, _ in pace["steady"]],
                   [p for _, p in pace["steady"]],
                   color=BLUE, s=36, edgecolor=SURFACE, linewidth=1.5,
                   zorder=3, label="Easy & long runs")
    if len(pace["steady_average"]) > 1:
        ax.plot([d for d, _ in pace["steady_average"]],
                [p for _, p in pace["steady_average"]],
                color=BLUE, linewidth=2, label="Easy/long, 4-run average")
    if pace["hard"]:
        # Squares instead of circles, so the two groups differ by shape too.
        ax.scatter([d for d, _ in pace["hard"]],
                   [p for _, p in pace["hard"]],
                   color=ORANGE, marker="s", s=40, edgecolor=SURFACE,
                   linewidth=1.5, zorder=3, label="Tempo & races")

    # The chart is zoomed to where most runs are (charts.pace_window); the
    # goal pace is a dashed line only when it falls inside that range.
    low, high = pace.get("low"), pace.get("high")
    note = []
    if goal_pace:
        label = f"Goal race pace ({fitness.format_pace(goal_pace)})"
        if low is None or low <= goal_pace <= high:
            ax.axhline(goal_pace, color=INK_SOFT, linestyle="--",
                       linewidth=1.2, label=label)
        else:
            note.append(f"{label} is "
                        f"{'faster' if goal_pace < low else 'slower'} than "
                        "this chart goes")
    if pace.get("outliers"):
        count = pace["outliers"]
        note.append(f"{count} outlier run{'s' if count != 1 else ''} not drawn")

    if low is None:                        # (a plain dict without a range)
        tick = 20
        ax.invert_yaxis()                  # smaller number = faster, on top
    else:
        tick = 60 if high - low <= 480 else 120      # a tick every minute
        ax.set_ylim(high, low)             # slow at the bottom, fast on top
    ax.yaxis.set_major_locator(MultipleLocator(tick))
    ax.yaxis.set_major_formatter(FuncFormatter(_pace_label))
    if note:
        ax.annotate("; ".join(note), (0, 1), xycoords="axes fraction",
                    xytext=(2, 4), textcoords="offset points", va="bottom",
                    fontsize=8, color=INK_SOFT)
    _widen_if_single_date(ax, [d for d, _ in pace["steady"] + pace["hard"]])
    _date_axis(ax)
    _legend(ax, below=True)
    fig.tight_layout()


# ---------------------------------------------------------------------------
# Chart 3: predicted half-marathon time
# ---------------------------------------------------------------------------
def draw_predicted(fig, history, goal_seconds, label="half-marathon"):
    title = f"Predicted {label} time"
    if not history:
        _message(fig, title, "No best times yet.\nAdd a race result or "
                             "personal best on the Best Times tab.")
        return
    ax = _new_axes(fig, title, "Predicted time  -  faster is higher")
    dates = [d for d, _ in history]
    times = [t for _, t in history]

    # One result gives a single dot; more give a line through the dots.
    ax.plot(dates, times, color=BLUE, linewidth=2, marker="o", markersize=7,
            markeredgecolor=SURFACE, markeredgewidth=1.5,
            label="Predicted from your best times")
    if goal_seconds:
        ax.axhline(goal_seconds, color=INK_SOFT, linestyle="--",
                   linewidth=1.2,
                   label=f"Goal ({fitness.format_time(goal_seconds)})")

    # Label the latest point directly, so the number is easy to read.
    # Put it on the side away from the goal line so the two never overlap.
    below_goal = bool(goal_seconds) and times[-1] > goal_seconds
    ax.annotate(fitness.format_time(times[-1]), (dates[-1], times[-1]),
                textcoords="offset points",
                xytext=(0, -18 if below_goal else 10), ha="center",
                fontsize=10, color=INK)

    values = times + ([goal_seconds] if goal_seconds else [])
    low, high = min(values), max(values)
    pad = max(120, (high - low) * 0.15)          # at least 2 minutes of room
    ax.set_ylim(high + pad, low - pad)           # reversed: faster on top
    span = high - low + 2 * pad
    step = 300 if span < 7200 else (900 if span < 28800 else 3600)
    ax.yaxis.set_major_locator(MultipleLocator(step))
    ax.yaxis.set_major_formatter(FuncFormatter(_time_label))
    _widen_if_single_date(ax, dates)
    _date_axis(ax)
    _legend(ax, below=True)
    fig.tight_layout()


# ---------------------------------------------------------------------------
# Chart 4: fueling (carbs per hour on each fueled run)
# ---------------------------------------------------------------------------
GI_STYLE = {   # stomach rating -> (colour name, marker, legend text)
    "none": ("BLUE", "o", "Stomach fine"),
    "mild": ("ORANGE", "s", "Mild trouble"),
    "severe": ("RED", "D", "Severe trouble"),
}


def draw_fueling(fig, points, goal):
    """points: [(date, carbs_per_hour, gi_rating)], oldest first."""
    title = "Fueling: carbs per hour on long runs"
    if not points:
        _message(fig, title, "No fueling logged yet.\nSave a fueling log "
                             "after a long run and it will appear here.")
        return
    ax = _new_axes(fig, title, "Carbs (g per hour)")
    dates = [d for d, _, _ in points]
    carbs = [c for _, c, _ in points]
    if len(points) > 1:
        ax.plot(dates, carbs, color=GRID, linewidth=2, zorder=1)
    for rating, (colour, marker, label) in GI_STYLE.items():
        chosen = [(d, c) for d, c, g in points if g == rating]
        if chosen:
            ax.scatter([d for d, _ in chosen], [c for _, c in chosen],
                       color=globals()[colour], marker=marker, s=52,
                       edgecolor=SURFACE, linewidth=1.5, zorder=3,
                       label=label)
    ax.axhline(goal, color=INK_SOFT, linestyle="--", linewidth=1.2,
               label=f"Fueling goal ({goal:g} g/h)")
    ax.set_ylim(0, max(70, goal + 10, max(carbs) + 10))
    ax.yaxis.set_major_locator(MultipleLocator(10))
    _widen_if_single_date(ax, dates)
    _date_axis(ax)
    _legend(ax, below=True)
    fig.tight_layout()


def _widen_if_single_date(ax, dates):
    """With every point on one day the x range is zero wide; give it room."""
    if len(set(dates)) == 1:
        ax.set_xlim(dates[0] - timedelta(days=15), dates[0] + timedelta(days=15))
