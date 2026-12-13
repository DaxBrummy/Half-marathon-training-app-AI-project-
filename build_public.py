"""
build_public.py - Copy the CSS and JavaScript into public/static/.

The hosting service for the public demo (Vercel) serves static files from a
folder called public/ and ignores Flask's own static folder. Run this after
changing anything in webapp/static/ and commit the result:

    python3 build_public.py

tests/test_demo.py fails if public/static/ is out of date, so it cannot be
forgotten.
"""

import shutil
from pathlib import Path

HERE = Path(__file__).parent
SOURCE = HERE / "webapp" / "static"
TARGET = HERE / "public" / "static"


def build():
    """Make public/static/ an exact copy of webapp/static/. Returns the names
    of the files copied."""
    if TARGET.exists():
        shutil.rmtree(TARGET)
    TARGET.mkdir(parents=True)
    names = []
    for source in sorted(SOURCE.iterdir()):
        if source.is_file() and not source.name.startswith("."):
            shutil.copy2(source, TARGET / source.name)
            names.append(source.name)
    return names


if __name__ == "__main__":
    print("Copied:", ", ".join(build()))
