"""
webapp - the web version of the Half Marathon Trainer.

HOW IT WORKS (the short version):
  * Flask is a small Python library that runs a web server. You write
    "routes": Python functions that run when your browser asks for a page
    (like /plan) and return the HTML to show.
  * The server runs ONLY on your own computer (127.0.0.1), so nothing is on
    the internet and nobody else can open it.
  * The pages are "templates": HTML files with small {{ placeholders }} that
    Flask fills in with data. Jinja is the template language Flask uses.
  * The database, planning, fitness and fueling code is plain Python
    with no web code in it; these pages just present it.

create_app() builds the Flask application. It is a function (the "application
factory" pattern) so tests can build an app that points at a temporary
database.
"""

import hmac
import os
import secrets
import sqlite3
from datetime import date

from flask import Flask, abort, flash, render_template, request, session

import backup
import config
import dashboard
import db
import goals
import plan_changes
import plan_store
import weather_adjust

# The only host names a browser on this computer will use. Refusing any other
# Host header stops a malicious web page from talking to the app by tricking
# your browser (a "DNS rebinding" attack).
LOCAL_HOSTS = {"127.0.0.1", "localhost"}


def extra_allowed_hosts(text=None):
    """
    Extra host names you choose to allow, from the environment variable
    HALF_MARATHON_ALLOWED_HOSTS (comma-separated, exact names, no wildcards).
    Example: "my-mac.tail1234.ts.net" lets a private Tailscale address work.
    """
    if text is None:
        text = os.environ.get("HALF_MARATHON_ALLOWED_HOSTS", "")
    return {part.strip().lower() for part in text.split(",") if part.strip()}

# Pages that are reached from another page rather than having a tab of their
# own: while one is open, its parent's tab is the highlighted one.
PARENT_TAB = {"/vdot": "/best-times"}

# The public DEMO (see demo_data.py and app.py) switches these pages off: they
# would read or replace the whole database, or talk to Strava, and a public
# demo has no real data or Strava account.
DEMO_OFF_PREFIXES = ("/backup", "/strava", "/log/import")
DEMO_SECRET = "run-planner-demo-not-a-secret"


def demo_blocked(path):
    """True for a page the public demo does not offer."""
    return any(path.startswith(prefix) for prefix in DEMO_OFF_PREFIXES)

# (url, label, built-in-step). A page whose step is not in BUILT_STEPS would show
# a placeholder; every step is built now, so none do.
NAV = [
    ("/", "Dashboard", 1),
    ("/goals", "Goals", 8),
    ("/plan", "Plan", 2),
    ("/log", "Training Log", 3),
    ("/review", "Weekly Review", 6),
    ("/fueling", "Fueling", 4),
    ("/best-times", "Best Times", 3),
    ("/plan-changes", "Plan Changes", 5),
    ("/charts", "Charts", 6),
    ("/race-day", "Race Day", 2),
    ("/backup", "Backup", 7),
]
BUILT_STEPS = {1, 2, 3, 4, 5, 6, 7, 8}      # every page is built


