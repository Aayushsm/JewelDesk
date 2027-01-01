"""Atomic invoice creation, numbering, draft handling, cancellation, and snapshotting."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import Any

from database import get_settings, log_audit, now_iso, set_setting, today_iso
from services.calculations import calculate_invoice
from services.formatting import get_financial_year, rupees_to_paise
from services.inventory_service import adjust_stock_for_sale, restore_stock_for_cancellation
from services.payment_service import generate_receipt_number, refresh_invoice_payment_status


def generate_invoice_number(
    conn: sqlite3.Connection, invoice_date: str | None = None, is_draft: bool = False
) -> tuple[str, str, int]:
    """Generate unique financial-year based invoice number, e.g. JD/2026-27/0001."""
    fy = get_financial_year(invoice_date or today_iso())
    if is_draft:
        prefix = f"DRAFT/{fy}/"
        row = conn.execute(
            "SELECT MAX(seq_number) AS max_seq FROM invoices WHERE status = 'draft' AND financial_year = ?",
            (fy,),
        ).fetchone()
        seq = (int(row["max_seq"]) if row and row["max_seq"] else 0) + 1
        number = f"{prefix}{seq:04d}"
        while conn.execute("SELECT 1 FROM invoices WHERE invoice_number = ?", (number,)).fetchone():
            seq += 1
            number = f"{prefix}{seq:04d}"
        return number, fy, seq

    settings = get_settings(conn)
    prefix = (settings.get("invoice_prefix") or "JD").strip().rstrip("/")
    configured_next = max(1, int(settings.get("invoice_next_seq") or "1"))
    configured_fy = settings.get("invoice_next_seq_fy", "")
    row = conn.execute(
        """
        SELECT MAX(seq_number) AS max_seq
        FROM invoices
        WHERE financial_year = ? AND status IN ('finalized', 'cancelled')
        """,
        (fy,),
    ).fetchone()
    db_next = (int(row["max_seq"]) if row and row["max_seq"] else 0) + 1
    if settings.get("invoice_fy_auto", "1") == "1":
        if configured_fy == fy or (not configured_fy and db_next == 1):
            seq = max(configured_next, db_next)
        else:
            seq = db_next
        number = f"{prefix}/{fy}/{seq:04d}"
    else:
        row_all = conn.execute(
            "SELECT MAX(seq_number) AS max_seq FROM invoices WHERE status IN ('finalized', 'cancelled')"
        ).fetchone()
        all_next = (int(row_all["max_seq"]) if row_all and row_all["max_seq"] else 0) + 1
        seq = max(configured_next, all_next)
        number = f"{prefix}/{seq:04d}"

    while conn.execute("SELECT 1 FROM invoices WHERE invoice_number = ?", (number,)).fetchone():
        seq += 1
        number = f"{prefix}/{fy}/{seq:04d}" if settings.get("invoice_fy_auto", "1") == "1" else f"{prefix}/{seq:04d}"
    return number, fy, seq


def build_shop_snapshot(settings: dict[str, str]) -> dict[str, str]:
    keys = [
        "shop_name", "shop_tagline", "shop_address", "shop_city", "shop_state",
        "shop_pincode", "shop_phone", "shop_email", "shop_gstin", "shop_pan",
        "shop_bis_no", "shop_logo", "invoice_terms", "currency_symbol", "weight_decimals",
    ]
    return {k: settings.get(k, "") for k in keys}


def _generate_customer_code(conn: sqlite3.Connection) -> str:
    row = conn.execute("SELECT MAX(id) AS max_id FROM customers").fetchone()
    seq = (int(row["max_id"]) if row and row["max_id"] else 0) + 1
    code = f"CUST-{seq:04d}"
    while conn.execute("SELECT 1 FROM customers WHERE customer_code = ?", (code,)).fetchone():
        seq += 1
        code = f"CUST-{seq:04d}"
    return code


def save_invoice(
    conn: sqlite3.Connection,
    payload: dict[str, Any],
    *,
    allow_edit_finalized: bool = False,
) -> dict[str, Any]:
    """Create, finalize, or edit an invoice atomically within the caller's SQLite transaction.

    Validates all calculations independently on the server, updates inventory, records
    split payments, and persists permanent snapshots for finalized invoices.
    """
    edit_invoice_id = payload.get("edit_invoice_id")
    if edit_invoice_id in ("", None, 0, "0"):
        edit_invoice_id = None
    else:
        edit_invoice_id = int(edit_invoice_id)

    client_token = str(payload.get("client_token") or "").strip() or None
    if client_token and not edit_invoice_id:
        existing = conn.execute(
            "SELECT id, invoice_number, status FROM invoices WHERE client_token = ?",
            (client_token,),
        ).fetchone()
        if existing:
            return {
                "id": existing["id"],
                "invoice_number": existing["invoice_number"],
                "status": existing["status"],
                "duplicate": True,
            }

    target_status = "finalized" if edit_invoice_id else ("draft" if payload.get("action") == "draft" else "finalized")
    draft_id = payload.get("draft_id")
    if draft_id in ("", None, 0, "0"):
        draft_id = None
    else:
        draft_id = int(draft_id)

    items_raw = payload.get("items") or []
    exchanges_raw = payload.get("exchanges") or []
    if not items_raw and target_status == "finalized":
        raise ValueError("Please add at least one jewellery item before saving the invoice.")

    invoice_date = str(payload.get("invoice_date") or today_iso())[:10]
    try:
        datetime.strptime(invoice_date, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError("Invalid invoice date.") from exc

    settings = get_settings(conn)
    tax_mode = str(payload.get("tax_mode") or settings.get("default_tax_mode", "intra")).strip()
    if tax_mode not in ("intra", "inter", "exempt"):
        tax_mode = "intra"

    # Allow custom tax rates passed from billing screen; otherwise fall back to settings.
    def _bps_from_percent(val, default_bps_str):
        if val in (None, ""):
            return int(default_bps_str or 0)
        from services.formatting import percent_to_bps
        return percent_to_bps(val)

    cgst_bps = _bps_from_percent(payload.get("cgst_percent"), settings.get("default_cgst_bps", "150"))
    sgst_bps = _bps_from_percent(payload.get("sgst_percent"), settings.get("default_sgst_bps", "150"))
    igst_bps = _bps_from_percent(payload.get("igst_percent"), settings.get("default_igst_bps", "300"))

    round_off_mode = str(payload.get("round_off_mode") or settings.get("round_off_mode", "nearest")).strip()
    if settings.get("round_off_enabled", "1") != "1":
        round_off_mode = "none"

    payments_raw = payload.get("payments") or []
    clean_payments = []
    total_payment_paise = 0
    for p in payments_raw:
        amt_val = p.get("amount", 0)
        amt_paise = rupees_to_paise(amt_val)
        if amt_paise > 0:
            method = str(p.get("method") or "Cash").strip()
            ref = str(p.get("reference_no") or "").strip()
            clean_payments.append({"method": method, "amount_paise": amt_paise, "reference_no": ref})
            total_payment_paise += amt_paise

    calc = calculate_invoice(
        items_raw,
        exchanges_raw,
        bill_discount_type=str(payload.get("bill_discount_type") or "fixed"),
        bill_discount_value=payload.get("bill_discount_value") or 0,
        tax_mode=tax_mode,
        cgst_bps=cgst_bps,
        sgst_bps=sgst_bps,
        igst_bps=igst_bps,
        round_off_mode=round_off_mode,
        total_payment_paise=total_payment_paise,
    )

    # Customer resolution
    customer_id = payload.get("customer_id")
    if customer_id in ("", None, 0, "0"):
        customer_id = None
    else:
        customer_id = int(customer_id)

    is_walk_in = 1 if payload.get("is_walk_in") else 0
    customer_name = str(payload.get("customer_name") or "").strip()
    customer_mobile = str(payload.get("customer_mobile") or "").strip()
    customer_address = str(payload.get("customer_address") or "").strip()
    customer_gstin = str(payload.get("customer_gstin") or "").strip().upper()
    customer_pan = str(payload.get("customer_pan") or "").strip().upper()

    if is_walk_in and not customer_name:
        customer_name = "Walk-in Customer"
    if not customer_name:
        if target_status == "draft":
            customer_name = "Draft Customer"
        else:
            raise ValueError("Customer name is required (or mark as Walk-in Customer).")

    if payload.get("create_customer") and not customer_id and not is_walk_in:
        code = _generate_customer_code(conn)
        now = now_iso()
        cur = conn.execute(
            """
            INSERT INTO customers (customer_code, full_name, mobile, address, gstin, pan, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (code, customer_name, customer_mobile, customer_address, customer_gstin, customer_pan, now, now),
        )
        customer_id = cur.lastrowid

    shop_snapshot = build_shop_snapshot(settings)
    calc_snapshot = {
        "tax_mode": calc["tax_mode"],
        "cgst_bps": calc["cgst_bps"],
        "sgst_bps": calc["sgst_bps"],
        "igst_bps": calc["igst_bps"],
        "round_off_mode": round_off_mode,
        "exchange_excess_paise": calc["exchange_excess_paise"],
        "exchange_tax_treatment": "separate_from_taxable_value",
        "saved_at": now_iso(),
    }

    notes = str(payload.get("notes") or "").strip()
    now = now_iso()

    # Reuse existing row when editing a saved finalized invoice OR updating/finalizing a draft.
    is_editing_finalized = False
    if edit_invoice_id:
        if not allow_edit_finalized:
            raise ValueError("Admin access is required to edit a saved invoice.")
        existing_inv = conn.execute("SELECT * FROM invoices WHERE id = ?", (edit_invoice_id,)).fetchone()
        if not existing_inv:
            raise ValueError("Invoice not found.")
        if existing_inv["status"] == "cancelled":
            raise ValueError("Cancelled invoices cannot be edited.")
        if existing_inv["status"] != "finalized":
            raise ValueError("Use Resume to edit a draft invoice.")

        is_editing_finalized = True
        inv_number = existing_inv["invoice_number"]
        fy = existing_inv["financial_year"]
        seq = existing_inv["seq_number"]

        # Restore previously deducted inventory tags so updated items re-deduct cleanly.
        prev_linked = conn.execute(
            "SELECT inventory_item_id, quantity, net_weight_mg FROM invoice_items WHERE invoice_id = ? AND inventory_item_id IS NOT NULL",
            (edit_invoice_id,),
        ).fetchall()
        for prev in prev_linked:
            restore_stock_for_cancellation(
                conn,
                int(prev["inventory_item_id"]),
                int(prev["quantity"]),
                int(prev["net_weight_mg"]),
                edit_invoice_id,
                inv_number,
            )

        # Mark old pending stock records superseded; any still marked add_later will be recreated.
        conn.execute(
            """
            UPDATE pending_stock_items
            SET status = 'dismissed', resolution_note = 'Updated during invoice edit', resolved_at = ?
            WHERE invoice_id = ? AND status = 'pending'
            """,
            (now, edit_invoice_id),
        )
        # Reverse prior active payments so the edited payment rows accurately represent collections.
        conn.execute(
            """
            UPDATE payments
            SET is_reversed = 1, reversal_reason = 'Updated during invoice edit', reversed_at = ?
            WHERE invoice_id = ? AND is_reversed = 0
            """,
            (now, edit_invoice_id),
        )
        conn.execute("DELETE FROM invoice_items WHERE invoice_id = ?", (edit_invoice_id,))
        conn.execute("DELETE FROM old_metal_exchanges WHERE invoice_id = ?", (edit_invoice_id,))

        preserved_shop_snapshot = existing_inv["shop_snapshot_json"] or json.dumps(shop_snapshot)
        conn.execute(
            """
            UPDATE invoices SET
                invoice_date = ?, customer_id = ?, customer_name = ?,
                customer_mobile = ?, customer_address = ?, customer_gstin = ?, customer_pan = ?,
                is_walk_in = ?, tax_mode = ?, cgst_bps = ?, sgst_bps = ?, igst_bps = ?,
                total_metal_value_paise = ?, total_wastage_paise = ?, total_making_paise = ?,
                total_stone_paise = ?, total_other_paise = ?, total_item_discount_paise = ?,
                subtotal_paise = ?, bill_discount_type = ?, bill_discount_value = ?,
                bill_discount_paise = ?, taxable_amount_paise = ?, cgst_paise = ?,
                sgst_paise = ?, igst_paise = ?, total_tax_paise = ?, gross_invoice_paise = ?,
                round_off_paise = ?, total_invoice_paise = ?, exchange_credit_paise = ?,
                final_payable_paise = ?, amount_paid_paise = ?, balance_due_paise = ?,
                change_returned_paise = ?, payment_status = ?, notes = ?,
                shop_snapshot_json = ?, calculation_snapshot_json = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                invoice_date, customer_id, customer_name, customer_mobile,
                customer_address, customer_gstin, customer_pan, is_walk_in,
                calc["tax_mode"], calc["cgst_bps"], calc["sgst_bps"], calc["igst_bps"],
                calc["total_metal_value_paise"], calc["total_wastage_paise"], calc["total_making_paise"],
                calc["total_stone_paise"], calc["total_other_paise"], calc["total_item_discount_paise"],
                calc["subtotal_paise"], calc["bill_discount_type"], calc["bill_discount_value"],
                calc["bill_discount_paise"], calc["taxable_amount_paise"], calc["cgst_paise"],
                calc["sgst_paise"], calc["igst_paise"], calc["total_tax_paise"], calc["gross_invoice_paise"],
                calc["round_off_paise"], calc["total_invoice_paise"], calc["exchange_credit_paise"],
                calc["final_payable_paise"], calc["amount_paid_paise"], calc["balance_due_paise"],
                calc["change_returned_paise"], calc["payment_status"], notes,
                preserved_shop_snapshot, json.dumps(calc_snapshot), now, edit_invoice_id,
            ),
        )
        invoice_id = edit_invoice_id
    elif draft_id:
        existing_draft = conn.execute("SELECT * FROM invoices WHERE id = ?", (draft_id,)).fetchone()
        if not existing_draft:
            raise ValueError("Draft invoice not found.")
        if existing_draft["status"] != "draft":
            raise ValueError("Only draft invoices can be edited. Finalized invoices are immutable.")

        if target_status == "draft":
            inv_number = existing_draft["invoice_number"]
            fy = existing_draft["financial_year"]
            seq = existing_draft["seq_number"]
        else:
            inv_number, fy, seq = generate_invoice_number(conn, invoice_date, is_draft=False)

        conn.execute("DELETE FROM invoice_items WHERE invoice_id = ?", (draft_id,))
        conn.execute("DELETE FROM old_metal_exchanges WHERE invoice_id = ?", (draft_id,))
        conn.execute(
            """
            UPDATE invoices SET
                invoice_number = ?, client_token = ?, financial_year = ?, seq_number = ?,
                invoice_date = ?, status = ?, customer_id = ?, customer_name = ?,
                customer_mobile = ?, customer_address = ?, customer_gstin = ?, customer_pan = ?,
                is_walk_in = ?, tax_mode = ?, cgst_bps = ?, sgst_bps = ?, igst_bps = ?,
                total_metal_value_paise = ?, total_wastage_paise = ?, total_making_paise = ?,
                total_stone_paise = ?, total_other_paise = ?, total_item_discount_paise = ?,
                subtotal_paise = ?, bill_discount_type = ?, bill_discount_value = ?,
                bill_discount_paise = ?, taxable_amount_paise = ?, cgst_paise = ?,
                sgst_paise = ?, igst_paise = ?, total_tax_paise = ?, gross_invoice_paise = ?,
                round_off_paise = ?, total_invoice_paise = ?, exchange_credit_paise = ?,
                final_payable_paise = ?, amount_paid_paise = ?, balance_due_paise = ?,
                change_returned_paise = ?, payment_status = ?, notes = ?,
                shop_snapshot_json = ?, calculation_snapshot_json = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                inv_number, client_token, fy, seq, invoice_date, target_status,
                customer_id, customer_name, customer_mobile, customer_address, customer_gstin, customer_pan,
                is_walk_in, calc["tax_mode"], calc["cgst_bps"], calc["sgst_bps"], calc["igst_bps"],
                calc["total_metal_value_paise"], calc["total_wastage_paise"], calc["total_making_paise"],
                calc["total_stone_paise"], calc["total_other_paise"], calc["total_item_discount_paise"],
                calc["subtotal_paise"], calc["bill_discount_type"], calc["bill_discount_value"],
                calc["bill_discount_paise"], calc["taxable_amount_paise"], calc["cgst_paise"],
                calc["sgst_paise"], calc["igst_paise"], calc["total_tax_paise"], calc["gross_invoice_paise"],
                calc["round_off_paise"], calc["total_invoice_paise"], calc["exchange_credit_paise"],
                calc["final_payable_paise"], 0 if target_status == "draft" else calc["amount_paid_paise"],
                calc["final_payable_paise"] if target_status == "draft" else calc["balance_due_paise"],
                0 if target_status == "draft" else calc["change_returned_paise"],
                "unpaid" if target_status == "draft" else calc["payment_status"],
                notes, json.dumps(shop_snapshot), json.dumps(calc_snapshot), now, draft_id,
            ),
        )
        invoice_id = draft_id
    else:
        inv_number, fy, seq = generate_invoice_number(conn, invoice_date, is_draft=(target_status == "draft"))
        cur = conn.execute(
            """
            INSERT INTO invoices (
                invoice_number, client_token, financial_year, seq_number, invoice_date, status,
                customer_id, customer_name, customer_mobile, customer_address, customer_gstin, customer_pan,
                is_walk_in, tax_mode, cgst_bps, sgst_bps, igst_bps,
                total_metal_value_paise, total_wastage_paise, total_making_paise,
                total_stone_paise, total_other_paise, total_item_discount_paise,
                subtotal_paise, bill_discount_type, bill_discount_value,
                bill_discount_paise, taxable_amount_paise, cgst_paise,
                sgst_paise, igst_paise, total_tax_paise, gross_invoice_paise,
                round_off_paise, total_invoice_paise, exchange_credit_paise,
                final_payable_paise, amount_paid_paise, balance_due_paise,
                change_returned_paise, payment_status, notes,
                shop_snapshot_json, calculation_snapshot_json, created_at, updated_at
            ) VALUES (
                ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?,
                ?, ?, ?,
                ?, ?, ?,
                ?, ?, ?,
                ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?,
                ?, ?, ?,
                ?, ?, ?,
                ?, ?, ?, ?
            )
            """,
            (
                inv_number, client_token, fy, seq, invoice_date, target_status,
                customer_id, customer_name, customer_mobile, customer_address, customer_gstin, customer_pan,
                is_walk_in, calc["tax_mode"], calc["cgst_bps"], calc["sgst_bps"], calc["igst_bps"],
                calc["total_metal_value_paise"], calc["total_wastage_paise"], calc["total_making_paise"],
                calc["total_stone_paise"], calc["total_other_paise"], calc["total_item_discount_paise"],
                calc["subtotal_paise"], calc["bill_discount_type"], calc["bill_discount_value"],
                calc["bill_discount_paise"], calc["taxable_amount_paise"], calc["cgst_paise"],
                calc["sgst_paise"], calc["igst_paise"], calc["total_tax_paise"], calc["gross_invoice_paise"],
                calc["round_off_paise"], calc["total_invoice_paise"], calc["exchange_credit_paise"],
                calc["final_payable_paise"], 0 if target_status == "draft" else calc["amount_paid_paise"],
                calc["final_payable_paise"] if target_status == "draft" else calc["balance_due_paise"],
                0 if target_status == "draft" else calc["change_returned_paise"],
                "unpaid" if target_status == "draft" else calc["payment_status"],
                notes, json.dumps(shop_snapshot), json.dumps(calc_snapshot), now, now,
            ),
        )
        invoice_id = cur.lastrowid

    # Save line items
    for idx, item in enumerate(calc["items"]):
        cur_item = conn.execute(
            """
            INSERT INTO invoice_items (
                invoice_id, inventory_item_id, line_order, product_name, product_code,
                category, metal_type, purity, hsn_code, huid, description, quantity,
                weight_entry_mode, gross_weight_mg, stone_weight_mg, other_deduction_mg,
                net_weight_mg, rate_paise_per_gram, metal_value_paise, wastage_bps,
                wastage_weight_mg, wastage_amount_paise, making_charge_type,
                making_charge_input, making_amount_paise, stone_charge_paise,
                other_charge_paise, item_discount_paise, line_total_paise, stock_mode, vendor_code
            ) VALUES (
                ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?,
                ?, ?, ?,
                ?, ?, ?, ?, ?
            )
            """,
            (
                invoice_id, item["inventory_item_id"], idx, item["product_name"], item["product_code"],
                item["category"], item["metal_type"], item["purity"], item["hsn_code"], item["huid"],
                item["description"], item["quantity"], item["weight_entry_mode"], item["gross_weight_mg"],
                item["stone_weight_mg"], item["other_deduction_mg"], item["net_weight_mg"],
                item["rate_paise_per_gram"], item["metal_value_paise"], item["wastage_bps"],
                item["wastage_weight_mg"], item["wastage_amount_paise"], item["making_charge_type"],
                item["making_charge_input"], item["making_amount_paise"], item["stone_charge_paise"],
                item["other_charge_paise"], item["item_discount_paise"], item["line_total_paise"],
                item.get("stock_mode", "none"), item.get("vendor_code", ""),
            ),
        )
        inv_item_id = cur_item.lastrowid
        if target_status == "finalized" and item["inventory_item_id"]:
            adjust_stock_for_sale(
                conn,
                item["inventory_item_id"],
                item["quantity"],
                item["net_weight_mg"],
                invoice_id,
                inv_number,
            )
        elif target_status == "finalized" and not item["inventory_item_id"] and item.get("stock_mode") == "add_later":
            conn.execute(
                """
                INSERT INTO pending_stock_items (
                    invoice_id, invoice_item_id, invoice_number, product_name, product_code,
                    category, metal_type, purity, hsn_code, huid, quantity,
                    gross_weight_mg, stone_weight_mg, other_deduction_mg, net_weight_mg,
                    making_charge_type, making_charge_input, wastage_bps, stone_charge_paise,
                    status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (
                    invoice_id, inv_item_id, inv_number, item["product_name"], item["product_code"],
                    item["category"], item["metal_type"], item["purity"], item["hsn_code"], item["huid"],
                    item["quantity"], item["gross_weight_mg"], item["stone_weight_mg"],
                    item["other_deduction_mg"], item["net_weight_mg"], item["making_charge_type"],
                    item["making_charge_input"], item["wastage_bps"], item["stone_charge_paise"], now,
                ),
            )

    # Save old metal exchange entries
    for idx, ex in enumerate(calc["exchanges"]):
        conn.execute(
            """
            INSERT INTO old_metal_exchanges (
                invoice_id, customer_id, line_order, metal_type, description,
                gross_weight_mg, deduction_weight_mg, net_weight_mg, tested_purity_bps,
                fine_weight_mg, base_rate_paise_per_gram, raw_value_paise,
                deduction_bps, deduction_percent_paise, additional_deduction_paise,
                calculated_value_paise, final_value_paise, is_manual_override,
                override_reason, exchange_date, is_reversed, created_at
            ) VALUES (
                ?, ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?,
                ?, ?, ?,
                ?, ?, ?,
                ?, ?, 0, ?
            )
            """,
            (
                invoice_id, customer_id, idx, ex["metal_type"], ex["description"],
                ex["gross_weight_mg"], ex["deduction_weight_mg"], ex["net_weight_mg"],
                ex["tested_purity_bps"], ex["fine_weight_mg"], ex["base_rate_paise_per_gram"],
                ex["raw_value_paise"], ex["deduction_bps"], ex["deduction_percent_paise"],
                ex["additional_deduction_paise"], ex["calculated_value_paise"], ex["final_value_paise"],
                ex["is_manual_override"], ex["override_reason"], invoice_date, now,
            ),
        )

    # Save split payments (capped to net applied amount so change returned never inflates
    # payment collection reports or customer paid totals) & advance invoice sequence.
    if target_status == "finalized":
        remaining_to_apply = int(calc["final_payable_paise"])
        tendered_total = sum(p["amount_paise"] for p in clean_payments)
        change_to_return = max(0, tendered_total - remaining_to_apply)

        for idx, p in enumerate(clean_payments):
            if remaining_to_apply <= 0:
                break
            applied_amt = min(p["amount_paise"], remaining_to_apply)
            remaining_to_apply -= applied_amt
            receipt_no = generate_receipt_number(conn, invoice_date)
            pay_token = f"{client_token}:p{idx}" if client_token else None
            note_text = f"Received with invoice {inv_number}"
            if applied_amt < p["amount_paise"]:
                tendered_rs = p["amount_paise"] / 100.0
                change_rs = (p["amount_paise"] - applied_amt) / 100.0
                note_text += f" (Tendered ₹{tendered_rs:,.2f}, Change ₹{change_rs:,.2f})"
            conn.execute(
                """
                INSERT INTO payments (
                    receipt_number, client_token, invoice_id, customer_id,
                    payment_date, amount_paise, payment_method, reference_no,
                    notes, is_reversed, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    receipt_no, pay_token, invoice_id, customer_id,
                    invoice_date, applied_amt, p["method"], p["reference_no"],
                    note_text, now,
                ),
            )
        refresh_invoice_payment_status(conn, invoice_id)
        if change_to_return > 0:
            conn.execute(
                "UPDATE invoices SET change_returned_paise = ? WHERE id = ?",
                (change_to_return, invoice_id),
            )
        if is_editing_finalized:
            log_audit(conn, "edit_finalized", "invoice", invoice_id, f"Edited saved invoice {inv_number}")
        else:
            set_setting(conn, "invoice_next_seq", str(seq + 1))
            set_setting(conn, "invoice_next_seq_fy", fy)
            log_audit(conn, "finalize", "invoice", invoice_id, f"Finalized {inv_number}")
    else:
        log_audit(conn, "save_draft", "invoice", invoice_id, f"Saved draft {inv_number}")

    return {
        "id": invoice_id,
        "invoice_number": inv_number,
        "status": target_status,
        "final_payable_paise": calc["final_payable_paise"],
        "total_invoice_paise": calc["total_invoice_paise"],
        "payment_status": "unpaid" if target_status == "draft" else calc["payment_status"],
        "duplicate": False,
    }


