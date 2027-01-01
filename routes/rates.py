"""Daily Gold & Silver Metal Rates routes."""

from __future__ import annotations

import json

from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for

from database import get_conn, get_setting, log_audit, set_setting, today_iso
from services.formatting import percent_to_bps
from services.rate_service import get_all_purities, get_latest_rates, is_rate_outdated, save_rate
from services.security import admin_required, login_required

rates_bp = Blueprint("rates", __name__)


@rates_bp.route("/rates", methods=["GET"])
@login_required
def index():
    metal_filter = request.args.get("metal", "").strip()
    with get_conn() as conn:
        latest = get_latest_rates(conn)
        purities = get_all_purities(conn)
        outdated, last_at, outdated_msg = is_rate_outdated(conn)
        if metal_filter in ("Gold", "Silver", "Other"):
            history = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM metal_rates WHERE metal_type = ? ORDER BY id DESC LIMIT 100",
                    (metal_filter,),
                ).fetchall()
            ]
        else:
            history = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM metal_rates ORDER BY id DESC LIMIT 100"
                ).fetchall()
            ]
    return render_template(
        "rates.html",
        latest_rates=latest,
        purities=purities,
        history=history,
        metal_filter=metal_filter,
        rate_outdated=outdated,
        last_rate_at=last_at,
        outdated_msg=outdated_msg,
        today=today_iso(),
    )


@rates_bp.route("/rates/save", methods=["POST"])
@admin_required
def save():
    metal_type = request.form.get("metal_type", "Gold").strip()
    purity = request.form.get("purity", "").strip()
    entered_rate = request.form.get("rate", "").strip()
    unit = request.form.get("unit", "per_gram").strip()
    eff_date = request.form.get("effective_date", today_iso()).strip()
    notes = request.form.get("notes", "").strip()
    derive_lower = request.form.get("derive_lower") == "1"

    try:
        with get_conn() as conn:
            res = save_rate(
                conn,
                metal_type=metal_type,
                purity=purity,
                entered_rate_rupees=entered_rate,
                entered_unit=unit,
                effective_date=eff_date,
                notes=notes,
                derive_lower=derive_lower,
            )
            log_audit(conn, "save_rate", "metal_rate", res["id"], f"{metal_type} {purity} saved")
        msg = f"Saved {metal_type} {purity} rate."
        if res["derived_count"]:
            msg += f" Also derived {res['derived_count']} purity rates from it."
        flash(msg, "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("rates.index"))


@rates_bp.route("/rates/quick-batch", methods=["POST"])
@admin_required
def quick_batch():
    eff_date = request.form.get("effective_date", today_iso()).strip()
    notes = request.form.get("notes", "Daily rate update").strip()
    saved = 0
    try:
        with get_conn() as conn:
            purities = get_all_purities(conn)
            for metal, purity, bps in purities:
                key = f"rate__{metal}__{purity}"
                unit_key = f"unit__{metal}__{purity}"
                val = request.form.get(key, "").strip()
                if val != "":
                    unit = request.form.get(unit_key, "per_gram").strip()
                    save_rate(
                        conn,
                        metal_type=metal,
                        purity=purity,
                        purity_bps=bps,
                        entered_rate_rupees=val,
                        entered_unit=unit,
                        effective_date=eff_date,
                        notes=notes,
                        derive_lower=False,
                    )
                    saved += 1
            if saved:
                log_audit(conn, "batch_rate_update", "metal_rate", "", f"Updated {saved} rates")
        if saved:
            flash(f"Updated {saved} metal rate(s) successfully.", "success")
        else:
            flash("Enter at least one rate before saving.", "warning")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("rates.index"))


@rates_bp.route("/rates/custom-purity", methods=["POST"])
@admin_required
def add_custom_purity():
    metal_type = request.form.get("metal_type", "Gold").strip()
    purity = request.form.get("purity_name", "").strip()
    purity_percent = request.form.get("purity_percent", "0").strip()
    if metal_type not in ("Gold", "Silver", "Other") or not purity:
        flash("Please provide a valid metal type and purity name.", "error")
        return redirect(url_for("rates.index"))
    try:
        bps = percent_to_bps(purity_percent)
        with get_conn() as conn:
            raw = get_setting(conn, "custom_purities", "[]")
            try:
                custom = json.loads(raw) if raw else []
            except json.JSONDecodeError:
                custom = []
            custom.append({"metal_type": metal_type, "purity": purity, "purity_bps": bps})
            set_setting(conn, "custom_purities", json.dumps(custom))
        flash(f"Custom purity '{metal_type} {purity}' added.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("rates.index"))


@rates_bp.route("/api/rates/latest")
@login_required
def api_latest():
    with get_conn() as conn:
        latest = get_latest_rates(conn)
        outdated, last_at, msg = is_rate_outdated(conn)
    return jsonify({"rates": latest, "outdated": outdated, "last_updated": last_at, "message": msg})
