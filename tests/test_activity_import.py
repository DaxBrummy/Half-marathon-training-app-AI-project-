"""Reading Strava, Garmin and Apple Health exports, and the review pages."""

import io
import unittest
import zipfile
from datetime import date

import activity_import as ai
import db
from tests.test_web_log import WebCase, TODAY, TOKEN

STRAVA = (
    "Activity ID,Activity Date,Activity Name,Activity Type,Activity Description,"
    "Elapsed Time,Distance,Max Heart Rate,Relative Effort,Commute,"
    "Activity Private Note,Activity Gear,Filename,Athlete Weight,Bike Weight,"
    "Elapsed Time,Moving Time,Distance,Max Speed,Average Speed,Elevation Gain,"
    "Average Heart Rate\n"
    # evening run in Utah: 6:30 PM MST = 01:30 UTC the NEXT day
    '1,"Nov 15, 2026, 1:30:00 AM",Evening Run,Run,,3000,8.05,170,,false,,,,,,'
    "3000,2910,8046.72,4.5,2.76,40,152\n"
    '2,"Nov 10, 2026, 3:00:00 PM",Bike ride,Ride,,3600,20,,,false,,,,,,'
    "3600,3500,20000,9,5.7,100,120\n"
    '3,"Nov 8, 2026, 4:00:00 PM",Spring 10K Race,Run,,3100,10,185,,false,,,,,,'
    "3100,3070,10000,5,3.2,10,178\n"
    '4,"Nov 1, 2026, 4:00:00 PM",Broken,Run,,0,0,,,false,,,,,,0,0,0,0,0,0,\n')

GARMIN = (
    "Activity Type,Date,Favorite,Title,Distance,Calories,Time,Avg HR,Max HR\n"
    "Running,2026-11-12 07:15:00,false,Morning Run,6.21,600,00:55:30,150,170\n"
    "Walking,2026-11-11 12:00:00,false,Lunch walk,2.0,100,00:40:00,100,110\n"
    "Trail Running,2026-11-05 08:00:00,false,Long trail run,\"10.5\","
    "1200,01:58:10,148,165\n")

APPLE = """<?xml version="1.0" encoding="UTF-8"?>
<HealthData locale="en_US">
 <Record type="HKQuantityTypeIdentifierStepCount" value="10"/>
 <Workout workoutActivityType="HKWorkoutActivityTypeRunning" duration="48.5"
   durationUnit="min" totalDistance="5.2" totalDistanceUnit="mi"
   startDate="2026-11-03 07:30:12 -0700">
   <WorkoutStatistics type="HKQuantityTypeIdentifierHeartRate" average="155"/>
 </Workout>
 <Workout workoutActivityType="HKWorkoutActivityTypeRunning" duration="30"
   durationUnit="min" startDate="2026-11-04 18:00:00 -0700">
   <WorkoutStatistics type="HKQuantityTypeIdentifierDistanceWalkingRunning"
     sum="3.1" unit="mi"/>
 </Workout>
 <Workout workoutActivityType="HKWorkoutActivityTypeCycling" duration="60"
   durationUnit="min" totalDistance="15" totalDistanceUnit="mi"
   startDate="2026-11-05 07:00:00 -0700"/>
</HealthData>
"""


def read(name, text, **kw):
    kw.setdefault("today", TODAY)
    return ai.parse_upload(name, text.encode(), **kw)


