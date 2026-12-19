"""New Bill (POS/Billing) screen and live calculation/save API routes."""

from __future__ import annotations

import json
import secrets

from flask import Blueprint, jsonify, render_template, request

from config import PAYMENT_METHODS
from database import get_all_categories, get_conn, get_settings, today_iso
from services.calculations import calculate_invoice
from services.invoice_service import generate_invoice_number, get_invoice_full, save_invoice
from services.rate_service import get_all_purities, get_latest_rates_map, is_rate_outdated
from services.security import login_required

billing_bp = Blueprint("billing", __name__)


@billing_bp.route("/billing", methods=["GET"])
@login_required
def index():
    draft_id = request.args.get("draft_id", type=int)
    preselect_customer_id = request.args.get("customer_id", type=int)
    with get_conn() as conn:
        settings = get_settings(conn)
        categories = get_all_categories(conn)
        purities = get_all_purities(conn)
        rates_map = get_latest_rates_map(conn)
        outdated, last_rate_at, outdated_msg = is_rate_outdated(conn)
        next_inv_no, _, _ = generate_invoice_number(conn, today_iso(), is_draft=False)

        draft_data = None
        if draft_id:
            inv = get_invoice_full(conn, draft_id)
            if inv and inv["status"] == "draft":
                draft_data = inv

        preselect_customer = None
        if not draft_data and preselect_customer_id:
            crow = conn.execute(
                "SELECT id, customer_code, full_name, mobile, address, gstin, pan FROM customers WHERE id = ?",
                (preselect_customer_id,),
            ).fetchone()
            if crow:
                preselect_customer = dict(crow)

        drafts = [
            dict(r)
            for r in conn.execute(
                """
                SELECT id, invoice_number, invoice_date, customer_name, final_payable_paise, updated_at
                FROM invoices WHERE status = 'draft' ORDER BY updated_at DESC LIMIT 20
                """
            ).fetchall()
        ]

    billing_config = {
        "today": today_iso(),
        "next_invoice_number": next_inv_no,
        "client_token": secrets.token_urlsafe(18),
        "rates_map": rates_map,
        "categories": categories,
        "purities": [{"metal": m, "purity": p, "bps": b} for m, p, b in purities],
        "payment_methods": PAYMENT_METHODS,
        "defaults": {
            "tax_mode": settings.get("default_tax_mode", "intra"),
            "cgst_percent": int(settings.get("default_cgst_bps", "150")) / 100.0,
            "sgst_percent": int(settings.get("default_sgst_bps", "150")) / 100.0,
            "igst_percent": int(settings.get("default_igst_bps", "300")) / 100.0,
            "making_type": settings.get("default_making_type", "per_gram"),
            "wastage_percent": int(settings.get("default_wastage_bps", "0")) / 100.0,
            "round_off_mode": settings.get("round_off_mode", "nearest") if settings.get("round_off_enabled", "1") == "1" else "none",
            "weight_decimals": int(settings.get("weight_decimals", "3") or 3),
            "currency_symbol": settings.get("currency_symbol", "₹"),
            "hsn_gold": settings.get("default_hsn_gold", "7113"),
            "hsn_silver": settings.get("default_hsn_silver", "7114"),
        },
        "draft": draft_data,
        "preselect_customer": preselect_customer,
    }

    return render_template(
        "billing.html",
        billing_config=billing_config,
        billing_config_json=json.dumps(billing_config),
        rate_outdated=outdated,
        outdated_msg=outdated_msg,
        last_rate_at=last_rate_at,
        drafts=drafts,
        categories=categories,
        purities=purities,
        payment_methods=PAYMENT_METHODS,
    )


@billing_bp.route("/api/billing/calculate", methods=["POST"])
@login_required
def api_calculate():
    payload = request.get_json(silent=True) or {}
    try:
        items_raw = payload.get("items") or []
        exchanges_raw = payload.get("exchanges") or []
        payments_raw = payload.get("payments") or []
        from services.formatting import rupees_to_paise
        total_paid = sum(rupees_to_paise(p.get("amount", 0)) for p in payments_raw if str(p.get("amount", "")).strip() != "")
        with get_conn() as conn:
            settings = get_settings(conn)
            from services.formatting import percent_to_bps
            cgst_bps = percent_to_bps(payload["cgst_percent"]) if payload.get("cgst_percent") not in (None, "") else int(settings.get("default_cgst_bps", "150"))
            sgst_bps = percent_to_bps(payload["sgst_percent"]) if payload.get("sgst_percent") not in (None, "") else int(settings.get("default_sgst_bps", "150"))
            igst_bps = percent_to_bps(payload["igst_percent"]) if payload.get("igst_percent") not in (None, "") else int(settings.get("default_igst_bps", "300"))
        round_mode = payload.get("round_off_mode", "nearest")
        calc = calculate_invoice(
            items_raw,
            exchanges_raw,
            bill_discount_type=payload.get("bill_discount_type", "fixed"),
            bill_discount_value=payload.get("bill_discount_value", 0),
            tax_mode=payload.get("tax_mode", "intra"),
            cgst_bps=cgst_bps,
            sgst_bps=sgst_bps,
            igst_bps=igst_bps,
            round_off_mode=round_mode,
            total_payment_paise=total_paid,
        )
        return jsonify({"ok": True, "calculation": calc})
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@billing_bp.route("/api/billing/save", methods=["POST"])
@login_required
def api_save():
    payload = request.get_json(silent=True) or {}
    try:
        with get_conn() as conn:
            result = save_invoice(conn, payload)
        return jsonify({"ok": True, **result})
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"ok": False, "error": f"Could not save invoice: {exc}"}), 500


@billing_bp.route("/api/billing/drafts/<int:draft_id>/delete", methods=["POST"])
@login_required
def delete_draft(draft_id: int):
    with get_conn() as conn:
        inv = conn.execute("SELECT status FROM invoices WHERE id = ?", (draft_id,)).fetchone()
        if not inv or inv["status"] != "draft":
            return jsonify({"ok": False, "error": "Only draft invoices can be discarded."}), 400
        conn.execute("DELETE FROM invoices WHERE id = ? AND status = 'draft'", (draft_id,))
    return jsonify({"ok": True})
