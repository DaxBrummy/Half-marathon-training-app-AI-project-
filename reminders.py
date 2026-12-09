"""
reminders.py - Taper and race-week reminders that change as the race nears.

`headline(today, race_date)` returns the one reminder that fits today (shown
on the Dashboard), and `checklist` is the race-week to-do list (shown on the
Race Day tab). No screen code here, so it can be tested on its own.
"""

from datetime import date

# (first day, last day) counted as days BEFORE the race, then the message.
# Checked from the top; the first range that contains today's count wins.
STAGES = [
    (22, 28, "About a month to go. Build steadily, and keep logging your long "
             "runs and fueling so race day has no surprises."),
    (15, 21, "Peak training. Use your final long runs to rehearse race "
             "morning: the same breakfast, gels and clothes."),
    (8, 14, "Taper has started: fewer miles, same sharpness. Don't add runs "
            "to make up for missed ones. Sleep is training now."),
    (4, 7, "Race week. Finalize your plan on the Race Day tab, check the "
           "forecast, and avoid anything new."),
    (2, 3, "Keep runs short and easy. Eat familiar carb-rich food, drink "
           "regularly, and get to bed early."),
    (1, 1, "Race is tomorrow! Lay out clothes, bib, gels and breakfast, set "
           "two alarms, and go to bed early."),
    (0, 0, "Race day! Follow your plan, start easy, and enjoy it."),
]
RECOVERY_DAYS = 7
RECOVERY_TEXT = ("Recovery week. Walk or jog easily, eat well, and skip hard "
                 "workouts. You earned it.")

CHECKLIST = [
    "Shoes and socks you've run long in",
    "Race outfit plus a throwaway layer, gloves and a hat",
    "Bib and safety pins (or a race belt)",
    "Gels (a spare or two) and your pre-race breakfast",
    "Watch charged, plus any earbuds or phone",
    "Anti-chafe balm, sunscreen and sunglasses",
    "Post-race clothes and a snack in your bag",
    "Directions, parking or transit plan, and your start time",
]


def days_to_race(today, race_date):
    return (race_date - today).days


def headline(today, race_date):
    """The reminder for today, or '' when there isn't one."""
    days = days_to_race(today, race_date)
    for first, last, text in STAGES:
        if first <= days <= last:
            return text
    if -RECOVERY_DAYS <= days < 0:
        return RECOVERY_TEXT
    return ""


def checklist():
    return list(CHECKLIST)