def get_invoice_full(conn: sqlite3.Connection, invoice_id: int) -> dict[str, Any] | None:
    inv = conn.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
    if not inv:
        return None
    data = dict(inv)
    data["items"] = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM invoice_items WHERE invoice_id = ? ORDER BY line_order, id",
            (invoice_id,),
        ).fetchall()
    ]
    data["exchanges"] = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM old_metal_exchanges WHERE invoice_id = ? ORDER BY line_order, id",
            (invoice_id,),
        ).fetchall()
    ]
    data["payments"] = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM payments WHERE invoice_id = ? ORDER BY payment_date, id",
            (invoice_id,),
        ).fetchall()
    ]
    try:
        data["shop_snapshot"] = json.loads(data.get("shop_snapshot_json") or "{}")
    except json.JSONDecodeError:
        data["shop_snapshot"] = {}
    try:
        data["calculation_snapshot"] = json.loads(data.get("calculation_snapshot_json") or "{}")
    except json.JSONDecodeError:
        data["calculation_snapshot"] = {}
    return data


def cancel_invoice(conn: sqlite3.Connection, invoice_id: int, reason: str) -> None:
    """Cancel a finalized invoice without deleting it, reversing stock, exchanges, and payments."""
    reason = reason.strip()
    if not reason:
        raise ValueError("A cancellation reason is required.")
    inv = conn.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
    if not inv:
        raise ValueError("Invoice not found.")
    if inv["status"] == "cancelled":
        raise ValueError("Invoice is already cancelled.")
    if inv["status"] == "draft":
        raise ValueError("Draft invoices can be discarded instead of cancelled.")

    now = now_iso()
    items = conn.execute(
        "SELECT inventory_item_id, quantity, net_weight_mg FROM invoice_items WHERE invoice_id = ? AND inventory_item_id IS NOT NULL",
        (invoice_id,),
    ).fetchall()
    for item in items:
        restore_stock_for_cancellation(
            conn,
            int(item["inventory_item_id"]),
            int(item["quantity"]),
            int(item["net_weight_mg"]),
            invoice_id,
            inv["invoice_number"],
        )

    conn.execute(
        "UPDATE old_metal_exchanges SET is_reversed = 1 WHERE invoice_id = ?",
        (invoice_id,),
    )
    conn.execute(
        """
        UPDATE pending_stock_items
        SET status = 'dismissed', resolution_note = ?, resolved_at = ?
        WHERE invoice_id = ? AND status = 'pending'
        """,
        (f"Invoice cancelled: {reason}", now, invoice_id),
    )
    conn.execute(
        """
        UPDATE payments
        SET is_reversed = 1, reversal_reason = ?, reversed_at = ?
        WHERE invoice_id = ? AND is_reversed = 0
        """,
        (f"Invoice cancelled: {reason}", now, invoice_id),
    )
    conn.execute(
        """
        UPDATE invoices
        SET status = 'cancelled', payment_status = 'cancelled', balance_due_paise = 0,
            cancel_reason = ?, cancelled_at = ?, updated_at = ?
        WHERE id = ?
        """,
        (reason, now, now, invoice_id),
    )
    log_audit(conn, "cancel", "invoice", invoice_id, f"Cancelled {inv['invoice_number']}: {reason}")