def create_app(db_path=None, demo=False):
    """
    Build the web app. `demo=True` makes the public demo: sample data only, no
    Backup, Strava or file import, a banner on every page, and it answers to
    any host name (the host check protects a private app on your own computer;
    a demo with made-up data has nothing to protect).
    """
    app = Flask(__name__)
    app.config["DEMO"] = bool(demo)
    app.config["DB_PATH"] = str(db_path or db.DB_PATH)
    app.config["ALLOWED_HOSTS"] = LOCAL_HOSTS | extra_allowed_hosts()
    app.config["BACKUP_FOLDER"] = str(backup.DEFAULT_FOLDER)   # tests override
    app.config["MAX_CONTENT_LENGTH"] = 600 * 1024 * 1024   # biggest upload (Apple Health exports are big)
    app.config["MAX_FORM_PARTS"] = 5000       # a review page has many fields
    # The secret key signs the cookie that holds your session (the CSRF token
    # and the little "Saved." messages). A fresh random one each start is fine
    # for a personal app; it only means open forms expire if you restart.
    # (The demo may run as several copies at once, which must all agree on the
    # key, so it uses a fixed one: it protects nothing but made-up data.)
    app.secret_key = (os.environ.get("RUN_PLANNER_SECRET") or DEMO_SECRET
                      if demo else secrets.token_hex(32))
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

    def csrf_token():
        """
        A random value kept in your session and placed in every form. A
        form submission is only accepted if it carries the matching value,
        which stops another website from submitting a form to this app
        behind your back (a "CSRF" attack).
        """
        if "csrf" not in session:
            session["csrf"] = secrets.token_hex(16)
        return session["csrf"]

    app.jinja_env.globals["csrf_token"] = csrf_token
    # The temperatures between which weather is not allowed for (read each
    # time, so a changed setting in weather_adjust.py shows up in the texts).
    app.jinja_env.globals["ideal_range"] = lambda: (
        weather_adjust.IDEAL_LOW_F, weather_adjust.IDEAL_HIGH_F)

    @app.before_request
    def guard_and_update_plan():
        # 1. Only answer requests addressed to this computer (the public
        #    demo answers to any name, but skips the pages it switches off).
        if app.config["DEMO"]:
            if demo_blocked(request.path):
                return render_template(
                    "message.html", title="Not part of the demo",
                    message="Backup, Strava and file import are switched off "
                            "in this demo, which only has made-up data."), 403
        elif request.host.split(":")[0].lower() not in app.config["ALLOWED_HOSTS"]:
            abort(400)
        # 2. Every form submission must carry this session's CSRF token.
        if request.method == "POST":
            sent = request.form.get("csrf_token", "")
            expected = session.get("csrf", "\0")
            if not hmac.compare_digest(sent.encode(), expected.encode()):
                abort(400)
        # 3. Make any plan change that is due (new fitness, missed runs...)
        #    and log it, so the plan keeps up without you asking. Every
        #    change can be reverted on the Plan Changes page. It must never
        #    break a page.
        if request.endpoint != "static":
            try:
                # Keep the plan following the right goal (a race just
                # finished, a sooner race was added...), and keep a
                # maintenance plan topped up.
                when = app.config.get("TODAY")
                outcome = plan_store.follow_goals(
                    when, app.config["DB_PATH"])
                if outcome and outcome[1] == "ok":
                    flash(*outcome)
                plan_store.maintain_upkeep(when, app.config["DB_PATH"])
            except Exception as error:      # pragma: no cover - safety net
                app.logger.warning("Could not check goals: %s", error)
            try:
                plan_changes.apply_automatic_changes(
                    today=app.config.get("TODAY"),
                    db_path=app.config["DB_PATH"])
            except Exception as error:      # pragma: no cover - safety net
                app.logger.warning("Could not update the plan: %s", error)

    @app.before_request
    def weekly_backup_check():
        """The app now stays running for weeks, so back up from here. Checks
        at most once an hour; only the real app turns it on (not tests)."""
        if not app.config.get("AUTO_BACKUP") or request.endpoint == "static":
            return
        import time
        last = app.config.get("_backup_checked", 0)
        if time.time() - last < 3600:
            return
        app.config["_backup_checked"] = time.time()
        try:
            backup.weekly_backup(app.config["DB_PATH"],
                                 app.config["BACKUP_FOLDER"],
                                 app.config.get("TODAY"))
        except Exception as error:          # pragma: no cover - safety net
            app.logger.warning("Automatic backup skipped: %s", error)

    @app.context_processor
    def page_chrome():
        """Values every page needs (header and navigation)."""
        here = PARENT_TAB.get(request.path, request.path)
        nav = [{"url": url, "label": label, "active": url == here}
               for url, label, _step in NAV
               if not (app.config["DEMO"] and demo_blocked(url))]
        try:
            target = goals.view_target(app.config["DB_PATH"],
                                       app.config.get("TODAY"))
            if target["race_date"] is not None:
                days_left = (target["race_date"]
                             - (app.config.get("TODAY") or date.today())).days
                countdown = dashboard.countdown_text(days_left)
            else:
                countdown = ""
            if target["kind"] == "maintain":
                weekly = target["weekly_miles"]
                goal_text = (f"{weekly:g} mi/week" if weekly
                             else "Maintain fitness")
            elif target["goal_seconds"]:
                goal_text = config.format_hms(target["goal_seconds"])
            else:
                goal_text = ""
            notice, notice_link = "", ""
            mismatch = plan_store.plan_mismatch(
                app.config.get("TODAY"), app.config["DB_PATH"])
            if mismatch and plan_store.switch_needs_confirmation(
                    mismatch, app.config.get("TODAY")):
                notice = (f"\"{mismatch['target']['name']}\" is now your "
                          "priority goal, but your plan still follows "
                          f"\"{mismatch['old']['name']}\".")
                notice_link = "/plan/switch"
            elif mismatch:
                notice = (f"\"{mismatch['target']['name']}\" is now your "
                          "priority goal, but your plan still follows "
                          + (f"\"{mismatch['old']['name']}\""
                             if mismatch["old"] else "an earlier goal")
                          + ". Add a race result on the Best Times page and "
                          "the plan will switch automatically.")
            sub_text = ""
            undo = None
            if request.path in ("/", "/plan", "/goals"):
                undo = plan_store.undo_info(app.config.get("TODAY"),
                                            app.config["DB_PATH"])
            for item in nav:
                if item["url"] == "/plan-changes":
                    item["badge"] = len(plan_changes.unseen_changes(
                        app.config["DB_PATH"]))
            return {
                "sub_text": sub_text, "plan_notice": notice,
                "plan_notice_link": notice_link, "undo": undo,
                "race_name": (target["name"] if target["goal"] else ""),
                "countdown": countdown,
                "goal_text": goal_text,
                "nav": nav,
                "demo": app.config["DEMO"],
            }
        except sqlite3.Error:
            # A damaged data file must not stop the Backup page from opening:
            # that is where you restore a good copy.
            return {"race_name": "", "countdown": "",
                    "goal_text": "--", "sub_text": "",
                    "nav": nav, "demo": app.config["DEMO"]}

    from webapp import (backup_views, besttimes_views, calendar_views, chart_views, fueling_views, goal_views, log_views, plan_change_views,
                        plan_views, race_views, review_views, strava_views,
                        vdot_views, views)
    app.register_blueprint(views.bp)
    app.register_blueprint(goal_views.bp)
    app.register_blueprint(plan_views.bp)
    app.register_blueprint(race_views.bp)
    app.register_blueprint(log_views.bp)
    app.register_blueprint(besttimes_views.bp)
    app.register_blueprint(fueling_views.bp)
    app.register_blueprint(plan_change_views.bp)
    app.register_blueprint(plan_change_views.legacy)
    app.register_blueprint(chart_views.bp)
    app.register_blueprint(review_views.bp)
    app.register_blueprint(vdot_views.bp)
    app.register_blueprint(backup_views.bp)
    app.register_blueprint(calendar_views.bp)
    app.register_blueprint(strava_views.bp)
    if demo:
        from webapp import demo_views
        app.register_blueprint(demo_views.bp)

    @app.errorhandler(400)
    def bad_request(error):
        return render_template(
            "message.html", title="That page expired",
            message="Your form couldn't be checked, usually because the app "
                    "was restarted or the page was open for a long time. Go "
                    "back, reload the page and try again."), 400

    @app.errorhandler(413)
    def too_large(error):
        return render_template(
            "message.html", title="That file is too big",
            message="Uploads are limited to 600 MB. Backup files are "
                    "normally far smaller. Apple Health exports can be "
                    "bigger: if yours is, ask for the date range you need "
                    "from another app (Strava or Garmin) instead."), 413

    @app.errorhandler(404)
    def not_found(error):
        return render_template("message.html", title="Page not found",
                               message="There's no page at that address."), 404

    return app
