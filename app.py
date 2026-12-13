"""
app.py - The entry point for the PUBLIC DEMO of the Run Planner.

Your real app starts from main.py and uses your real database. This file is
for a web host (Vercel looks for a file called app.py that defines `app`). It
builds a brand-new database of made-up data (demo_data.py) in a temporary
folder every time it starts, and never reads or writes your real database.

To try it on your own computer:   python3 -m flask --app app run --port 8766
"""

import os
import tempfile

# matplotlib (the charts) wants a writable folder for its font cache, and a
# web host's home folder is read-only.
os.environ.setdefault("MPLCONFIGDIR", os.path.join(tempfile.gettempdir(),
                                                   "run_planner_matplotlib"))

import demo_data                    # noqa: E402  (after the line above)
from webapp import create_app       # noqa: E402


def make_app():
    """A demo app on its own fresh, made-up database (one per process, so two
    copies running side by side never touch the same file)."""
    folder = tempfile.mkdtemp(prefix="run_planner_demo_")
    path = os.path.join(folder, "run_planner_demo.db")
    demo_data.build_demo_db(path)
    return create_app(path, demo=True)


app = make_app()
