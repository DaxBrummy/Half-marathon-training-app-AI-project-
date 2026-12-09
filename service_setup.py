"""
service_setup.py - Helpers for running Run Planner in the background on a Mac
and reaching it from your phone over Tailscale.

Kept as plain functions so they can be tested. autostart.sh calls the
command-line part at the bottom.
"""

import json
import os
import plistlib
import sys
from pathlib import Path

LABEL = "com.runplanner.app"
HOSTS_FILE = "allowed_hosts.txt"
LOG_NAME = "RunPlanner.log"


def build_plist(project_dir, python, log_path):
    """The launchd agent that starts the app at login and keeps it running."""
    project_dir = str(project_dir)
    return plistlib.dumps({
        "Label": LABEL,
        "ProgramArguments": [str(python), str(Path(project_dir) / "main.py")],
        "WorkingDirectory": project_dir,
        "RunAtLoad": True,
        "KeepAlive": True,                 # restart if it ever stops
        "ThrottleInterval": 10,
        "EnvironmentVariables": {"RUN_PLANNER_NO_BROWSER": "1",
                                 "PYTHONUNBUFFERED": "1"},
        "StandardOutPath": str(log_path),
        "StandardErrorPath": str(log_path),
    })


def parse_tailscale_name(status_json):
    """This computer's Tailscale name (like my-mac.tail1234.ts.net) from the
    output of `tailscale status --json`, or None."""
    try:
        data = json.loads(status_json)
        name = (data.get("Self") or {}).get("DNSName") or ""
    except (ValueError, AttributeError):
        return None
    name = name.strip().rstrip(".").lower()
    return name or None


def read_hosts_file(project_dir):
    """Names listed in allowed_hosts.txt (one per line, # for comments)."""
    path = Path(project_dir) / HOSTS_FILE
    if not path.exists():
        return []
    names = []
    for line in path.read_text().splitlines():
        line = line.split("#", 1)[0].strip().lower()
        if line:
            names.append(line)
    return names


def write_hosts_file(project_dir, names):
    path = Path(project_dir) / HOSTS_FILE
    if not names:
        if path.exists():
            path.unlink()
        return
    path.write_text("# Extra names the app answers to (see autostart.sh).\n"
                    + "\n".join(names) + "\n")


def apply_hosts_file(project_dir, environ=None):
    """Called at start-up: let allowed_hosts.txt supply the allowed names,
    unless you already set HALF_MARATHON_ALLOWED_HOSTS yourself."""
    environ = os.environ if environ is None else environ
    names = read_hosts_file(project_dir)
    if names and not environ.get("HALF_MARATHON_ALLOWED_HOSTS"):
        environ["HALF_MARATHON_ALLOWED_HOSTS"] = ",".join(names)
    return names


def _main(argv):
    command, args = argv[1], argv[2:]
    if command == "plist":                    # project_dir python log_path
        sys.stdout.buffer.write(build_plist(*args))
    elif command == "tailscale-name":         # reads status JSON on stdin
        name = parse_tailscale_name(sys.stdin.read())
        if not name:
            sys.exit(1)
        print(name)
    elif command == "set-hosts":              # project_dir [name ...]
        write_hosts_file(args[0], args[1:])
    else:
        sys.exit(f"unknown command {command}")


if __name__ == "__main__":
    _main(sys.argv)
