"""URD Purchase (Unregistered Dealer / Old Gold & Silver Cash/Bank Purchase) routes."""

from __future__ import annotations

import json
import sqlite3

from flask import Blueprint, flash, redirect, render_template, request, url_for

from config import PAYMENT_METHODS
from database import get_conn, get_settings, log_audit, now_iso, today_iso
from services.calculations import calculate_exchange_item
from services.formatting import amount_in_words_inr, get_financial_year
from services.rate_service import get_latest_rates_map
from services.security import admin_required, login_required

urd_bp = Blueprint("urd", __name__)


def _generate_urd_number(conn: sqlite3.Connection, purchase_date: str) -> tuple[str, str, int]:
    fy = get_financial_year(purchase_date)
    row = conn.execute(
        "SELECT MAX(seq_number) AS max_seq FROM urd_purchases WHERE financial_year = ?",
        (fy,),
    ).fetchone()
    seq = (int(row["max_seq"]) if row and row["max_seq"] else 0) + 1
    number = f"URD/{fy}/{seq:04d}"
    while conn.execute("SELECT 1 FROM urd_purchases WHERE purchase_number = ?", (number,)).fetchone():
        seq += 1
        number = f"URD/{fy}/{seq:04d}"
    return number, fy, seq


@urd_bp.route("/urd", methods=["GET"])
@login_required
def index():
    q = request.args.get("q", "").strip()
    metal_filter = request.args.get("metal", "").strip()
    status_filter = request.args.get("status", "").strip()

    where = ["1=1"]
    params: list[str] = []
    if q:
        like = f"%{q}%"
        where.append("(purchase_number LIKE ? OR seller_name LIKE ? OR seller_mobile LIKE ? OR description LIKE ?)")
        params.extend([like, like, like, like])
    if metal_filter in ("Gold", "Silver", "Other"):
        where.append("metal_type = ?")
        params.append(metal_filter)
    if status_filter in ("completed", "cancelled"):
        where.append("status = ?")
        params.append(status_filter)

    with get_conn() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                f"SELECT * FROM urd_purchases WHERE {' AND '.join(where)} ORDER BY purchase_date DESC, id DESC LIMIT 200",
                params,
            ).fetchall()
        ]
        summary_row = conn.execute(
            """
            SELECT
                COUNT(*) AS cnt,
                COALESCE(SUM(CASE WHEN metal_type = 'Gold' THEN fine_weight_mg ELSE 0 END), 0) AS gold_fine_mg,
                COALESCE(SUM(CASE WHEN metal_type = 'Silver' THEN fine_weight_mg ELSE 0 END), 0) AS silver_fine_mg,
                COALESCE(SUM(final_payout_paise), 0) AS total_payout_paise
            FROM urd_purchases
            WHERE status = 'completed'
            """
        ).fetchone()
        rates_map = get_latest_rates_map(conn)

    default_gold_rate = round((rates_map.get("Gold|24K") or 0) / 100.0, 2)
    default_silver_rate = round((rates_map.get("Silver|999") or 0) / 100.0, 2)

    return render_template(
        "urd.html",
        purchases=rows,
        summary=dict(summary_row) if summary_row else {"cnt": 0, "gold_fine_mg": 0, "silver_fine_mg": 0, "total_payout_paise": 0},
        rates_json=json.dumps({"Gold": default_gold_rate, "Silver": default_silver_rate}),
        default_gold_rate=default_gold_rate,
        payment_methods=PAYMENT_METHODS,
        today=today_iso(),
        filters={"q": q, "metal": metal_filter, "status": status_filter},
    )


