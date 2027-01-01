"""Application Settings and Password Management routes."""

from __future__ import annotations

import json

from pathlib import Path

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from config import INDIAN_STATES
from database import get_all_categories, get_conn, get_setting, get_settings, log_audit, now_iso, set_setting
from services.formatting import get_financial_year, percent_to_bps
from services.security import admin_required, hash_password, save_logo_upload, verify_password

settings_bp = Blueprint("settings", __name__)


@settings_bp.route("/settings", methods=["GET"])
@admin_required
def index():
    with get_conn() as conn:
        settings = get_settings(conn)
        categories = get_all_categories(conn)
        user = conn.execute(
            "SELECT id, username, display_name, role FROM users WHERE id = ?",
            (session["user_id"],),
        ).fetchone()
        all_users = [
            dict(r)
            for r in conn.execute(
                "SELECT id, username, display_name, role, is_active, created_at FROM users ORDER BY id ASC"
            ).fetchall()
        ]
    return render_template(
        "settings.html",
        settings=settings,
        states=INDIAN_STATES,
        categories=categories,
        user=dict(user) if user else {},
        all_users=all_users,
    )


@settings_bp.route("/settings/shop", methods=["POST"])
@admin_required
def save_shop():
    fields = [
        "shop_name", "shop_tagline", "shop_address", "shop_city", "shop_state",
        "shop_pincode", "shop_phone", "shop_email", "shop_gstin", "shop_pan", "shop_bis_no",
        "invoice_terms",
    ]
    logo_file = request.files.get("shop_logo")
    logo_filename = None
    if logo_file and logo_file.filename:
        try:
            logo_filename = save_logo_upload(logo_file)
        except ValueError as exc:
            flash(str(exc), "error")
            return redirect(url_for("settings.index"))

    with get_conn() as conn:
        for field in fields:
            val = request.form.get(field, "").strip()
            if field in ("shop_gstin", "shop_pan"):
                val = val.upper()
            set_setting(conn, field, val)
        if logo_filename:
            set_setting(conn, "shop_logo", logo_filename)
        if request.form.get("remove_logo") == "1":
            set_setting(conn, "shop_logo", "")
        log_audit(conn, "update_shop", "settings", "", "Updated shop profile")
    flash("Shop details saved.", "success")
    return redirect(url_for("settings.index"))


