"""
weather_lookup.py - Find the air temperature where and when a run happened.

Strava tells us where a run started (a latitude/longitude) and the local clock
time it started. This file asks Open-Meteo (a free weather-history service that
needs no account or key) what the air temperature was at that place and hour,
so a Strava run can get its temperature automatically.

What leaves your computer: only a latitude/longitude ROUNDED TO ABOUT 1 KM (two
decimals) and the date. No name, no Strava data, no keys. Open-Meteo is free for
personal, non-commercial use, which this is.

Two Open-Meteo services are used:
  * the "forecast" service with its past-days option, for runs in the last 7
    days (the history service is about 5 days behind, so it can't see them yet);
  * the "archive" service (reanalysis history), for anything older.

The hourly answers are blended to the exact minute: a 7:15 start is a quarter
of the way from the 7:00 reading to the 8:00 reading. The run's midpoint (start
plus half the moving time) is used, because a long run gets warmer or cooler
while you are out.

Like strava_sync.py, every call to the internet goes through one small function
(`fetch`) so the tests can swap in a pretend weather service.
"""

import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"

RECENT_DAYS = 7           # runs this recent use the forecast service
MAX_PAST_DAYS = 90        # how far back the forecast service can look
COORD_DECIMALS = 2        # about 1 km: plenty for air temperature, kinder to privacy


class WeatherProblem(Exception):
    """The temperature could not be found; the message says why, in plain
    words. `quiet` is True when retrying later is pointless (for example a run
    too old for the service)."""

    def __init__(self, message, quiet=False):
        super().__init__(message)
        self.quiet = quiet


def fetch(url):
    """Ask Open-Meteo something and return its answer as a dict. The only
    function in this file that touches the internet, so tests replace it."""
    request = urllib.request.Request(url)
    request.add_header("Accept", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=20) as reply:
            return json.loads(reply.read().decode("utf-8") or "null")
    except urllib.error.HTTPError as error:
        raise WeatherProblem(
            f"The weather service had a problem (error {error.code}).") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise WeatherProblem("Couldn't reach the weather service (is the "
                             "internet connected?).") from None
    except ValueError:
        raise WeatherProblem("The weather service sent an answer I couldn't "
                             "read.") from None


def parse_local_time(text):
    """'2026-11-17T07:15:00Z' (Strava's local start time; the Z is a lie, it is
    your wall-clock time) -> a plain datetime, or None if unreadable."""
    try:
        return datetime.fromisoformat(str(text)[:19])
    except ValueError:
        return None


def _url(lat, lng, when, today):
    """The web address to ask, plus which kind of service it is."""
    base = {"latitude": f"{lat:.{COORD_DECIMALS}f}",
            "longitude": f"{lng:.{COORD_DECIMALS}f}",
            "hourly": "temperature_2m", "temperature_unit": "fahrenheit",
            "timezone": "auto"}
    age = (today - when.date()).days
    if age < 0:
        raise WeatherProblem("That run is in the future.", quiet=True)
    if age <= RECENT_DAYS:
        base.update(past_days=age + 1, forecast_days=1)
        return f"{FORECAST_URL}?{urllib.parse.urlencode(base)}"
    base.update(start_date=when.date().isoformat(),
                end_date=when.date().isoformat())
    return f"{ARCHIVE_URL}?{urllib.parse.urlencode(base)}"


def _hour_table(reply):
    """{datetime at the top of an hour: degrees F} from an Open-Meteo answer."""
    try:
        times = reply["hourly"]["time"]
        temps = reply["hourly"]["temperature_2m"]
    except (KeyError, TypeError):
        raise WeatherProblem("The weather service's answer had no "
                             "temperatures.") from None
    table = {}
    for stamp, temp in zip(times, temps):
        moment = parse_local_time(stamp)
        if moment is not None and isinstance(temp, (int, float)):
            table[moment] = float(temp)
    return table


def temperature_at(lat, lng, when, today=None, fetch=fetch):
    """
    The air temperature (degrees F, one decimal) at `lat`/`lng` at the local
    time `when` (a datetime). Raises WeatherProblem when it can't be found.
    """
    today = today or date.today()
    table = _hour_table(fetch(_url(lat, lng, when, today)))
    top = when.replace(minute=0, second=0, microsecond=0)
    before = table.get(top)
    after = table.get(top + timedelta(hours=1))
    if before is None and after is None:
        raise WeatherProblem("The weather service had no reading for that "
                             "hour.")
    if before is None or after is None:
        return round(before if before is not None else after, 1)
    share = (when - top).total_seconds() / 3600
    return round(before + (after - before) * share, 1)


def run_temperature(lat, lng, start_local, seconds, today=None, fetch=fetch):
    """The temperature for a run: at its midpoint (start + half its moving
    time). `start_local` is a datetime (or Strava's text for one)."""
    if not isinstance(start_local, datetime):
        start_local = parse_local_time(start_local)
    if start_local is None:
        raise WeatherProblem("The run has no start time.", quiet=True)
    middle = start_local + timedelta(seconds=(seconds or 0) / 2)
    return temperature_at(lat, lng, middle, today=today, fetch=fetch)
