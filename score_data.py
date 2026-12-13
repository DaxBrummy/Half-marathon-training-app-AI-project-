"""
score_data.py - Gets the scores from scoring.py ready for the pages.

scoring.py is pure maths. This file reads the database once, asks scoring.py
for every run's and every week's score, and answers the small questions the
pages ask ("what is the score of run 7?", "how did week 3 go?"). It only
reads; it never changes anything.

Every answer is either None (nothing to show) or a small dict of text that
templates can print as it is.
"""

from datetime import date, timedelta

import db
import fitness
import scoring


def off_days(db_path):
    """Every date you marked as sick, traveling or on a break (ISO text)."""
    days = set()
    for period in db.get_time_off(db_path):
        day = date.fromisoformat(period["start_date"])
        end = date.fromisoformat(period["end_date"])
        while day <= end:
            days.add(day.isoformat())
            day += timedelta(days=1)
    return days


def _band_text(score):
    """(band, long wording, short wording) for a week's score."""
    band = scoring.band(score)
    span = f"{scoring.RANGE_LOW}-{scoring.RANGE_HIGH}"
    if band == "low":
        return band, f"Below your {span} range", "below your range"
    if band == "high":
        return band, f"Above your {span} range", "above your range"
    if score > scoring.TRIGGER_HIGH:
        return band, (f"In your {span} range (two weeks averaging above "
                      f"{scoring.TRIGGER_HIGH} can change your paces)"), \
            "in your range"
    return band, f"In your {span} range", "in your range"


class Scores:
    """All the scores for the plan, as of `today`."""

    def __init__(self, db_path, today):
        self.today = today
        profile = db.get_profile(db_path) or {}
        vdot = profile.get("plan_vdot") or profile.get("vdot")
        fallback = fitness.training_paces(vdot)["easy"] if vdot else None
        self.workouts = db.get_workouts(db_path=db_path)
        self.logs = db.get_run_logs(db_path=db_path)
        self.excused = off_days(db_path)
        self.easy = scoring.EasyPaces(self.workouts, fallback)
        self.runs = scoring.scores_for_logs(self.workouts, self.logs, fallback)
        self.weeks = scoring.week_scores(self.workouts, self.logs, fallback,
                                         self.excused)

    # --- one run -------------------------------------------------------------
    def run(self, log_id):
        """{"score": "110", "detail": "Distance 110 · Pace 95"} for a run
        that counted for a planned run, else None."""
        result = self.runs.get(log_id)
        if result is None:
            return None
        parts = [f"Distance {scoring.show(result['distance'])}"]
        if result["pace"] is not None:
            parts.append(f"Pace {scoring.show(result['pace'])}")
        return {"score": scoring.show(result["score"]),
                "detail": " · ".join(parts)}

    # --- one week ------------------------------------------------------------
    def _so_far(self, monday):
        """The current week's score using only the days that are over (plus
        today, if today's run is already logged)."""
        today = self.today.isoformat()
        logged = {l["workout_id"] for l in self.logs if l["workout_id"]}
        items = [w for w in self.workouts
                 if scoring.monday(w["date"]) == monday
                 and (w["date"] < today
                      or (w["date"] == today and w["id"] in logged))]
        logs = [l for l in self.logs
                if scoring.monday(l["date"]) == monday and l["date"] <= today]
        return scoring.week_score(items, logs, self.easy, self.excused)

    def week(self, monday):
        """How a week went, as text for the page, or None when there is
        nothing to compare (no running planned, or the week hasn't begun).
        The current week is scored on its finished days only ("so far")."""
        if monday > self.today.isoformat():
            return None
        so_far = monday == scoring.monday(self.today.isoformat())
        result = self._so_far(monday) if so_far else self.weeks.get(monday)
        if result is None:
            return None
        band, band_text, band_short = _band_text(result["score"])
        parts = [f"Miles {scoring.show(result['distance'])}"]
        if result["pace"] is not None:
            parts.append(f"Pace {scoring.show(result['pace'])}")
        return {
            "score": scoring.show(result["score"]), "band": band,
            "band_text": band_text, "band_short": band_short,
            "so_far": so_far,
            "detail": " · ".join(parts),
            "miles": (f"{result['actual_miles']:.1f} of "
                      f"{result['planned_miles']:.1f} planned miles"),
        }

    def last_finished(self):
        """(Monday, score text dict) for the most recent week that is over
        and had running planned, or None."""
        this = scoring.monday(self.today.isoformat())
        done = sorted(m for m in self.weeks if m < this)
        if not done:
            return None
        return done[-1], self.week(done[-1])

    def streak_note(self):
        """A sentence about the last two finished weeks when they were out of
        line only because of extra miles (so paces were left alone), else ''."""
        this = scoring.monday(self.today.isoformat())
        done = sorted(m for m in self.weeks if m < this)
        if len(done) < 2:
            return ""
        earlier, latest = done[-2], done[-1]
        if (date.fromisoformat(latest) - date.fromisoformat(earlier)).days != 7:
            return ""
        found = scoring.streak(self.weeks[earlier], self.weeks[latest])
        if found is None or found["action"] != "miles_only":
            return ""
        return (f"Your last two weeks averaged {scoring.show(found['average'])}"
                f", mostly from running more miles than planned, so your "
                "paces were left alone. Paces only change when you were "
                "also running faster than planned.")
