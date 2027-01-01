"""First-launch setup, login, and logout routes."""

from __future__ import annotations

from flask import Blueprint, flash, redirect, render_template, request, send_from_directory, session, url_for

from config import INDIAN_STATES, UPLOADS_DIR
from database import get_conn, get_settings, log_audit, now_iso, set_setting
from services.security import hash_password, is_admin_role, save_logo_upload, verify_password

auth_bp = Blueprint("auth", __name__)


def has_any_user() -> bool:
    with get_conn() as conn:
        row = conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()
        return int(row["cnt"]) > 0


@auth_bp.route("/uploads/<path:filename>")
def uploaded_file(filename: str):
    resp = send_from_directory(str(UPLOADS_DIR), filename)
    if filename.lower().endswith(".svg"):
        resp.headers["Content-Security-Policy"] = "sandbox"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@auth_bp.route("/setup", methods=["GET", "POST"])
def setup():
    if has_any_user():
        return redirect(url_for("auth.login"))

    if request.method == "POST":
        shop_name = request.form.get("shop_name", "").strip()
        shop_phone = request.form.get("shop_phone", "").strip()
        shop_address = request.form.get("shop_address", "").strip()
        shop_state = request.form.get("shop_state", "Maharashtra").strip()
        shop_gstin = request.form.get("shop_gstin", "").strip().upper()
        invoice_prefix = request.form.get("invoice_prefix", "JD").strip().upper() or "JD"
        display_name = request.form.get("display_name", "Shop Owner").strip() or "Shop Owner"
        username = request.form.get("username", "admin").strip().lower() or "admin"
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")

        if not shop_name:
            flash("Please enter your shop name.", "error")
        elif len(password) < 6:
            flash("Password must be at least 6 characters long.", "error")
        elif password != confirm:
            flash("Passwords do not match.", "error")
        else:
            logo_filename = ""
            logo_file = request.files.get("shop_logo")
            if logo_file and logo_file.filename:
                try:
                    logo_filename = save_logo_upload(logo_file)
                except ValueError as exc:
                    flash(str(exc), "error")
                    return render_template("setup.html", states=INDIAN_STATES, form=request.form)

            now = now_iso()
            with get_conn() as conn:
                conn.execute(
                    """
                    INSERT INTO users (username, display_name, password_hash, role, created_at, updated_at)
                    VALUES (?, ?, ?, 'owner', ?, ?)
                    """,
                    (username, display_name, hash_password(password), now, now),
                )
                user = conn.execute("SELECT id, display_name, username, role FROM users WHERE username = ?", (username,)).fetchone()
                set_setting(conn, "shop_name", shop_name)
                set_setting(conn, "shop_phone", shop_phone)
                set_setting(conn, "shop_address", shop_address)
                set_setting(conn, "shop_state", shop_state)
                set_setting(conn, "shop_gstin", shop_gstin)
                set_setting(conn, "invoice_prefix", invoice_prefix)
                if logo_filename:
                    set_setting(conn, "shop_logo", logo_filename)
                log_audit(conn, "setup", "system", user["id"], f"Initial setup completed for {shop_name}")

            session.clear()
            session.permanent = True
            session["user_id"] = user["id"]
            session["username"] = user["username"]
            session["display_name"] = user["display_name"]
            session["role"] = user["role"]
            flash("Welcome to JewelDesk! Your shop has been set up.", "success")
            return redirect(url_for("dashboard.index"))

    return render_template("setup.html", states=INDIAN_STATES, form=request.form)


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if not has_any_user():
        return redirect(url_for("auth.setup"))
    if session.get("user_id"):
        target = "dashboard.index" if is_admin_role(session.get("role")) else "billing.index"
        return redirect(url_for(target))

    with get_conn() as conn:
        settings = get_settings(conn)

    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()
        password = request.form.get("password", "")
        with get_conn() as conn:
            user = conn.execute(
                "SELECT id, username, display_name, password_hash, role, is_active FROM users WHERE username = ?",
                (username,),
            ).fetchone()
            if user and verify_password(user["password_hash"], password):
                if not user["is_active"]:
                    flash("This user account has been disabled. Contact the Admin.", "error")
                    return render_template("login.html", shop_settings=settings)
                log_audit(conn, "login", "user", user["id"], f"User '{username}' logged in")
                session.clear()
                session.permanent = True
                session["user_id"] = user["id"]
                session["username"] = user["username"]
                session["display_name"] = user["display_name"]
                session["role"] = user["role"]
                next_url = request.args.get("next", "")
                if next_url and next_url.startswith("/") and not next_url.startswith("//"):
                    return redirect(next_url)
                target = "dashboard.index" if is_admin_role(user["role"]) else "billing.index"
                return redirect(url_for(target))
        flash("Invalid username or password.", "error")

    return render_template("login.html", shop_settings=settings)


@auth_bp.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("You have been logged out safely.", "success")
    return redirect(url_for("auth.login"))
