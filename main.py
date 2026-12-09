"""
main.py - Start the web version of the Run Planner.

Run it from the project folder with:   python3 main.py
It starts a small server on this computer only (http://127.0.0.1:8765) and
opens your browser. Press Ctrl+C in the terminal to stop it.
"""

import os
import sys
import threading
import webbrowser

import backup
import db
import service_setup
import strava_sync
from webapp import create_app

HOST = "127.0.0.1"      # this computer only; never reachable from other devices
# Not 5000: on recent macOS versions that port is used by AirPlay Receiver.
PORT = 8765


def main():
    # 1. Make sure the database file and all tables exist.
    db.init_db()
    # 2. A brand-new install has no goals yet; the dashboard asks for the
    #    first one. (An existing profile is migrated to Goal #1 automatically.)
    # 3. Weekly backup and health check; neither may stop the app starting.
    try:
        backup.weekly_backup(db.DB_PATH)
        healthy, message = backup.check_database(db.DB_PATH)
        if not healthy:
            print(f"WARNING: {message} Restore a backup from the Backup page.")
    except Exception as error:
        print(f"Backup skipped: {error}")

    # Optional extra names the app answers to (for phone access over
    # Tailscale); see autostart.sh.
    names = service_setup.apply_hosts_file(os.path.dirname(os.path.abspath(__file__)))
    app = create_app(db.DB_PATH)
    app.config["AUTO_BACKUP"] = True   # keep backing up while left running
    strava_sync.start_background(db.DB_PATH)   # 15-minute Strava check (if connected)
    url = f"http://{HOST}:{PORT}"
    print(f"Run Planner is running at {url}\nPress Ctrl+C to stop.")
    if names:
        print("Also answering to: " + ", ".join(names))
    if not os.environ.get("RUN_PLANNER_NO_BROWSER"):   # background runs skip it
        threading.Timer(1.0, webbrowser.open, args=[url]).start()
    try:
        # debug=False: debug mode restarts the server on every code change,
        # which would start two copies and open two browser tabs.
        app.run(host=HOST, port=PORT, debug=False)
    except OSError:
        sys.exit(f"Couldn't start: port {PORT} is already in use. Is the app "
                 f"already running in another terminal window?")


if __name__ == "__main__":
    main()
