"""
webapp/strava_views.py - The Strava page: connect, sync now, disconnect.

The real work (talking to Strava, turning activities into runs) is in
strava_sync.py. Connecting is a three-step hand-off:
  1. /strava/connect sends your browser to Strava with a one-time "state"
     value we saved first.
  2. You approve on Strava; Strava sends the browser back to /strava/callback
     with a one-time code and the same state.
  3. We check the state matches (so nobody else can trigger a connection),
     swap the code for tokens, and run a first sync.
"""

import hmac
import secrets

from flask import (Blueprint, flash, redirect, render_template, request,
                   url_for)

import db
import strava_sync
import weather_lookup
from webapp.helpers import db_path, today
from webapp.viewmodels import strava_view

bp = Blueprint("strava", __name__, url_prefix="/strava")


def _redirect_uri():
    """Where Strava sends you back. Always 127.0.0.1 (the name you give
    Strava as the "Authorization Callback Domain"), this app's own port."""
    port = request.host.partition(":")[2]
    return f"http://127.0.0.1{':' + port if port else ''}/strava/callback"


def _fetch():
    """The function used to talk to Strava. A function (not a direct call) so
    tests can replace it with a pretend Strava: app.config["STRAVA_FETCH"]."""
    from flask import current_app
    return current_app.config.get("STRAVA_FETCH", strava_sync.fetch)


def _weather_fetch():
    """The function used to look up temperatures (replaceable by tests:
    app.config["WEATHER_FETCH"])."""
    from flask import current_app
    return current_app.config.get("WEATHER_FETCH", weather_lookup.fetch)


@bp.route("")
def page():
    """The Strava page: status, set-up steps and the keys form."""
    return render_template("strava.html", page="Strava",
                           v=strava_view(db_path()),
                           callback_uri=_redirect_uri())


@bp.route("/keys", methods=["POST"])
def save_keys():
    """Check and save the Client ID and Secret you paste in."""
    client_id = request.form.get("client_id", "").strip()
    secret = request.form.get("client_secret", "").strip()
    days = request.form.get("start_days", "30")
    days = int(days) if days.isdigit() else 30
    if days not in strava_sync.START_DAY_CHOICES:
        days = 30
    link = db.get_strava(db_path())
    if not secret:                       # left blank: keep the saved secret
        secret = link["client_secret"] or ""
    if not client_id.isdigit():
        flash("The Client ID is a number (it is shown on Strava's "
              "\"My API Application\" page).", "error")
        return redirect(url_for("strava.page"))
    if len(secret) < 10 or " " in secret:
        flash("Paste the Client Secret exactly as Strava shows it.", "error")
        return redirect(url_for("strava.page"))
    changed = (client_id != (link["client_id"] or "")
               or secret != (link["client_secret"] or ""))
    db.save_strava(db_path(), client_id=client_id, client_secret=secret,
                   start_days=days)
    if changed and link["refresh_token"]:
        strava_sync.disconnect(db_path(), _fetch())   # old login is void
    flash("Saved. Now press Connect to Strava.", "ok")
    return redirect(url_for("strava.page"))


@bp.route("/connect")
def connect():
    """Send your browser to Strava to approve the connection."""
    link = db.get_strava(db_path())
    if not link["client_id"] or not link["client_secret"]:
        flash("Enter your Client ID and Secret first.", "error")
        return redirect(url_for("strava.page"))
    state = secrets.token_urlsafe(24)
    db.save_strava(db_path(), oauth_state=state)
    return redirect(strava_sync.authorize_url(
        link["client_id"], _redirect_uri(), state))


@bp.route("/callback")
def callback():
    """Strava sends you back here; finish connecting and sync once."""
    link = db.get_strava(db_path())
    expected = link["oauth_state"] or "\0"
    sent = request.args.get("state", "")
    if not hmac.compare_digest(sent.encode(), expected.encode()):
        flash("That Strava connection didn't match. Press Connect to "
              "Strava again.", "error")
        return redirect(url_for("strava.page"))
    db.save_strava(db_path(), oauth_state=None)      # one use only
    if request.args.get("error") or not request.args.get("code"):
        flash("Strava was not connected (you chose not to allow it).",
              "info")
        return redirect(url_for("strava.page"))
    try:
        name = strava_sync.connect_with_code(
            request.args["code"], request.args.get("scope", ""), db_path(),
            _fetch())
    except strava_sync.StravaProblem as problem:
        flash(str(problem), "error")
        return redirect(url_for("strava.page"))
    flash(f"Connected to Strava as {name}.", "ok")
    return _run_sync()


def _run_sync():
    """Run a sync and show what happened."""
    try:
        result = strava_sync.sync(db_path(), today=today(), fetch=_fetch(),
                                  weather_fetch=_weather_fetch())
    except strava_sync.StravaProblem as problem:
        flash(str(problem), "error")
    else:
        flash(result["message"], "ok")
    return redirect(url_for("strava.page"))


@bp.route("/sync", methods=["POST"])
def sync_now():
    """The Sync now button."""
    return _run_sync()


@bp.route("/auto", methods=["POST"])
def auto():
    """Pause or resume the automatic check."""
    on = request.form.get("auto") == "1"
    db.save_strava(db_path(), auto_sync=1 if on else 0)
    flash("Automatic syncing is on." if on else
          "Automatic syncing is paused. \"Sync now\" still works.", "ok")
    return redirect(url_for("strava.page"))


@bp.route("/disconnect", methods=["POST"])
def disconnect():
    """Forget the Strava login (imported runs stay)."""
    strava_sync.disconnect(db_path(), _fetch())
    flash("Disconnected from Strava. Runs already in your log stay.", "ok")
    return redirect(url_for("strava.page"))
