# Run Planner

A personal running app that runs on your own computer (Python, Flask, SQLite,
plain HTML/CSS/JavaScript). It builds a training plan for a race (or for
general fitness), tracks your runs and fueling, predicts your finish time,
and suggests plan changes that you approve or reject. Nothing leaves your
computer unless you turn on phone access yourself.

All your data is one file, `half_marathon.db`, in this folder. (The file and
folder names still say "half marathon" from the first version; the app itself
handles any race distance.)

## Run it

First time, from this folder in Terminal:

    chmod +x start.command autostart.sh
    xattr -d com.apple.quarantine start.command autostart.sh 2>/dev/null

Then either:

* double-click `start.command` (it sets itself up on the first run), or
* `./autostart.sh install` to start it at every login with no window.
  Look at `./autostart.sh status` or `./autostart.sh logs` if it seems off;
  `./autostart.sh uninstall` removes it (your data is not touched).

The app answers at http://127.0.0.1:8765 and listens on this computer only.
After changing the code, restart the background copy with:

    launchctl kickstart -k gui/$(id -u)/com.runplanner.app

Run the tests with:

    python3 -m unittest discover -s tests -t .

## Running your own copy (sharing the app)

This repository holds the app, not anybody's data. `half_marathon.db` and the
backups are left out of Git (see `.gitignore`), so a fresh copy starts empty
and keeps its own data. There is no separate "empty" version to make.

1. **Get the code.** On GitHub choose Code, then Download ZIP, and unzip it
   (or use `git clone`, which makes updates easier).
2. **Python 3.** Any recent Python 3 should do (it was built with 3.13).
   Check with `python3 --version`; on Windows install it from python.org and
   tick "Add Python to PATH".
3. **Start it.**
   * Mac: follow "Run it" above (the `chmod` and `xattr` lines, then
     double-click `start.command`). The first run sets itself up and needs
     internet.
   * Windows or Linux: in a terminal in the project folder run
     `python -m venv venv`, activate it (`venv\Scripts\activate` on Windows,
     `source venv/bin/activate` on Linux), then `pip install -r requirements.txt`
     and `python main.py`. `start.command` and `autostart.sh` are Mac-only, and
     this route has not been tested on Windows.
4. **First launch.** A new empty `half_marathon.db` is created in the folder
   and the Dashboard asks for a first goal.
5. **Strava is optional.** Runs can be added by hand or imported from a Strava,
   Garmin, Apple Health or CSV file. To connect Strava automatically, register
   your own Strava API application and paste its Client ID and Secret on the
   app's Strava page. They are stored only in that person's own database.
6. **Updates.** `git pull` fetches new versions, and the app upgrades its
   database by itself on start-up. After downloading a new ZIP instead, copy
   your `half_marathon.db` into the new folder.

Good to know:

* The file-import page assumes the America/Denver time zone until you change
  the time zone box on that page.
* The altitude tip on the Race Day page only appears when the race name
  contains "Salt Lake".
* Never send anyone `half_marathon.db` or a backup file: they hold your runs,
  health data and Strava keys. Share the code link instead.
* The app only answers on the computer it runs on (127.0.0.1) and has no
  login.

## The pages

