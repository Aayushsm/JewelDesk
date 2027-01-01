"""New Bill (POS/Billing) screen and live calculation/save API routes."""

from __future__ import annotations

import json
import secrets

from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for

from config import PAYMENT_METHODS
from database import get_all_categories, get_conn, get_settings, log_audit, now_iso, today_iso
from services.calculations import calculate_invoice
from services.formatting import grams_to_mg, percent_to_bps, rupees_to_paise
from services.inventory_service import adjust_stock_for_sale, generate_tag_number
from services.invoice_service import generate_invoice_number, get_invoice_full, save_invoice
from services.rate_service import get_all_purities, get_latest_rates_map, is_rate_outdated
from services.security import is_admin, login_required

billing_bp = Blueprint("billing", __name__)


@billing_bp.route("/billing", methods=["GET"])
@login_required
def index():
    draft_id = request.args.get("draft_id", type=int)
    edit_invoice_id = request.args.get("edit_invoice_id", type=int)
    preselect_customer_id = request.args.get("customer_id", type=int)
    if edit_invoice_id and not is_admin():
        flash("Admin access is required to edit a saved invoice.", "warning")
        return redirect(url_for("invoices.index"))
    with get_conn() as conn:
        settings = get_settings(conn)
        categories = get_all_categories(conn)
        purities = get_all_purities(conn)
        rates_map = get_latest_rates_map(conn)
        outdated, last_rate_at, outdated_msg = is_rate_outdated(conn)
        next_inv_no, _, _ = generate_invoice_number(conn, today_iso(), is_draft=False)

        draft_data = None
        editing_finalized = False
        if edit_invoice_id:
            inv = get_invoice_full(conn, edit_invoice_id)
            if not inv or inv["status"] != "finalized":
                flash("Only finalized invoices can be edited here.", "error")
                return redirect(url_for("invoices.index"))
            draft_data = inv
            editing_finalized = True
            next_inv_no = inv["invoice_number"]
        elif draft_id:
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

        pending_stock = [
            dict(r)
            for r in conn.execute(
                """
                SELECT * FROM pending_stock_items
                WHERE status = 'pending'
                ORDER BY id DESC LIMIT 100
                """
            ).fetchall()
        ]

        available_stock = [
            dict(r)
            for r in conn.execute(
                """
                SELECT id, tag_number, product_name, category, metal_type, purity,
                       gross_weight_mg, net_weight_mg, available_quantity, huid
                FROM inventory_items
                WHERE status = 'available' AND available_quantity > 0
                ORDER BY tag_number ASC LIMIT 300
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
        "editing_finalized": editing_finalized,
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
        pending_stock=pending_stock,
        available_stock=available_stock,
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
            result = save_invoice(conn, payload, allow_edit_finalized=is_admin())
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


@billing_bp.route("/api/billing/pending-stock/<int:pending_id>/add", methods=["POST"])
@login_required
def pending_stock_add(pending_id: int):
    """Create a sold inventory item from a 'sold but not yet in stock' record and resolve it."""
    import sqlite3

    data = request.get_json(silent=True) or {}
    tag_number = str(data.get("tag_number") or "").strip().upper()

    try:
        with get_conn() as conn:
            rec = conn.execute("SELECT * FROM pending_stock_items WHERE id = ?", (pending_id,)).fetchone()
            if not rec or rec["status"] != "pending":
                return jsonify({"ok": False, "error": "Pending stock record not found or already resolved."}), 404

            product_name = str(data.get("product_name") or rec["product_name"]).strip()
            category = str(data.get("category") or rec["category"]).strip() or "Other"
            if not tag_number:
                tag_number = generate_tag_number(conn, category=category, product_name=product_name)
            metal_type = str(data.get("metal_type") or rec["metal_type"]).strip() or "Gold"
            purity = str(data.get("purity") or rec["purity"]).strip() or "22K"
            gross_mg = grams_to_mg(data.get("gross_weight")) if data.get("gross_weight") not in (None, "") else int(rec["gross_weight_mg"])
            stone_mg = grams_to_mg(data.get("stone_weight")) if data.get("stone_weight") not in (None, "") else int(rec["stone_weight_mg"])
            other_mg = int(rec["other_deduction_mg"])
            net_mg = gross_mg - stone_mg - other_mg
            if net_mg < 0:
                return jsonify({"ok": False, "error": "Net weight cannot be negative."}), 400

            qty = max(1, int(rec["quantity"] or 1))
            hsn_code = str(data.get("hsn_code") or rec["hsn_code"] or "7113").strip()
            huid = str(data.get("huid") or rec["huid"] or "").strip().upper()
            supplier_name = str(data.get("supplier_name") or "").strip()
            purchase_cost_paise = rupees_to_paise(data.get("purchase_cost", 0))
            notes = str(data.get("notes") or f"Added from {rec['invoice_number']} (sold before stock entry)").strip()
            now = now_iso()

            cur = conn.execute(
                """
                INSERT INTO inventory_items (
                    tag_number, product_name, category, metal_type, purity,
                    gross_weight_mg, stone_weight_mg, other_deduction_mg, net_weight_mg,
                    quantity, available_quantity, purchase_cost_paise,
                    default_making_type, default_making_value_paise,
                    default_wastage_bps, default_stone_charge_paise,
                    hsn_code, huid, supplier_name, status, notes, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, 'sold', ?, ?, ?)
                """,
                (
                    tag_number, product_name, category, metal_type, purity,
                    gross_mg, stone_mg, other_mg, net_mg, qty, purchase_cost_paise,
                    rec["making_charge_type"], int(rec["making_charge_input"] or 0),
                    int(rec["wastage_bps"] or 0), int(rec["stone_charge_paise"] or 0),
                    hsn_code, huid, supplier_name, notes, now, now,
                ),
            )
            inv_item_id = cur.lastrowid

            conn.execute(
                """
                INSERT INTO stock_movements (inventory_item_id, movement_type, quantity_change, weight_change_mg, invoice_id, reason, created_at)
                VALUES (?, 'in', ?, ?, ?, ?, ?)
                """,
                (inv_item_id, qty, net_mg, rec["invoice_id"], f"Added retroactively for {rec['invoice_number']}", now),
            )
            conn.execute(
                """
                INSERT INTO stock_movements (inventory_item_id, movement_type, quantity_change, weight_change_mg, invoice_id, reason, created_at)
                VALUES (?, 'sale', ?, ?, ?, ?, ?)
                """,
                (inv_item_id, -qty, -net_mg, rec["invoice_id"], f"Sold on invoice {rec['invoice_number']}", now),
            )
            if rec["invoice_item_id"]:
                conn.execute(
                    "UPDATE invoice_items SET inventory_item_id = ?, stock_mode = 'linked', product_code = CASE WHEN product_code = '' THEN ? ELSE product_code END WHERE id = ?",
                    (inv_item_id, tag_number, rec["invoice_item_id"]),
                )
            conn.execute(
                """
                UPDATE pending_stock_items
                SET status = 'added', resolved_inventory_item_id = ?, resolution_note = ?, resolved_at = ?
                WHERE id = ?
                """,
                (inv_item_id, f"Added as tag {tag_number}", now, pending_id),
            )
            log_audit(conn, "resolve_pending_stock_add", "pending_stock", pending_id, f"Added tag {tag_number} for {rec['invoice_number']}")
        return jsonify({"ok": True, "tag_number": tag_number, "inventory_item_id": inv_item_id})
    except sqlite3.IntegrityError:
        return jsonify({"ok": False, "error": f"Tag number '{tag_number}' already exists. Use a unique tag number."}), 400
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@billing_bp.route("/api/billing/pending-stock/<int:pending_id>/match", methods=["POST"])
@login_required
def pending_stock_match(pending_id: int):
    """Match a pending sold record to an existing available inventory item and deduct stock."""
    data = request.get_json(silent=True) or {}
    inventory_item_id = data.get("inventory_item_id")
    if not inventory_item_id:
        return jsonify({"ok": False, "error": "Please select a stock item to match."}), 400
    try:
        inv_item_id = int(inventory_item_id)
        with get_conn() as conn:
            rec = conn.execute("SELECT * FROM pending_stock_items WHERE id = ?", (pending_id,)).fetchone()
            if not rec or rec["status"] != "pending":
                return jsonify({"ok": False, "error": "Pending stock record not found or already resolved."}), 404
            stock_row = conn.execute("SELECT id, tag_number FROM inventory_items WHERE id = ?", (inv_item_id,)).fetchone()
            if not stock_row:
                return jsonify({"ok": False, "error": "Selected inventory item not found."}), 404

            adjust_stock_for_sale(
                conn,
                inv_item_id,
                int(rec["quantity"] or 1),
                int(rec["net_weight_mg"] or 0),
                int(rec["invoice_id"]),
                rec["invoice_number"],
            )
            if rec["invoice_item_id"]:
                conn.execute(
                    "UPDATE invoice_items SET inventory_item_id = ?, stock_mode = 'linked', product_code = ? WHERE id = ?",
                    (inv_item_id, stock_row["tag_number"], rec["invoice_item_id"]),
                )
            conn.execute(
                """
                UPDATE pending_stock_items
                SET status = 'matched', resolved_inventory_item_id = ?, resolution_note = ?, resolved_at = ?
                WHERE id = ?
                """,
                (inv_item_id, f"Matched to tag {stock_row['tag_number']}", now_iso(), pending_id),
            )
            log_audit(conn, "resolve_pending_stock_match", "pending_stock", pending_id, f"Matched {stock_row['tag_number']} to {rec['invoice_number']}")
        return jsonify({"ok": True, "tag_number": stock_row["tag_number"]})
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@billing_bp.route("/api/billing/pending-stock/<int:pending_id>/dismiss", methods=["POST"])
@login_required
def pending_stock_dismiss(pending_id: int):
    """Mark a pending sold record as having no stock effect."""
    with get_conn() as conn:
        rec = conn.execute("SELECT * FROM pending_stock_items WHERE id = ?", (pending_id,)).fetchone()
        if not rec or rec["status"] != "pending":
            return jsonify({"ok": False, "error": "Pending stock record not found or already resolved."}), 404
        conn.execute(
            """
            UPDATE pending_stock_items
            SET status = 'dismissed', resolution_note = 'No stock effect', resolved_at = ?
            WHERE id = ?
            """,
            (now_iso(), pending_id),
        )
        if rec["invoice_item_id"]:
            conn.execute(
                "UPDATE invoice_items SET stock_mode = 'none' WHERE id = ?",
                (rec["invoice_item_id"],),
            )
        log_audit(conn, "resolve_pending_stock_dismiss", "pending_stock", pending_id, f"No stock effect for {rec['invoice_number']}")
    return jsonify({"ok": True})
