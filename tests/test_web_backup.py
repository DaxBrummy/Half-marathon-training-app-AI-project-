"""Tests for the Backup web page."""

import io
import os
import shutil
import sqlite3
import tempfile
import unittest
import zipfile

import backup
import db
from tests.test_web_log import TOKEN, WebCase


class BackupCase(WebCase):
    def setUp(self):
        super().setUp()
        self.folder = tempfile.mkdtemp()
        self.app.config["BACKUP_FOLDER"] = self.folder

    def tearDown(self):
        shutil.rmtree(self.folder, ignore_errors=True)
        super().tearDown()

    def files(self):
        return [p.name for p in backup.list_backups(self.folder)]

    def make_backup(self):
        return backup.backup_database(self.path, self.folder)


class PageTests(BackupCase):
    def test_empty_page(self):
        page = self.text(self.client.get("/backup"))
        self.assertNotIn("will be built", page)
        self.assertIn("Healthy", page)
        self.assertIn("No backups yet", page)
        self.assertIn(self.folder, page)

    def test_backup_now_creates_a_file_and_lists_it(self):
        page = self.text(self.post("/backup/now"))
        self.assertIn("Backup saved: half_marathon_backup_", page)
        self.assertEqual(len(self.files()), 1)
        self.assertIn(self.files()[0], page)
        self.assertNotIn("No backups yet", page)

    def test_old_backups_are_pruned(self):
        for day in range(1, 10):
            backup.backup_database(
                self.path, self.folder,
                now=__import__("datetime").datetime(2026, 11, day, 8, 0, 0))
        self.post("/backup/now")
        self.assertEqual(len(self.files()), backup.DEFAULT_KEEP)

    def test_check_reports_healthy(self):
        self.assertIn("looks healthy", self.text(self.post("/backup/check")))

    def test_check_reports_a_damaged_file(self):
        with open(self.path, "wb") as handle:
            handle.write(b"this is not a database" * 50)
        page = self.text(self.post("/backup/check"))
        self.assertIn("Problem found", page)


class DownloadTests(BackupCase):
    def test_download_a_listed_backup(self):
        name = self.make_backup().name
        response = self.client.get(f"/backup/download/{name}")
        self.assertEqual(response.status_code, 200)
        self.assertIn("attachment", response.headers["Content-Disposition"])
        self.assertTrue(response.data.startswith(b"SQLite format 3"))

    def test_download_rejects_names_that_are_not_listed(self):
        for bad in ("secret.db", "half_marathon_backup_nope.db"):
            response = self.client.get(f"/backup/download/{bad}",
                                       follow_redirects=True)
            self.assertIn("no longer exists", self.text(response))

    def test_two_backups_in_one_second_do_not_overwrite_each_other(self):
        import datetime
        moment = datetime.datetime(2026, 11, 14, 8, 0, 0)
        first = backup.backup_database(self.path, self.folder, now=moment)
        second = backup.backup_database(self.path, self.folder, now=moment)
        self.assertNotEqual(first, second)
        self.assertEqual(len(self.files()), 2)
        # Newest-first order still puts the later one on top.
        self.assertEqual(backup.list_backups(self.folder)[0], second)

    def test_page_still_opens_when_the_data_file_is_damaged(self):
        with open(self.path, "wb") as handle:
            handle.write(b"this is not a database" * 50)
        page = self.text(self.client.get("/backup"))
        self.assertIn("Problem", page)
        self.assertIn("Restore from a file", page)

    def test_path_traversal_never_serves_other_files(self):
        response = self.client.get("/backup/download/..%2F..%2Fetc%2Fpasswd")
        self.assertIn(response.status_code, (302, 404))
        self.assertNotIn(b"root:", response.data)

    def test_download_current_copy_is_a_real_database(self):
        response = self.client.get("/backup/download-current")
        self.assertEqual(response.status_code, 200)
        copy = os.path.join(self.folder, "copy.db")
        with open(copy, "wb") as handle:
            handle.write(response.data)
        self.assertEqual(backup.check_database(copy), (True, "ok"))

    def test_csv_export_zip(self):
        db.add_run_log("2026-11-17", "easy", 3.1, 2100, None, None,
                       db_path=self.path)
        response = self.client.get("/backup/export.zip")
        self.assertEqual(response.mimetype, "application/zip")
        archive = zipfile.ZipFile(io.BytesIO(response.data))
        self.assertIn("run_logs.csv", archive.namelist())
        text = archive.read("run_logs.csv").decode()
        self.assertIn("2026-11-17", text)
        self.assertIn("date", text.splitlines()[0])