| Page | What it does |
|---|---|
| Dashboard | Today's workout (with a quick log), countdown, race outlook, plan suggestions waiting, and the week once: tap a day tile to see that day's plan, what you did and any extra workouts |
| Goals | Your races or fitness goals; one is current, others are next or past |
| Plan | The full training plan; edit, swap or rest any day, set each week's long-run day, time off (sick or travelling), undo, rebuild, calendar export |
| Training Log | Browse your past runs (totals, search, filter by type or period, sort, jump from the Plan to any run); add a run by hand (one tidy row of same-sized boxes; choosing Strength hides distance, temperature and pace and calls the time "Duration") or import from Strava, Garmin, Apple Health or a CSV |
| Weekly Review | Look back at any week: planned vs done, EVERY workout you did (runs, cross-training, strength, anything else from Strava), totals, how it compares with the 4 weeks before, 8-week and monthly miles, long-run progression, predicted time and a best-times history |
| Strava (link on Training Log) | Connect once and workouts are added automatically about every 15 minutes; Sync now, pause or disconnect |
| Fueling | **Your fueling goal** (grams of carbs per hour, 30 to 100; 60 until you change it) at the top, with a choice of working up to it gradually or using it on every long run; recommended fueling for upcoming long runs built around that goal (the race-day plan and the fueling chart follow it too); any single upcoming run can be given its own amount by hand (it shows on the Plan page and Dashboard too, and **Back to the plan's amount** undoes it); log what you ate and drank and how your stomach felt |
| Best Times | Race results and PBs (with an optional race temperature). They set your fitness score (VDOT), your paces and your predicted finish. The round **?** next to the fitness score opens **What is VDOT?** |
| What is VDOT? | (Reached from the **?** links on the Dashboard and Best Times; no tab of its own.) What the fitness score is, the four-step calculation worked through with your own result, how the app picks your score from races and tempo runs, what it is used for, what it can't tell you, and a table of scores against race times |
| Plan Changes | The plan updates itself (new fitness, missed workouts, a heart-rate rise, two weeks of weekly scores outside the limits). Each change is logged here and can be reverted |
| Charts | Weekly mileage, pace trend, predicted time, fueling. Hover or click for details; each chart also has a picture fallback. The pace trend zooms in on where most of your runs are (never slower than 15:30 per mile, with no limit on the fast side, so it stretches up as you get quicker); slow runs far outside your usual pace are left off and listed under the chart with an **Outliers** button, and the goal pace is drawn only when it falls inside the zoomed range |
| Race Day | Race-morning timeline with clock times and a checklist |
| Backup | Backup now, download, CSV export, restore, health check |

## How it works, briefly

* Fitness comes from your race results (and tempo runs): a VDOT score drives
  every pace and the finish-time prediction.
* The plan is built in phases with cutback weeks. Past, edited and completed
  days are frozen and never changed automatically.
* Temperature: enter a run's or race's temperature (degrees F) and a
  day outside the ideal range (`IDEAL_LOW_F` to `IDEAL_HIGH_F` in `weather_adjust.py`; the pages
  quote whatever it is set to) is counted at the pace you could have run in ideal weather. Nothing is changed in what you logged; only the
  fitness score, tempo-run evidence and easy-pace check use the adjusted
  pace. Leave it blank for a treadmill or a comfortable day.
* Faster paces week by week: the plan nudges each week's target paces a
  little faster than the last, sized by the gap between your predicted race
  time and your goal, and capped for safety (at most 1% faster per week,
  10% in total; easy and long runs get half the speed-up; cutback, taper,
  race and time-off weeks hold steady). The Plan tab says how much faster the
  current week is. Real results always reset it (`pace_progress.py`).
* Strava: after a one-time setup on the Strava page the app checks Strava
  about every 15 minutes and adds **every** activity to the Training Log: runs
  as runs, weights, CrossFit, HIIT and Pilates as Strength, and rides, swims,
  walks, yoga, Strava's generic "Workout" and the rest as Cross-training (no
  running miles). Only the workout closest to
  what the plan scheduled counts for it and shows on the home page; a planned
  cross-training or strength day is done when you have any workout recorded
  that day. Run temperatures are looked up from weather data. Nothing is added
  twice, and a workout you delete does not come back.
* The plan changes itself: when your fitness changes, you miss several runs,
  or your easy-run heart rate climbs, the app makes the change (new paces, an
  easier week) and records it on the Plan Changes page with what and why. The
  Dashboard tells you when it has changed; **Revert** on that page puts the
  plan back exactly as it was (and the change is not made again). Only the
  latest 20 changes can be reverted. Temperature: runs from 50 F to 75 F are
  never adjusted.