@urd_bp.route("/urd/save", methods=["POST"])
@login_required
def save():
    seller_name = request.form.get("seller_name", "").strip()
    if not seller_name:
        flash("Seller / customer name is required.", "error")
        return redirect(url_for("urd.index"))

    purchase_date = (request.form.get("purchase_date") or today_iso())[:10]
    customer_id_raw = request.form.get("customer_id", "").strip()
    customer_id = int(customer_id_raw) if customer_id_raw.isdigit() else None
    seller_mobile = request.form.get("seller_mobile", "").strip()
    seller_address = request.form.get("seller_address", "").strip()
    seller_id_proof = request.form.get("seller_id_proof", "").strip().upper()
    payment_method = request.form.get("payment_method", "Cash").strip() or "Cash"
    reference_no = request.form.get("reference_no", "").strip()
    notes = request.form.get("notes", "").strip()

    manual_raw = request.form.get("override_value", "").strip()
    override_reason = request.form.get("override_reason", "").strip()

    raw_calc = {
        "metal_type": request.form.get("metal_type", "Gold").strip(),
        "description": request.form.get("description", "").strip(),
        "gross_weight": request.form.get("gross_weight", 0),
        "deduction_weight": request.form.get("deduction_weight", 0),
        "tested_purity": request.form.get("tested_purity", 0),
        "base_rate": request.form.get("base_rate", 0),
        "deduction_percent": request.form.get("deduction_percent", 0),
        "additional_deduction": request.form.get("additional_deduction", 0),
        "manual_value": manual_raw if manual_raw != "" else None,
        "override_reason": override_reason,
    }

    try:
        calc = calculate_exchange_item(raw_calc)
        if calc["final_value_paise"] <= 0:
            raise ValueError("Final payout amount must be greater than ₹0.00.")

        now = now_iso()
        with get_conn() as conn:
            number, fy, seq = _generate_urd_number(conn, purchase_date)
            cur = conn.execute(
                """
                INSERT INTO urd_purchases (
                    purchase_number, financial_year, seq_number, purchase_date,
                    customer_id, seller_name, seller_mobile, seller_address, seller_id_proof,
                    metal_type, description, gross_weight_mg, deduction_weight_mg, net_weight_mg,
                    tested_purity_bps, fine_weight_mg, base_rate_paise_per_gram,
                    deduction_bps, deduction_percent_paise, additional_deduction_paise,
                    calculated_value_paise, final_payout_paise, is_manual_override, override_reason,
                    payment_method, reference_no, notes, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'completed', ?, ?)
                """,
                (
                    number, fy, seq, purchase_date,
                    customer_id, seller_name, seller_mobile, seller_address, seller_id_proof,
                    calc["metal_type"], calc["description"], calc["gross_weight_mg"],
                    calc["deduction_weight_mg"], calc["net_weight_mg"], calc["tested_purity_bps"],
                    calc["fine_weight_mg"], calc["base_rate_paise_per_gram"], calc["deduction_bps"],
                    calc["deduction_percent_paise"], calc["additional_deduction_paise"],
                    calc["calculated_value_paise"], calc["final_value_paise"],
                    calc["is_manual_override"], calc["override_reason"],
                    payment_method, reference_no, notes, now, now,
                ),
            )
            log_audit(conn, "create_urd", "urd_purchase", cur.lastrowid, f"Recorded {number} for {seller_name}")
        flash(f"URD Purchase {number} saved successfully.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("urd.index"))


@urd_bp.route("/urd/<int:purchase_id>/print", methods=["GET"])
@login_required
def print_voucher(purchase_id: int):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM urd_purchases WHERE id = ?", (purchase_id,)).fetchone()
        if not row:
            flash("URD purchase voucher not found.", "error")
            return redirect(url_for("urd.index"))
        shop = get_settings(conn)
    purchase = dict(row)
    return render_template(
        "urd_print.html",
        purchase=purchase,
        shop=shop,
        amount_words=amount_in_words_inr(int(purchase["final_payout_paise"])),
    )


@urd_bp.route("/urd/<int:purchase_id>/cancel", methods=["POST"])
@admin_required
def cancel(purchase_id: int):
    reason = request.form.get("reason", "").strip()
    if not reason:
        flash("Cancellation reason is required.", "error")
        return redirect(url_for("urd.index"))
    now = now_iso()
    with get_conn() as conn:
        row = conn.execute("SELECT purchase_number, status FROM urd_purchases WHERE id = ?", (purchase_id,)).fetchone()
        if not row:
            flash("URD purchase not found.", "error")
            return redirect(url_for("urd.index"))
        if row["status"] == "cancelled":
            flash("This URD purchase is already cancelled.", "warning")
            return redirect(url_for("urd.index"))
        conn.execute(
            "UPDATE urd_purchases SET status = 'cancelled', cancel_reason = ?, cancelled_at = ?, updated_at = ? WHERE id = ?",
            (reason, now, now, purchase_id),
        )
        log_audit(conn, "cancel_urd", "urd_purchase", purchase_id, f"Cancelled {row['purchase_number']}: {reason}")
    flash(f"URD Purchase {row['purchase_number']} cancelled.", "success")
    return redirect(url_for("urd.index"))
