"""SQLite safe online backup, integrity verification, auto-backup, and restore."""

from __future__ import annotations

import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

from config import BACKUPS_DIR, SCHEMA_VERSION
from database import connect_db, get_conn, get_db_path, get_setting, log_audit, now_iso, today_iso

REQUIRED_TABLES = {
    "schema_meta", "users", "settings", "metal_rates", "customers",
    "inventory_items", "stock_movements", "invoices", "invoice_items",
    "old_metal_exchanges", "payments", "backup_logs",
}


def resolve_backup_dir(conn: sqlite3.Connection | None = None) -> Path:
    custom = ""
    if conn is not None:
        custom = get_setting(conn, "backup_dir", "").strip()
    target = Path(custom).expanduser() if custom else BACKUPS_DIR
    target.mkdir(parents=True, exist_ok=True)
    return target


def create_backup(
    backup_type: str = "manual",
    notes: str = "",
    db_path: Path | str | None = None,
    dest_dir: Path | str | None = None,
) -> dict:
    """Create a consistent SQLite backup using sqlite3.Connection.backup()."""
    source_path = get_db_path(db_path)
    if not source_path.exists():
        raise FileNotFoundError("Database file not found.")

    with get_conn(source_path) as conn:
        target_dir = Path(dest_dir) if dest_dir else resolve_backup_dir(conn)
        target_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    suffix = f"_{backup_type}" if backup_type != "manual" else ""
    filename = f"JewelDesk_Backup_{timestamp}{suffix}.db"
    target_path = target_dir / filename

    src_conn = sqlite3.connect(str(source_path), timeout=15.0)
    dst_conn = sqlite3.connect(str(target_path))
    try:
        src_conn.backup(dst_conn)
        # Convert backup copy to rollback journal mode so it is a single portable .db file
        # with no -wal/-shm sidecars when copied to a pen drive or external disk.
        dst_conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        dst_conn.execute("PRAGMA journal_mode=DELETE;")
        dst_conn.commit()
    finally:
        dst_conn.close()
        src_conn.close()

    # Remove any lingering sidecar files that may have existed during backup.
    for suffix in ("-wal", "-shm"):
        Path(str(target_path) + suffix).unlink(missing_ok=True)

    # Verify the written backup before recording success.
    ok, msg = validate_backup_file(target_path)
    if not ok:
        target_path.unlink(missing_ok=True)
        raise ValueError(f"Backup verification failed: {msg}")

    size_bytes = target_path.stat().st_size
    with get_conn(source_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO backup_logs (filename, filepath, backup_type, size_bytes, status, notes, created_at)
            VALUES (?, ?, ?, ?, 'success', ?, ?)
            """,
            (filename, str(target_path), backup_type, size_bytes, notes.strip(), now_iso()),
        )
        log_audit(conn, "backup", "database", cur.lastrowid, f"{backup_type} backup: {filename}")
        keep_count = max(5, int(get_setting(conn, "backup_keep_count", "30") or 30))

    prune_old_backups(target_dir, keep_count, backup_type="auto")
    return {
        "filename": filename,
        "filepath": str(target_path),
        "size_bytes": size_bytes,
        "backup_type": backup_type,
        "created_at": now_iso(),
    }


def prune_old_backups(target_dir: Path, keep_count: int, backup_type: str = "auto") -> None:
    """Keep only the most recent automatic backups; never delete manual/pre_restore ones."""
    if backup_type != "auto":
        return
    pattern = "JewelDesk_Backup_*_auto.db"
    files = sorted(target_dir.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)
    for old_file in files[keep_count:]:
        try:
            old_file.unlink()
        except OSError:
            pass


def validate_backup_file(filepath: Path | str) -> tuple[bool, str]:
    """Validate SQLite integrity, required tables, and schema version compatibility."""
    path = Path(filepath)
    if not path.exists() or not path.is_file():
        return False, "Backup file does not exist."
    if path.stat().st_size < 4096:
        return False, "Backup file is too small to be a valid JewelDesk database."

    try:
        header = path.read_bytes()[:16]
        if header != b"SQLite format 3\x00":
            return False, "File is not a valid SQLite database."

        conn = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
        try:
            integrity = conn.execute("PRAGMA integrity_check;").fetchone()
            if not integrity or integrity[0] != "ok":
                return False, f"Database integrity check failed: {integrity[0] if integrity else 'unknown'}"

            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall()
            }
            missing = REQUIRED_TABLES - tables
            if missing:
                return False, f"Incompatible backup schema. Missing tables: {', '.join(sorted(missing))}"

            row = conn.execute("SELECT value FROM schema_meta WHERE key = 'schema_version'").fetchone()
            if not row:
                return False, "Backup is missing schema version metadata."
            ver = int(row[0])
            if ver > SCHEMA_VERSION:
                return False, f"Backup schema version ({ver}) is newer than this app ({SCHEMA_VERSION})."
        finally:
            conn.close()
    except sqlite3.Error as exc:
        return False, f"SQLite error: {exc}"
    except Exception as exc:
        return False, f"Validation error: {exc}"
    return True, "Valid JewelDesk backup."


def restore_from_backup(
    backup_path: Path | str,
    db_path: Path | str | None = None,
    backup_dir: Path | str | None = None,
) -> dict:
    """Safely validate backup, snapshot current DB, and restore via SQLite backup API."""
    src_file = Path(backup_path)
    ok, msg = validate_backup_file(src_file)
    if not ok:
        raise ValueError(msg)

    live_path = get_db_path(db_path)
    pre_backup = None
    if live_path.exists():
        pre_backup = create_backup(
            backup_type="pre_restore",
            notes=f"Automatic safety backup before restoring {src_file.name}",
            db_path=live_path,
            dest_dir=backup_dir,
        )

    # Restore using SQLite's backup API into a temp file first, then swap cleanly.
    tmp_path = live_path.with_suffix(".restoring.tmp")
    if tmp_path.exists():
        tmp_path.unlink()

    src_conn = sqlite3.connect(str(src_file))
    dst_conn = sqlite3.connect(str(tmp_path))
    try:
        src_conn.backup(dst_conn)
        dst_conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        dst_conn.execute("PRAGMA journal_mode=DELETE;")
        dst_conn.commit()
    finally:
        dst_conn.close()
        src_conn.close()

    ok_tmp, msg_tmp = validate_backup_file(tmp_path)
    if not ok_tmp:
        tmp_path.unlink(missing_ok=True)
        raise ValueError(f"Restored copy failed verification: {msg_tmp}")

    # Remove stale WAL/SHM files before replacing live DB file.
    for suffix in ("-wal", "-shm"):
        sidecar = Path(str(live_path) + suffix)
        if sidecar.exists():
            sidecar.unlink(missing_ok=True)

    shutil.move(str(tmp_path), str(live_path))

    # Re-open cleanly to ensure WAL mode, preserve pre-restore safety log, & log audit entry.
    conn = connect_db(live_path)
    try:
        if pre_backup:
            conn.execute(
                """
                INSERT INTO backup_logs (filename, filepath, backup_type, size_bytes, status, notes, created_at)
                VALUES (?, ?, 'pre_restore', ?, 'success', ?, ?)
                """,
                (
                    pre_backup["filename"],
                    pre_backup["filepath"],
                    pre_backup["size_bytes"],
                    f"Safety backup taken before restoring {src_file.name}",
                    pre_backup["created_at"],
                ),
            )
        log_audit(conn, "restore", "database", src_file.name, f"Restored from {src_file.name}")
        conn.commit()
    finally:
        conn.close()

    return {
        "restored_from": src_file.name,
        "pre_restore_backup": pre_backup["filename"] if pre_backup else None,
    }


def maybe_run_auto_backup(db_path: Path | str | None = None) -> dict | None:
    """Run an automatic daily backup if enabled and none was created today."""
    try:
        with get_conn(db_path) as conn:
            if get_setting(conn, "auto_backup_enabled", "1") != "1":
                return None
            today = today_iso()
            existing = conn.execute(
                """
                SELECT id FROM backup_logs
                WHERE backup_type = 'auto' AND status = 'success' AND substr(created_at, 1, 10) = ?
                LIMIT 1
                """,
                (today,),
            ).fetchone()
            if existing:
                return None
        return create_backup(backup_type="auto", notes="Automatic daily backup", db_path=db_path)
    except Exception:
        return None
