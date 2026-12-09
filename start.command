#!/bin/bash
# Double-click this file to start Run Planner (Mac).
cd "$(dirname "$0")" || exit 1

URL="http://127.0.0.1:8765"
if curl -s -o /dev/null --max-time 2 "$URL"; then
  echo "Run Planner is already running. Opening it..."
  open "$URL"
  exit 0
fi

if [ ! -x venv/bin/python ]; then
  echo "First run: setting things up (needs internet, takes a minute)..."
  python3 -m venv venv && ./venv/bin/pip install -r requirements.txt || {
    echo "Setup failed. See the messages above."; read -r -p "Press Return to close."; exit 1; }
fi

./venv/bin/python main.py
echo
read -r -p "Run Planner stopped. Press Return to close."
