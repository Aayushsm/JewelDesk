"""Authentication, CSRF protection, and upload sanitization helpers."""

from __future__ import annotations

import hmac
import re
import secrets
from functools import wraps
from pathlib import Path

from flask import Flask, abort, flash, jsonify, redirect, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from config import ALLOWED_LOGO_EXTENSIONS, MAX_UPLOAD_SIZE_BYTES, UPLOADS_DIR


def hash_password(password: str) -> str:
    return generate_password_hash(password, method="scrypt")


def verify_password(password_hash: str, password: str) -> bool:
    if not password_hash or not password:
        return False
    return check_password_hash(password_hash, password)


def get_csrf_token() -> str:
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def validate_csrf() -> bool:
    expected = session.get("_csrf_token")
    if not expected:
        return False
    supplied = (
        request.headers.get("X-CSRF-Token")
        or request.form.get("_csrf_token")
        or (request.get_json(silent=True) or {}).get("_csrf_token")
        if request.is_json
        else (request.headers.get("X-CSRF-Token") or request.form.get("_csrf_token"))
    )
    if not supplied:
        return False
    return hmac.compare_digest(str(expected), str(supplied))


def is_api_request() -> bool:
    return (
        request.path.startswith("/api/")
        or request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or (request.accept_mimetypes.best == "application/json" and not request.accept_mimetypes.accept_html)
    )


def is_admin_role(role: str | None) -> bool:
    return (role or "").lower() in ("owner", "admin")


def current_user_role() -> str:
    if not session.get("user_id"):
        return ""
    return (session.get("role") or "staff").lower()


def is_admin() -> bool:
    return bool(session.get("user_id")) and is_admin_role(session.get("role"))


def _sync_session_user():
    """Verify the logged-in user still exists and is active, refreshing role."""
    user_id = session.get("user_id")
    if not user_id:
        return None
    from database import get_conn

    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, username, display_name, role, is_active FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    if not row or not row["is_active"]:
        session.clear()
        return None
    session["role"] = row["role"]
    session["display_name"] = row["display_name"]
    session["username"] = row["username"]
    return dict(row)


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("user_id") or not _sync_session_user():
            if is_api_request():
                return jsonify({"error": "Authentication required", "login_required": True}), 401
            return redirect(url_for("auth.login", next=request.path))
        return view(*args, **kwargs)

    return wrapped


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        user = _sync_session_user() if session.get("user_id") else None
        if not user:
            if is_api_request():
                return jsonify({"error": "Authentication required", "login_required": True}), 401
            return redirect(url_for("auth.login", next=request.path))
        if not is_admin_role(user["role"]):
            if is_api_request():
                return jsonify({"error": "Admin access is required for this action."}), 403
            flash("Admin access is required to open that section.", "warning")
            return redirect(url_for("billing.index"))
        return view(*args, **kwargs)

    return wrapped


def save_logo_upload(file_storage) -> str:
    """Validate and safely store a shop logo image. Returns filename relative to uploads dir."""
    if not file_storage or not file_storage.filename:
        raise ValueError("No file selected.")
    original_name = Path(file_storage.filename).name
    ext = Path(original_name).suffix.lower()
    if ext not in ALLOWED_LOGO_EXTENSIONS:
        raise ValueError("Allowed logo formats: PNG, JPG, JPEG, WEBP, or SVG.")

    data = file_storage.read(MAX_UPLOAD_SIZE_BYTES + 1)
    if len(data) == 0:
        raise ValueError("Uploaded file is empty.")
    if len(data) > MAX_UPLOAD_SIZE_BYTES:
        raise ValueError("Logo file must be 2 MB or smaller.")

    if ext == ".svg":
        text = data.decode("utf-8", errors="ignore")
        if "<svg" not in text.lower():
            raise ValueError("Invalid SVG file.")
        # Strip potentially active content from SVG uploads.
        text = re.sub(r"<script\b[^>]*>.*?</script>", "", text, flags=re.IGNORECASE | re.DOTALL)
        text = re.sub(r"<foreignObject\b[^>]*>.*?</foreignObject>", "", text, flags=re.IGNORECASE | re.DOTALL)
        text = re.sub(r"\bon[a-z]+\s*=\s*(['\"]).*?\1", "", text, flags=re.IGNORECASE | re.DOTALL)
        text = re.sub(r"\bon[a-z]+\s*=\s*[^\s>]+", "", text, flags=re.IGNORECASE)
        text = re.sub(r"javascript\s*:", "", text, flags=re.IGNORECASE)
        data = text.encode("utf-8")
    elif ext in {".png"} and not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("File content does not match PNG format.")
    elif ext in {".jpg", ".jpeg"} and not data.startswith(b"\xff\xd8\xff"):
        raise ValueError("File content does not match JPEG format.")
    elif ext == ".webp" and not (data[:4] == b"RIFF" and data[8:12] == b"WEBP"):
        raise ValueError("File content does not match WEBP format.")

    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    safe_filename = f"shop_logo_{secrets.token_hex(8)}{ext}"
    target = (UPLOADS_DIR / safe_filename).resolve()
    if target.parent != UPLOADS_DIR.resolve():
        raise ValueError("Invalid upload path.")
    target.write_bytes(data)
    return safe_filename


def save_stock_photo(file_storage) -> str:
    """Validate and safely store a jewellery stock reference photo (PNG/JPG/JPEG/WEBP, max 3 MB)."""
    if not file_storage or not file_storage.filename:
        raise ValueError("No photo selected.")
    original_name = Path(file_storage.filename).name
    ext = Path(original_name).suffix.lower()
    if ext not in {".png", ".jpg", ".jpeg", ".webp"}:
        raise ValueError("Allowed stock photo formats: PNG, JPG, JPEG, or WEBP.")

    max_bytes = 3 * 1024 * 1024
    data = file_storage.read(max_bytes + 1)
    if len(data) == 0:
        raise ValueError("Uploaded photo is empty.")
    if len(data) > max_bytes:
        raise ValueError("Stock photo must be 3 MB or smaller.")

    if ext == ".png" and not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("File content does not match PNG format.")
    if ext in {".jpg", ".jpeg"} and not data.startswith(b"\xff\xd8\xff"):
        raise ValueError("File content does not match JPEG format.")
    if ext == ".webp" and not (data[:4] == b"RIFF" and data[8:12] == b"WEBP"):
        raise ValueError("File content does not match WEBP format.")

    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    safe_filename = f"stock_{secrets.token_hex(8)}{ext}"
    target = (UPLOADS_DIR / safe_filename).resolve()
    if target.parent != UPLOADS_DIR.resolve():
        raise ValueError("Invalid upload path.")
    target.write_bytes(data)
    return safe_filename


def register_csrf_protection(app: Flask) -> None:
    @app.before_request
    def _check_csrf():
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            if not validate_csrf():
                if is_api_request():
                    return jsonify({"error": "Security token expired or invalid. Please refresh the page."}), 400
                flash("Security token expired or invalid. Please try again.", "error")
                return redirect(request.referrer or url_for("dashboard.index"))