class RestoreTests(BackupCase):
    def setUp(self):
        super().setUp()
        db.add_run_log("2026-11-17", "easy", 3.1, 2100, None, None,
                       db_path=self.path)
        self.name = self.make_backup().name           # backup has 1 run
        db.add_run_log("2026-11-18", "easy", 4.0, 2800, None, None,
                       db_path=self.path)             # live data has 2

    def test_confirm_page_does_not_change_anything(self):
        page = self.text(self.client.get(f"/backup/restore/{self.name}"))
        self.assertIn("Restore this backup?", page)
        self.assertEqual(len(self.logs()), 2)

    def test_restore_from_list_rolls_back_and_keeps_a_safety_copy(self):
        page = self.text(self.post(f"/backup/restore/{self.name}"))
        self.assertIn("Restored.", page)
        self.assertEqual(len(self.logs()), 1)
        # The safety copy holds the data from just before the restore.
        newest = backup.list_backups(self.folder)[0]
        conn = sqlite3.connect(newest)
        count = conn.execute("SELECT COUNT(*) FROM run_logs").fetchone()[0]
        conn.close()
        self.assertEqual(count, 2)

    def test_app_keeps_working_after_a_restore(self):
        self.post(f"/backup/restore/{self.name}")
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/log").status_code, 200)

    def test_restoring_repairs_a_damaged_data_file(self):
        with open(self.path, "wb") as handle:
            handle.write(b"this is not a database" * 50)
        page = self.text(self.post(f"/backup/restore/{self.name}"))
        self.assertIn("Restored.", page)
        self.assertEqual(backup.check_database(self.path), (True, "ok"))
        self.assertEqual(len(self.logs()), 1)

    def test_restore_unknown_backup(self):
        page = self.text(self.post("/backup/restore/half_marathon_backup_x.db"))
        self.assertIn("no longer exists", page)

    def upload(self, data, name="mine.db", confirm=True):
        form = {"csrf_token": TOKEN,
                "file": (io.BytesIO(data), name)}
        if confirm:
            form["confirm"] = "1"
        return self.client.post("/backup/restore-upload", data=form,
                                content_type="multipart/form-data",
                                follow_redirects=True)

    def test_restore_from_uploaded_file(self):
        with open(os.path.join(self.folder, self.name), "rb") as handle:
            data = handle.read()
        page = self.text(self.upload(data))
        self.assertIn("Restored from mine.db", page)
        self.assertEqual(len(self.logs()), 1)

    def test_upload_of_a_non_database_is_refused(self):
        page = self.text(self.upload(b"hello, I am not a database" * 20))
        self.assertIn("Couldn&#39;t restore", page)
        self.assertEqual(len(self.logs()), 2)         # untouched

    def test_upload_of_some_other_sqlite_file_is_refused(self):
        other = os.path.join(self.folder, "other.sqlite")
        conn = sqlite3.connect(other)
        conn.execute("CREATE TABLE stuff (a)")
        conn.commit()
        conn.close()
        with open(other, "rb") as handle:
            page = self.text(self.upload(handle.read()))
        self.assertIn("isn&#39;t a Run Planner database", page)
        self.assertEqual(len(self.logs()), 2)

    def test_upload_needs_a_file_and_the_confirm_box(self):
        page = self.text(self.client.post(
            "/backup/restore-upload", data={"csrf_token": TOKEN},
            follow_redirects=True))
        self.assertIn("Choose a backup file", page)
        page = self.text(self.upload(b"x", confirm=False))
        self.assertIn("Tick the box", page)
        self.assertEqual(len(self.logs()), 2)

    def test_posts_need_the_csrf_token(self):
        for url in ("/backup/now", "/backup/check",
                    f"/backup/restore/{self.name}", "/backup/restore-upload"):
            self.assertEqual(self.client.post(url).status_code, 400, url)
        self.assertEqual(len(self.logs()), 2)


if __name__ == "__main__":
    unittest.main()


class WeeklyBackupTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        import db
        self.root = Path(tempfile.mkdtemp())
        self.db = str(self.root / "t.db")
        db.init_db(self.db)
        self.folder = self.root / "b"

    def test_first_backup_then_waits_a_week(self):
        from datetime import date
        import backup
        self.assertIsNotNone(backup.weekly_backup(self.db, self.folder, date(2026, 11, 1)))
        self.assertIsNone(backup.weekly_backup(self.db, self.folder, date(2026, 11, 7)))
        self.assertEqual(backup.next_backup_due(self.folder), date(2026, 11, 8))
        self.assertIsNotNone(backup.weekly_backup(self.db, self.folder, date(2026, 11, 8)))

    def test_manual_backup_counts_and_prunes(self):
        from datetime import date
        import backup
        for d in range(10):
            backup.weekly_backup(self.db, self.folder, date(2026, 1, 1) + __import__("datetime").timedelta(days=7 * d), keep=3)
        self.assertEqual(len(backup.list_backups(self.folder)), 3)
        self.assertIsNone(backup.weekly_backup(str(self.root / "none.db"), self.folder))

    def test_running_app_backs_up_when_enabled(self):
        import time
        from datetime import date
        import backup
        from webapp import create_app
        app = create_app(self.db)
        app.config.update(TESTING=True, TODAY=date(2026, 11, 18),
                          BACKUP_FOLDER=str(self.folder), AUTO_BACKUP=True)
        client = app.test_client()
        client.get("/backup")
        self.assertEqual(len(backup.list_backups(self.folder)), 1)
        app.config["_backup_checked"] = 0
        client.get("/backup")                    # newest is today: nothing new
        self.assertEqual(len(backup.list_backups(self.folder)), 1)
        app.config["TODAY"] = date(2026, 11, 26); app.config["_backup_checked"] = 0
        client.get("/backup")
        self.assertEqual(len(backup.list_backups(self.folder)), 2)