def duplicate_invoice_as_draft(conn: sqlite3.Connection, invoice_id: int) -> dict[str, Any]:
    """Create a fresh draft copy of an existing invoice."""
    original = get_invoice_full(conn, invoice_id)
    if not original:
        raise ValueError("Original invoice not found.")

    items_raw = []
    for item in original["items"]:
        mode = item["weight_entry_mode"]
        qty = max(1, int(item["quantity"]))
        divisor = qty if mode == "per_piece" else 1
        making_val = item["making_charge_input"] / 100.0
        items_raw.append(
            {
                "inventory_item_id": None,  # Do not double-link already-sold stock tag.
                "product_name": item["product_name"],
                "product_code": item["product_code"],
                "category": item["category"],
                "metal_type": item["metal_type"],
                "purity": item["purity"],
                "hsn_code": item["hsn_code"],
                "huid": "",
                "description": item["description"],
                "quantity": qty,
                "weight_entry_mode": mode,
                "gross_weight": item["gross_weight_mg"] / 1000.0 / divisor,
                "stone_weight": item["stone_weight_mg"] / 1000.0 / divisor,
                "other_deduction": item["other_deduction_mg"] / 1000.0 / divisor,
                "rate_per_gram": item["rate_paise_per_gram"] / 100.0,
                "wastage_percent": item["wastage_bps"] / 100.0,
                "making_charge_type": item["making_charge_type"],
                "making_charge_value": making_val,
                "stone_charges": item["stone_charge_paise"] / 100.0,
                "other_charges": item["other_charge_paise"] / 100.0,
                "item_discount": item["item_discount_paise"] / 100.0,
                "stock_mode": item.get("stock_mode") if item.get("stock_mode") in ("add_later", "none") else "none",
                "vendor_code": item.get("vendor_code") or "",
            }
        )

    exchanges_raw = []
    for ex in original["exchanges"]:
        exchanges_raw.append(
            {
                "metal_type": ex["metal_type"],
                "description": ex["description"],
                "gross_weight": ex["gross_weight_mg"] / 1000.0,
                "deduction_weight": ex["deduction_weight_mg"] / 1000.0,
                "tested_purity": ex["tested_purity_bps"] / 100.0,
                "base_rate": ex["base_rate_paise_per_gram"] / 100.0,
                "deduction_percent": ex["deduction_bps"] / 100.0,
                "additional_deduction": ex["additional_deduction_paise"] / 100.0,
                "is_manual_override": bool(ex["is_manual_override"]),
                "final_value": ex["final_value_paise"] / 100.0,
                "override_reason": ex["override_reason"],
            }
        )

    payload = {
        "action": "draft",
        "invoice_date": today_iso(),
        "customer_id": original["customer_id"],
        "customer_name": original["customer_name"],
        "customer_mobile": original["customer_mobile"],
        "customer_address": original["customer_address"],
        "customer_gstin": original["customer_gstin"],
        "customer_pan": original["customer_pan"],
        "is_walk_in": bool(original["is_walk_in"]),
        "tax_mode": original["tax_mode"],
        "cgst_percent": original["cgst_bps"] / 100.0,
        "sgst_percent": original["sgst_bps"] / 100.0,
        "igst_percent": original["igst_bps"] / 100.0,
        "bill_discount_type": original["bill_discount_type"],
        "bill_discount_value": original["bill_discount_value"] / 100.0,
        "notes": f"Duplicated from {original['invoice_number']}",
        "items": items_raw,
        "exchanges": exchanges_raw,
        "payments": [],
    }
    return save_invoice(conn, payload)