class StravaTests(unittest.TestCase):
    def test_runs_only_with_local_dates_and_exact_distance(self):
        result = read("activities.csv", STRAVA)
        self.assertEqual(result["source"], "Strava")
        dates = [r["date"] for r in result["runs"]]
        # newest first; the 01:30 UTC run belongs to Nov 14 in Utah
        self.assertEqual(dates, ["2026-11-14", "2026-11-08"])
        first = result["runs"][0]
        self.assertAlmostEqual(first["miles"], 5.0, places=2)
        self.assertEqual(first["seconds"], 2910)           # moving time
        self.assertEqual(first["hr"], 152)
        self.assertEqual(result["ignored"], 1)             # the bike ride
        self.assertEqual(result["unusable"], 1)            # the empty run

    def test_titles_guess_the_type(self):
        runs = {r["title"]: r["type"] for r in read("a.csv", STRAVA)["runs"]}
        self.assertEqual(runs["Spring 10K Race"], "race")
        self.assertEqual(runs["Evening Run"], "easy")

    def test_other_time_zone(self):
        result = read("a.csv", STRAVA, zone="UTC")
        self.assertEqual(result["runs"][0]["date"], "2026-11-15")

    def test_bad_time_zone(self):
        with self.assertRaises(ai.ImportProblem):
            read("a.csv", STRAVA, zone="Mars/Olympus")

    def test_zip_of_the_export(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("export_123/activities.csv", STRAVA)
            z.writestr("export_123/media/pic.jpg", "x")
        result = ai.parse_upload("export.zip", buf.getvalue(), today=TODAY)
        self.assertEqual(len(result["runs"]), 2)


class GarminTests(unittest.TestCase):
    def test_garmin_miles(self):
        result = read("Activities.csv", GARMIN)
        self.assertEqual(result["source"], "Garmin")
        self.assertEqual(len(result["runs"]), 2)
        self.assertEqual(result["ignored"], 1)
        long_run = result["runs"][1]
        self.assertEqual(long_run["seconds"], 1 * 3600 + 58 * 60 + 10)
        self.assertEqual(long_run["type"], "long")

    def test_garmin_kilometers(self):
        result = read("Activities.csv", GARMIN, unit="kilometers")
        self.assertAlmostEqual(result["runs"][0]["miles"], 3.86, places=2)

    def test_unit_in_the_header_wins(self):
        text = GARMIN.replace("Distance,", "Distance (km),")
        self.assertAlmostEqual(read("a.csv", text)["runs"][0]["miles"], 3.86,
                               places=2)


class AppleTests(unittest.TestCase):
    def test_workouts_old_and_new_style(self):
        result = read("export.xml", APPLE)
        self.assertEqual(result["source"], "Apple Health")
        self.assertEqual([r["date"] for r in result["runs"]],
                         ["2026-11-04", "2026-11-03"])
        self.assertEqual(result["runs"][1]["seconds"], 2910)
        self.assertEqual(result["runs"][1]["hr"], 155)
        self.assertEqual(result["runs"][0]["miles"], 3.1)
        self.assertEqual(result["ignored"], 1)

    def test_entities_refused_and_garbage_reported(self):
        evil = '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><HealthData/>'
        with self.assertRaises(ai.ImportProblem):
            read("export.xml", evil)
        with self.assertRaises(ai.ImportProblem):
            read("export.xml", "<HealthData><Workout")


class GenericTests(unittest.TestCase):
    def test_plain_csv_and_limits(self):
        text = ("Date,Distance,Time\n2026-11-01,5,45:00\n"
                "2026-11-02,500,45:00\n2026-11-03,5,0:30\n2025-01-01,5,45:00\n")
        result = read("mine.csv", text)
        self.assertEqual(result["source"], "CSV file")
        self.assertEqual(len(result["runs"]), 1)    # others odd or too old
        self.assertEqual(result["unusable"], 2)

    def test_date_range_everything(self):
        text = "Date,Distance,Time\n2020-01-01,5,45:00\n"
        self.assertEqual(len(read("m.csv", text, days_back=None)["runs"]), 1)

    def test_unknown_columns_and_empty(self):
        with self.assertRaises(ai.ImportProblem):
            read("x.csv", "a,b\n1,2\n")
        with self.assertRaises(ai.ImportProblem):
            ai.parse_upload("x.csv", b"", today=TODAY)

    def test_duration_parsing(self):
        self.assertEqual(ai.parse_duration("1:02:03"), 3723)
        self.assertEqual(ai.parse_duration("48:30"), 2910)
        self.assertEqual(ai.parse_duration("00:48:31.4"), 2911)
        self.assertEqual(ai.parse_duration("2910"), 2910)
        self.assertIsNone(ai.parse_duration("--"))


class ImportPagesTests(WebCase):
    def upload(self, name, text, **extra):
        data = {"csrf_token": TOKEN, "file": (io.BytesIO(text.encode()), name),
                "days": "365", "unit": "miles", "zone": "America/Denver"}
        data.update(extra)
        return self.client.post("/log/import-file", data=data,
                                content_type="multipart/form-data",
                                follow_redirects=True)

    def start(self, text=STRAVA, name="activities.csv"):
        response = self.client.post(
            "/log/import-file", data={
                "csrf_token": TOKEN, "days": "365", "unit": "miles",
                "zone": "America/Denver",
                "file": (io.BytesIO(text.encode()), name)},
            content_type="multipart/form-data")
        return response.headers["Location"]

    def test_upload_review_and_save(self):
        url = self.start()
        page = self.text(self.client.get(url))
        self.assertIn("Review your Strava runs", page)
        self.assertIn("Evening Run", page)
        self.assertEqual(db.get_run_logs(db_path=self.path), [])    # not yet
        self.client.post(url, data={"csrf_token": TOKEN, "type_1": "race"})
        logs = db.get_run_logs(db_path=self.path)
        self.assertEqual(len(logs), 2)
        by_date = {l["date"]: l for l in logs}
        self.assertEqual(by_date["2026-11-08"]["workout_type"], "race")
        self.assertEqual(by_date["2026-11-14"]["workout_type"], "easy")
        self.assertEqual(by_date["2026-11-14"]["notes"], "Evening Run")

    def test_skip_and_duplicates(self):
        db.add_run_log("2026-11-14", "easy", 5.0, 2910, db_path=self.path)
        url = self.start()
        review = self.text(self.client.get(url))
        self.assertIn("Already logged", review)
        self.assertIn("1 new run", review)
        self.client.post(url, data={"csrf_token": TOKEN, "skip_1": "1"})
        self.assertEqual(len(db.get_run_logs(db_path=self.path)), 1)
        # saved once: the staged copy is gone, so a replay does nothing
        replay = self.client.post(url, data={"csrf_token": TOKEN},
                                  follow_redirects=True)
        self.assertIn("expired", self.text(replay))
        self.assertEqual(len(db.get_run_logs(db_path=self.path)), 1)

    def test_imported_race_counts_for_fitness(self):
        import results
        self.client.post(self.start(),
                         data={"csrf_token": TOKEN, "type_1": "race"})
        self.assertTrue(results.fitness_results(self.path))

    def test_problems_are_shown_on_the_form(self):
        page = self.text(self.upload("x.csv", "a,b\n1,2\n"))
        self.assertIn("find date, distance and time columns", page)
        page = self.text(self.client.post(
            "/log/import-file", data={"csrf_token": TOKEN},
            content_type="multipart/form-data"))
        self.assertIn("Choose a file first", page)

    def test_pages_and_links(self):
        self.assertIn("Import from Strava", self.text(self.client.get("/log")))
        self.assertIn("How to get your file",
                      self.text(self.client.get("/log/import-file")))
        self.assertEqual(self.client.get("/log/import-file/nope").status_code,
                         302)

    def test_upload_needs_csrf(self):
        response = self.client.post(
            "/log/import-file", data={
                "file": (io.BytesIO(b"x"), "a.csv")},
            content_type="multipart/form-data")
        self.assertEqual(response.status_code, 400)


if __name__ == "__main__":
    unittest.main()