* **Scores.** Every run that counted for a planned run gets a score (100 =
  exactly what the plan asked for) on the Training Log, Plan, Weekly Review
  and Dashboard. A run's score is the average of a *distance score* (miles
  run / miles planned x 100: 2.75 of 2.5 miles is 110) and a *pace score*
  (100 plus the percent faster than planned: 9:00 against 10:00 is 110).
  Hot and cold days use the weather-adjusted pace, and tempo and interval
  days are compared with the planned pace of the whole session (warm-up and
  cool-down included). A **week's score** is your total running miles over the
  planned miles, averaged with your average pace over the average planned
  pace, so an extra run makes up for a missed one. A good week is 75 to 150.
  If the average of the last two finished weeks is **above 130** and you
  really were faster than planned, the plan is rebuilt with paces about 3%
  faster; if it is **below 75** mostly because you ran slower, about 3%
  slower; if it is below 75 mostly because of missed or short runs, the next
  7 days are eased (as for missed workouts). High scores from extra miles
  alone change nothing. It can repeat the next week until the score settles
  near 100. A new race or tempo result takes over again from your real
  fitness. Each change is on the Plan Changes page and can be reverted.

## Public demo (sample data only)

`app.py` is a separate entry point for putting a demo on the web. It never
reads your real database. Each time it starts it builds a brand-new database of
made-up data (`demo_data.py`: a runner training for the "Sample City Half
Marathon", with two big weeks that have already triggered a weekly-score plan
change) in a temporary folder. In demo mode the Backup, Strava and file-import
pages are switched off, a banner says the data is made up, and a "Reset sample
data" button rebuilds it. Your normal app (`main.py`) is not affected.

* Try it on this computer: `python3 -m flask --app app run --port 8766`, then
  open http://127.0.0.1:8766
* Host it: Vercel looks for `app.py`, installs `requirements.txt` and serves the
  CSS and JavaScript from `public/static/`. That folder is a copy of
  `webapp/static/`: after changing a style or script, run `python3 build_public.py`
  and commit the result (a test fails if it is out of date).

## Backups

A backup is made automatically about once a week while the app is running, in
`~/HalfMarathonBackupsWeb` (the newest 10 are kept). The Backup page also lets
you download your data or restore an older copy; restoring makes a safety copy
first. To move to a new computer, copy `half_marathon.db` (or a backup file)
into the project folder.

## Phone access (optional, private)

1. Install Tailscale on the Mac and the phone and sign both in to the same account.
2. Run `./autostart.sh phone-on`. It prints an `https://<your-mac>.ts.net/`
   address to open on the phone.
3. Turn it off with `./autostart.sh phone-off`.

Only your own Tailscale devices can reach it; the app itself still listens
only on this Mac. The Mac has to be awake.

## Code map

* Logic, no web code, all tested: `fitness.py` `run_estimate.py` `results.py`
  `goals.py` `plan_generator.py` `pace_progress.py` `plan_store.py` `planedit.py` `timeoff.py`
  `runlog.py` `fuellog.py` `fueling.py` `scoring.py` `score_data.py` `proposals.py` `plan_changes.py` `dashboard.py`
  `charts.py` `chart_spec.py` `weekly_review.py` `vdot_explainer.py` `raceday.py` `reminders.py` `ics.py` `weather_adjust.py`
  `activity_import.py` `strava_sync.py` `backup.py` `config.py` `db.py`
* Drawing: `chart_draw.py` (matplotlib pictures), `webapp/static/charts.js`
  (the interactive charts); `webapp/static/runform.js` (the Strength switch on
  the workout forms)
* Pages: `webapp/` (routes in `*_views.py`, HTML in `webapp/templates/`,
  styles in `webapp/static/style.css`)
* Start-up and service helpers: `main.py` `service_setup.py` `start.command`
  `autostart.sh`
* Public demo: `app.py` `demo_data.py` `build_public.py` `public/` `webapp/demo_views.py`
* Tests: `tests/`

For a guided tour of every file, see the Run Planner Code Guide PDF; for the
programming ideas behind it, the Programming Concepts Guide PDF; for a line-by-line
read of the run and weekly score feature, the Score Feature Code Walkthrough PDF.

## Note

Training and fueling advice is general guidance, not medical advice.
