"""JewelDesk — Offline Jewellery Shop Billing & Management Application."""

from __future__ import annotations

import logging
import os
import sys
import traceback
from datetime import datetime
from logging.handlers import RotatingFileHandler

from flask import Flask, jsonify, redirect, render_template, request, session, url_for

from config import Config, HOST, LOGS_DIR, PORT, ensure_directories
from database import get_conn, get_settings, init_db
from routes.auth import auth_bp, has_any_user
from routes.backup import backup_bp
from routes.billing import billing_bp
from routes.customers import customers_bp
from routes.dashboard import dashboard_bp
from routes.inventory import inventory_bp
from routes.invoices import invoices_bp
from routes.payments import payments_bp
from routes.rates import rates_bp
from routes.reports import reports_bp
from routes.settings import settings_bp
from routes.tags import tags_bp
from routes.urd import urd_bp
from services.backup_service import maybe_run_auto_backup
from services.formatting import (
    amount_in_words_inr,
    format_bps,
    format_date_in,
    format_datetime_in,
    format_inr,
    format_weight,
)
from services.security import current_user_role, get_csrf_token, is_admin, register_csrf_protection


def configure_logging(app: Flask) -> None:
    ensure_directories()
    log_file = LOGS_DIR / "jeweldesk.log"
    handler = RotatingFileHandler(str(log_file), maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    handler.setLevel(logging.INFO)
    app.logger.setLevel(logging.INFO)
    if not app.logger.handlers:
        app.logger.addHandler(handler)


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__)
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)

    configure_logging(app)
    init_db()

    # Run automatic daily backup safely in the background only during normal launch.
    if not app.config.get("TESTING"):
        maybe_run_auto_backup()

    register_csrf_protection(app)

    # Register Jinja filters for exact Indian formatting.
    app.jinja_env.filters["inr"] = format_inr
    app.jinja_env.filters["wt"] = format_weight
    app.jinja_env.filters["bps"] = format_bps
    app.jinja_env.filters["date_in"] = format_date_in
    app.jinja_env.filters["dt_in"] = format_datetime_in
    app.jinja_env.filters["inr_words"] = amount_in_words_inr

    @app.before_request
    def _ensure_first_run_setup():
        if request.endpoint in ("static", "auth.setup", "auth.uploaded_file", "health"):
            return None
        if not has_any_user() and request.endpoint != "auth.setup":
            return redirect(url_for("auth.setup"))
        return None

    @app.after_request
    def _security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        return response

    @app.context_processor
    def _inject_globals():
        try:
            with get_conn() as conn:
                shop = get_settings(conn)
        except Exception:
            shop = {}
        return {
            "shop": shop,
            "csrf_token": get_csrf_token,
            "today_display": datetime.now().strftime("%A, %d %B %Y"),
            "current_user_name": session.get("display_name", ""),
            "current_user_role": current_user_role(),
            "is_admin": is_admin(),
        }

    @app.route("/health")
    def health():
        return jsonify({"status": "ok", "app": "JewelDesk"})

    @app.errorhandler(404)
    def _not_found(_err):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Not found"}), 404
        return render_template("error.html", code=404, message="The page you are looking for does not exist."), 404

    @app.errorhandler(500)
    def _server_error(err):
        app.logger.error("Internal server error: %s", err)
        if request.path.startswith("/api/"):
            return jsonify({"error": "An internal error occurred."}), 500
        return render_template("error.html", code=500, message="Something went wrong. Please check logs/jeweldesk.log."), 500

    # Register blueprints
    app.register_blueprint(auth_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(rates_bp)
    app.register_blueprint(billing_bp)
    app.register_blueprint(urd_bp)
    app.register_blueprint(invoices_bp)
    app.register_blueprint(customers_bp)
    app.register_blueprint(inventory_bp)
    app.register_blueprint(tags_bp)
    app.register_blueprint(payments_bp)
    app.register_blueprint(reports_bp)
    app.register_blueprint(backup_bp)
    app.register_blueprint(settings_bp)

    return app


app = create_app()


if __name__ == "__main__":
    if sys.stdout is None or sys.stderr is None:
        try:
            LOGS_DIR.mkdir(parents=True, exist_ok=True)
            _stream = open(LOGS_DIR / "server_stdio.log", "a", encoding="utf-8", errors="replace", buffering=1)
        except OSError:
            _stream = open(os.devnull, "w", encoding="utf-8")
        if sys.stdout is None:
            sys.stdout = _stream
        if sys.stderr is None:
            sys.stderr = _stream
    try:
        app.run(host=HOST, port=PORT, debug=False, use_reloader=False)
    except Exception:
        app.logger.critical("Fatal server startup error:\n%s", traceback.format_exc())
        raise
