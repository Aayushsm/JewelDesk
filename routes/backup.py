"""Backup & Restore routes."""

from __future__ import annotations

from pathlib import Path
from tempfile import NamedTemporaryFile

from flask import Blueprint, flash, redirect, render_template, request, send_file, url_for

from database import get_conn, get_settings
from services.backup_service import create_backup, resolve_backup_dir, restore_from_backup, validate_backup_file
from services.security import login_required

backup_bp = Blueprint("backup", __name__)


@backup_bp.route("/backup", methods=["GET"])
@login_required
def index():
    with get_conn() as conn:
        settings = get_settings(conn)
        backup_dir = resolve_backup_dir(conn)
        logs = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM backup_logs ORDER BY id DESC LIMIT 50"
            ).fetchall()
        ]
        last_success = conn.execute(
            "SELECT * FROM backup_logs WHERE status = 'success' ORDER BY id DESC LIMIT 1"
        ).fetchone()
    for log in logs:
        log["file_exists"] = Path(log["filepath"]).exists()

    return render_template(
        "backup.html",
        logs=logs,
        last_success=dict(last_success) if last_success else None,
        backup_dir=str(backup_dir),
        auto_enabled=settings.get("auto_backup_enabled", "1") == "1",
    )


@backup_bp.route("/backup/create", methods=["POST"])
@login_required
def create():
    notes = request.form.get("notes", "Manual backup").strip()
    try:
        res = create_backup(backup_type="manual", notes=notes)
        flash(f"Backup created successfully: {res['filename']}", "success")
    except Exception as exc:
        flash(f"Backup failed: {exc}", "error")
    return redirect(url_for("backup.index"))


@backup_bp.route("/backup/<int:backup_id>/download", methods=["GET"])
@login_required
def download(backup_id: int):
    with get_conn() as conn:
        row = conn.execute("SELECT filename, filepath FROM backup_logs WHERE id = ?", (backup_id,)).fetchone()
    if not row:
        flash("Backup record not found.", "error")
        return redirect(url_for("backup.index"))
    path = Path(row["filepath"])
    if not path.exists():
        flash("Backup file is no longer on disk at its recorded path.", "error")
        return redirect(url_for("backup.index"))
    return send_file(str(path), as_attachment=True, download_name=row["filename"])


@backup_bp.route("/backup/restore", methods=["POST"])
@login_required
def restore():
    confirm = request.form.get("confirm_restore") == "yes"
    if not confirm:
        flash("Please tick the confirmation checkbox before restoring a backup.", "error")
        return redirect(url_for("backup.index"))

    backup_id = request.form.get("backup_id", type=int)
    uploaded = request.files.get("backup_file")

    if backup_id:
        with get_conn() as conn:
            row = conn.execute("SELECT filepath FROM backup_logs WHERE id = ?", (backup_id,)).fetchone()
        if not row or not Path(row["filepath"]).exists():
            flash("Selected backup file was not found.", "error")
            return redirect(url_for("backup.index"))
        try:
            res = restore_from_backup(Path(row["filepath"]))
            flash(
                f"Database restored from {res['restored_from']}. "
                f"Safety backup saved as {res['pre_restore_backup']}.",
                "success",
            )
        except Exception as exc:
            flash(f"Restore aborted safely: {exc}", "error")
        return redirect(url_for("backup.index"))

    if uploaded and uploaded.filename:
        tmp_path = None
        try:
            with NamedTemporaryFile(suffix=".db", delete=False) as tmp:
                uploaded.save(tmp.name)
                tmp_path = Path(tmp.name)
            ok, msg = validate_backup_file(tmp_path)
            if not ok:
                flash(f"Invalid backup file: {msg}", "error")
                return redirect(url_for("backup.index"))
            res = restore_from_backup(tmp_path)
            flash(
                f"Database restored from uploaded file ({uploaded.filename}). "
                f"Safety backup saved as {res['pre_restore_backup']}.",
                "success",
            )
        except Exception as exc:
            flash(f"Restore aborted safely: {exc}", "error")
        finally:
            if tmp_path and tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
        return redirect(url_for("backup.index"))

    flash("Please upload a backup file or choose one from backup history.", "error")
    return redirect(url_for("backup.index"))
