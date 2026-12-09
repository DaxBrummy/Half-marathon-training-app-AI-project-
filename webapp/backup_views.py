"""
webapp/backup_views.py - The Backup page.

Your data is one SQLite file. This page makes safe copies of it, lets you
download a copy or a spreadsheet export, restore a backup, and check the file
is healthy. The real work is backup.py (plain Python, no web code).

Because the web version runs in a browser, "choose a folder" and "choose a
file" become downloads and uploads. Backups made with "Back up now" are saved
on this computer in the backup folder; "Download" gives you a copy through the
browser (to keep somewhere else, such as a cloud drive).
"""

import io
import os
import sqlite3
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

from flask import (Blueprint, current_app, flash, redirect, render_template,
                   request, send_file, url_for)

import backup
import db
from webapp.helpers import db_path
from webapp.viewmodels import backup_view

bp = Blueprint("backup", __name__, url_prefix="/backup")


def _folder():
    return Path(current_app.config["BACKUP_FOLDER"])


def _find_backup(name):
    """A listed backup by file name. Only files the app lists are allowed,
    so a crafted name can never reach another file."""
    return next((p for p in backup.list_backups(_folder())
                 if p.name == name), None)


def _reload(path):
    """Make sure a restored database has every table/column this version
    expects (a backup from an older version may lack newer ones)."""
    db.init_db(path)


@bp.route("")
def backup_page():
    return render_template("backup.html", page="Backup",
                           v=backup_view(db_path(), _folder()))


@bp.route("/now", methods=["POST"])
def backup_now():
    try:
        path = backup.backup_database(db_path(), _folder())
        backup.prune_backups(_folder(), backup.DEFAULT_KEEP)
    except OSError as problem:
        flash(f"Couldn't make the backup: {problem}", "error")
    else:
        flash(f"Backup saved: {path.name}", "ok")
    return redirect(url_for("backup.backup_page"))


@bp.route("/check", methods=["POST"])
def check():
    healthy, message = backup.check_database(db_path())
    if healthy:
        flash("Your data looks healthy.", "ok")
    else:
        flash(f"Problem found: {message} Try restoring a backup.", "error")
    return redirect(url_for("backup.backup_page"))


@bp.route("/download/<name>")
def download(name):
    path = _find_backup(name)
    if path is None:
        flash("That backup no longer exists.", "error")
        return redirect(url_for("backup.backup_page"))
    return send_file(path, as_attachment=True, download_name=path.name,
                     mimetype="application/octet-stream")


@bp.route("/download-current")
def download_current():
    """A fresh, consistent copy of the live database."""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    with tempfile.TemporaryDirectory() as folder:
        copy = backup.backup_database(db_path(), folder)
        data = io.BytesIO(copy.read_bytes())
    return send_file(data, as_attachment=True,
                     download_name=f"{backup.PREFIX}{stamp}{backup.SUFFIX}",
                     mimetype="application/octet-stream")


@bp.route("/export.zip")
def export_zip():
    """Every table as a CSV file, zipped, for Excel / Numbers / Sheets."""
    stamp = datetime.now().strftime("%Y%m%d")
    buffer = io.BytesIO()
    with tempfile.TemporaryDirectory() as folder:
        target, _counts = backup.export_csv(db_path(), folder)
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for csv_file in sorted(target.glob("*.csv")):
                archive.write(csv_file, csv_file.name)
    buffer.seek(0)
    return send_file(buffer, as_attachment=True, mimetype="application/zip",
                     download_name=f"half_marathon_export_{stamp}.zip")


def _restore(source_path):
    """Restore from a file; returns the safety copy's name. ValueError for
    a bad file, OSError for disk problems."""
    safety = backup.restore_database(source_path, db_path(), _folder())
    _reload(db_path())
    return safety.name if safety else "(none; there was no data)"


@bp.route("/restore/<name>", methods=["GET", "POST"])
def restore(name):
    path = _find_backup(name)
    if path is None:
        flash("That backup no longer exists.", "error")
        return redirect(url_for("backup.backup_page"))
    if request.method == "POST":
        try:
            safety = _restore(path)
        except (ValueError, OSError, sqlite3.Error) as problem:
            flash(f"Couldn't restore: {problem}", "error")
        else:
            flash(f"Restored. Your previous data was saved as {safety}, so "
                  "you can undo this.", "ok")
        return redirect(url_for("backup.backup_page"))
    return render_template(
        "confirm.html", page="Backup", title="Restore this backup?",
        message=f"Replace your current data with the backup {name}? "
                "Your current data is saved first, so you can undo this.",
        action=url_for("backup.restore", name=name),
        button="Restore backup", cancel=url_for("backup.backup_page"))


@bp.route("/restore-upload", methods=["POST"])
def restore_upload():
    upload = request.files.get("file")
    if upload is None or not upload.filename:
        flash("Choose a backup file (.db) first.", "error")
    elif not request.form.get("confirm"):
        flash("Tick the box to confirm you want to replace your current "
              "data.", "error")
    else:
        handle, temp = tempfile.mkstemp(suffix=".db")
        os.close(handle)
        try:
            upload.save(temp)
            safety = _restore(temp)
        except (ValueError, OSError, sqlite3.Error) as problem:
            flash(f"Couldn't restore: {problem}", "error")
        else:
            flash(f"Restored from {Path(upload.filename).name}. Your "
                  f"previous data was saved as {safety}.", "ok")
        finally:
            os.remove(temp)
    return redirect(url_for("backup.backup_page"))
