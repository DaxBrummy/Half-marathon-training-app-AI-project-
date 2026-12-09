#!/bin/bash
# Run Planner background helper (Mac).
#
#   ./autostart.sh install     start Run Planner automatically every time you log in
#   ./autostart.sh uninstall   stop doing that (your data is not touched)
#   ./autostart.sh status      is it running? is phone access on?
#   ./autostart.sh logs        watch what the app is saying (Ctrl+C to leave)
#   ./autostart.sh phone-on    reach it from your phone over Tailscale (private)
#   ./autostart.sh phone-off   turn phone access off again
#
DIR="$(cd "$(dirname "$0")" && pwd)"
PY="$DIR/venv/bin/python"
LABEL="com.runplanner.app"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG="$HOME/Library/Logs/RunPlanner.log"
DOMAIN="gui/$(id -u)"
PORT=8765
URL="http://127.0.0.1:$PORT"

say() { printf '%s\n' "$*"; }
die() { printf 'Problem: %s\n' "$*" >&2; exit 1; }

[ -x "$PY" ] || die "I can't find $PY. Start the app once with start.command first, so its setup runs."

loaded()  { launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1; }
running() { curl -s -o /dev/null --max-time 2 "$URL"; }
restart() { loaded && launchctl kickstart -k "$DOMAIN/$LABEL" >/dev/null 2>&1; }

tailscale_cli() {
  if command -v tailscale >/dev/null 2>&1; then command -v tailscale; return; fi
  local app="/Applications/Tailscale.app/Contents/MacOS/Tailscale"
  [ -x "$app" ] && { echo "$app"; return; }
  return 1
}

case "${1:-}" in
install)
  if running && ! loaded; then
    die "Run Planner is already running in a window. Close that window (or press Ctrl+C there), then run this again."
  fi
  mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
  "$PY" "$DIR/service_setup.py" plist "$DIR" "$PY" "$LOG" > "$PLIST" || die "couldn't write $PLIST"
  launchctl bootout "$DOMAIN/$LABEL" >/dev/null 2>&1
  launchctl bootstrap "$DOMAIN" "$PLIST" || die "launchctl refused it. Try: launchctl bootstrap $DOMAIN $PLIST"
  for _ in 1 2 3 4 5 6 7 8; do running && break; sleep 1; done
  if running; then
    say "Done. Run Planner now starts by itself when you log in, and is running now at $URL"
  else
    say "Installed, but the app isn't answering yet. Check ./autostart.sh logs"
  fi
  ;;
uninstall)
  launchctl bootout "$DOMAIN/$LABEL" >/dev/null 2>&1
  rm -f "$PLIST"
  say "Auto-start removed. Your runs and plans are untouched."
  ;;
status)
  loaded  && say "Auto-start: installed and loaded" || say "Auto-start: not installed"
  running && say "App:        answering at $URL" || say "App:        not answering"
  if TS="$(tailscale_cli)"; then
    say "Tailscale serve:"; "$TS" serve status 2>&1 | sed 's/^/  /'
  else
    say "Tailscale:  not found on this Mac"
  fi
  [ -f "$DIR/allowed_hosts.txt" ] && { say "Extra names allowed:"; grep -v '^#' "$DIR/allowed_hosts.txt" | sed 's/^/  /'; }
  ;;
logs)
  [ -f "$LOG" ] || die "no log yet ($LOG). Auto-start has not run."
  tail -n 60 -f "$LOG"
  ;;
phone-on)
  TS="$(tailscale_cli)" || die "Tailscale isn't installed. Install it from tailscale.com/download, sign in, then run this again."
  NAME="$("$TS" status --json 2>/dev/null | "$PY" "$DIR/service_setup.py" tailscale-name)" \
    || die "I couldn't read this Mac's Tailscale name. Open the Tailscale app, make sure you're signed in and connected, and that MagicDNS is on (login.tailscale.com/admin/dns)."
  "$PY" "$DIR/service_setup.py" set-hosts "$DIR" "$NAME" || die "couldn't save allowed_hosts.txt"
  say "This Mac's Tailscale name: $NAME"
  say "Turning on private Tailscale access (only devices signed in to your Tailscale account can reach it)..."
  if ! "$TS" serve --bg "$PORT" 2>&1; then
    "$TS" serve https / "http://127.0.0.1:$PORT" 2>&1 || die "Tailscale refused. If it printed a link, open it to enable HTTPS for your tailnet, then run this again."
  fi
  if loaded; then restart; say "Restarted Run Planner so it answers to that name."
  else say "Now quit and start Run Planner again (start.command) so it answers to that name."; fi
  say
  say "On your phone (Tailscale app on and signed in), open:  https://$NAME/"
  say "Tip: your Mac must be awake. System Settings > Battery/Energy can stop it sleeping while plugged in."
  ;;
phone-off)
  if TS="$(tailscale_cli)"; then "$TS" serve reset 2>&1 || true; fi
  "$PY" "$DIR/service_setup.py" set-hosts "$DIR"
  loaded && restart
  say "Phone access is off. Run Planner answers only on this Mac again."
  ;;
*)
  sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'
  ;;
esac