@settings_bp.route("/settings/billing", methods=["POST"])
@admin_required
def save_billing():
    try:
        prefix = request.form.get("invoice_prefix", "JD").strip().upper() or "JD"
        next_seq = max(1, int(request.form.get("invoice_next_seq", "1") or 1))
        fy_auto = "1" if request.form.get("invoice_fy_auto") == "1" else "0"
        tax_mode = request.form.get("default_tax_mode", "intra").strip()
        if tax_mode not in ("intra", "inter", "exempt"):
            tax_mode = "intra"
        cgst_bps = percent_to_bps(request.form.get("default_cgst_percent", "1.5"))
        sgst_bps = percent_to_bps(request.form.get("default_sgst_percent", "1.5"))
        igst_bps = percent_to_bps(request.form.get("default_igst_percent", "3.0"))
        making_type = request.form.get("default_making_type", "per_gram").strip()
        if making_type not in ("fixed", "per_gram", "percent", "per_piece"):
            making_type = "per_gram"
        wastage_bps = percent_to_bps(request.form.get("default_wastage_percent", "0"))
        round_enabled = "1" if request.form.get("round_off_enabled") == "1" else "0"
        round_mode = request.form.get("round_off_mode", "nearest").strip()
        if round_mode not in ("nearest", "down", "up", "none"):
            round_mode = "nearest"
        weight_decimals = request.form.get("weight_decimals", "3").strip()
        if weight_decimals not in ("2", "3"):
            weight_decimals = "3"
        hsn_gold = request.form.get("default_hsn_gold", "7113").strip()
        hsn_silver = request.form.get("default_hsn_silver", "7114").strip()
        rate_hours = max(1, int(request.form.get("rate_outdated_hours", "24") or 24))
        auto_backup = "1" if request.form.get("auto_backup_enabled") == "1" else "0"
        backup_dir = request.form.get("backup_dir", "").strip()
        if backup_dir:
            try:
                test_dir = Path(backup_dir).expanduser()
                test_dir.mkdir(parents=True, exist_ok=True)
                probe = test_dir / ".jeweldesk_write_test"
                probe.write_text("ok", encoding="utf-8")
                probe.unlink(missing_ok=True)
            except OSError as exc:
                raise ValueError(f"Backup folder is not writable: {exc}") from exc
        backup_keep = max(5, int(request.form.get("backup_keep_count", "30") or 30))

        with get_conn() as conn:
            set_setting(conn, "invoice_prefix", prefix)
            set_setting(conn, "invoice_next_seq", str(next_seq))
            set_setting(conn, "invoice_next_seq_fy", get_financial_year())
            set_setting(conn, "invoice_fy_auto", fy_auto)
            set_setting(conn, "default_tax_mode", tax_mode)
            set_setting(conn, "default_cgst_bps", str(cgst_bps))
            set_setting(conn, "default_sgst_bps", str(sgst_bps))
            set_setting(conn, "default_igst_bps", str(igst_bps))
            set_setting(conn, "default_gst_bps", str(cgst_bps + sgst_bps))
            set_setting(conn, "default_making_type", making_type)
            set_setting(conn, "default_wastage_bps", str(wastage_bps))
            set_setting(conn, "round_off_enabled", round_enabled)
            set_setting(conn, "round_off_mode", round_mode)
            set_setting(conn, "weight_decimals", weight_decimals)
            set_setting(conn, "default_hsn_gold", hsn_gold)
            set_setting(conn, "default_hsn_silver", hsn_silver)
            set_setting(conn, "rate_outdated_hours", str(rate_hours))
            set_setting(conn, "auto_backup_enabled", auto_backup)
            set_setting(conn, "backup_dir", backup_dir)
            set_setting(conn, "backup_keep_count", str(backup_keep))
            log_audit(conn, "update_billing", "settings", "", "Updated billing & tax settings")
        flash("Billing, tax, and backup preferences saved.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("settings.index"))


@settings_bp.route("/settings/category", methods=["POST"])
@admin_required
def add_category():
    name = request.form.get("category_name", "").strip()
    if not name:
        flash("Category name cannot be empty.", "error")
        return redirect(url_for("settings.index"))
    with get_conn() as conn:
        raw = get_setting(conn, "custom_categories", "[]")
        try:
            custom = json.loads(raw) if raw else []
        except json.JSONDecodeError:
            custom = []
        if name not in custom:
            custom.append(name)
            set_setting(conn, "custom_categories", json.dumps(custom))
    flash(f"Custom category '{name}' added.", "success")
    return redirect(url_for("settings.index"))


@settings_bp.route("/settings/password", methods=["POST"])
@admin_required
def change_password():
    current_pw = request.form.get("current_password", "")
    new_pw = request.form.get("new_password", "")
    confirm_pw = request.form.get("confirm_password", "")

    if len(new_pw) < 6:
        flash("New password must be at least 6 characters.", "error")
        return redirect(url_for("settings.index"))
    if new_pw != confirm_pw:
        flash("New password and confirmation do not match.", "error")
        return redirect(url_for("settings.index"))

    with get_conn() as conn:
        user = conn.execute(
            "SELECT id, password_hash FROM users WHERE id = ?", (session["user_id"],)
        ).fetchone()
        if not user or not verify_password(user["password_hash"], current_pw):
            flash("Current password is incorrect.", "error")
            return redirect(url_for("settings.index"))
        conn.execute(
            "UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?",
            (hash_password(new_pw), now_iso(), user["id"]),
        )
        log_audit(conn, "change_password", "user", user["id"], "Password updated")
    flash("Application password updated successfully.", "success")
    return redirect(url_for("settings.index"))


@settings_bp.route("/settings/users/create", methods=["POST"])
@admin_required
def create_user():
    import sqlite3

    username = request.form.get("username", "").strip().lower()
    display_name = request.form.get("display_name", "").strip()
    role = request.form.get("role", "staff").strip().lower()
    password = request.form.get("password", "")

    if role not in ("admin", "staff"):
        role = "staff"
    if not username or len(username) < 2 or " " in username:
        flash("Username must be at least 2 characters with no spaces.", "error")
        return redirect(url_for("settings.index"))
    if not display_name:
        display_name = username.title()
    if len(password) < 6:
        flash("Password must be at least 6 characters.", "error")
        return redirect(url_for("settings.index"))

    now = now_iso()
    try:
        with get_conn() as conn:
            cur = conn.execute(
                """
                INSERT INTO users (username, display_name, password_hash, role, is_active, created_at, updated_at)
                VALUES (?, ?, ?, ?, 1, ?, ?)
                """,
                (username, display_name, hash_password(password), role, now, now),
            )
            log_audit(conn, "create_user", "user", cur.lastrowid, f"Created {role} user '{username}'")
        flash(f"User '{username}' ({role.title()}) created.", "success")
    except sqlite3.IntegrityError:
        flash(f"Username '{username}' already exists.", "error")
    return redirect(url_for("settings.index"))


@settings_bp.route("/settings/users/<int:user_id>/toggle-active", methods=["POST"])
@admin_required
def toggle_user_active(user_id: int):
    if user_id == session.get("user_id"):
        flash("You cannot disable your own account while logged in.", "error")
        return redirect(url_for("settings.index"))
    with get_conn() as conn:
        row = conn.execute("SELECT username, is_active FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            flash("User not found.", "error")
            return redirect(url_for("settings.index"))
        new_active = 0 if row["is_active"] else 1
        conn.execute(
            "UPDATE users SET is_active = ?, updated_at = ? WHERE id = ?",
            (new_active, now_iso(), user_id),
        )
        log_audit(conn, "toggle_user", "user", user_id, f"Set '{row['username']}' active={new_active}")
    flash(f"User '{row['username']}' {'enabled' if new_active else 'disabled'}.", "success")
    return redirect(url_for("settings.index"))


@settings_bp.route("/settings/users/<int:user_id>/toggle-role", methods=["POST"])
@admin_required
def toggle_user_role(user_id: int):
    if user_id == session.get("user_id"):
        flash("You cannot change your own role while logged in.", "error")
        return redirect(url_for("settings.index"))
    with get_conn() as conn:
        row = conn.execute("SELECT username, role FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            flash("User not found.", "error")
            return redirect(url_for("settings.index"))
        if row["role"] == "owner":
            flash("The primary owner account role cannot be changed.", "error")
            return redirect(url_for("settings.index"))
        new_role = "staff" if row["role"] == "admin" else "admin"
        conn.execute(
            "UPDATE users SET role = ?, updated_at = ? WHERE id = ?",
            (new_role, now_iso(), user_id),
        )
        log_audit(conn, "change_user_role", "user", user_id, f"Set '{row['username']}' role={new_role}")
    flash(f"User '{row['username']}' is now {new_role.title()}.", "success")
    return redirect(url_for("settings.index"))


@settings_bp.route("/settings/users/<int:user_id>/reset-password", methods=["POST"])
@admin_required
def reset_user_password(user_id: int):
    new_pw = request.form.get("new_password", "")
    if len(new_pw) < 6:
        flash("Password must be at least 6 characters.", "error")
        return redirect(url_for("settings.index"))
    with get_conn() as conn:
        row = conn.execute("SELECT username FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            flash("User not found.", "error")
            return redirect(url_for("settings.index"))
        conn.execute(
            "UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?",
            (hash_password(new_pw), now_iso(), user_id),
        )
        log_audit(conn, "reset_user_password", "user", user_id, f"Password reset for '{row['username']}'")
    flash(f"Password reset for '{row['username']}'.", "success")
    return redirect(url_for("settings.index"))
