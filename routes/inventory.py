"""Inventory management and tag-lookup API routes."""

from __future__ import annotations

import sqlite3

from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for

from database import get_all_categories, get_conn, log_audit, now_iso
from services.formatting import grams_to_mg, percent_to_bps, rupees_to_paise
from services.inventory_service import generate_tag_number, get_inventory_summary
from services.rate_service import get_all_purities
from services.security import admin_required, login_required, save_stock_photo

inventory_bp = Blueprint("inventory", __name__)


@inventory_bp.route("/inventory", methods=["GET"])
@login_required
def index():
    q = request.args.get("q", "").strip()
    status_filter = request.args.get("status", "available").strip()
    metal_filter = request.args.get("metal", "").strip()

    where = ["1=1"]
    params = []
    if status_filter in ("available", "sold", "reserved", "archived"):
        where.append("status = ?")
        params.append(status_filter)
    elif status_filter == "all":
        where.append("status != 'archived'")
    if metal_filter in ("Gold", "Silver", "Other"):
        where.append("metal_type = ?")
        params.append(metal_filter)
    if q:
        like = f"%{q}%"
        where.append("(tag_number LIKE ? OR product_name LIKE ? OR category LIKE ? OR huid LIKE ?)")
        params.extend([like, like, like, like])

    with get_conn() as conn:
        items = [
            dict(r)
            for r in conn.execute(
                f"SELECT * FROM inventory_items WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT 300",
                params,
            ).fetchall()
        ]
        summary = get_inventory_summary(conn)
        categories = get_all_categories(conn)
        purities = get_all_purities(conn)
        movements = [
            dict(r)
            for r in conn.execute(
                """
                SELECT sm.*, ii.tag_number, ii.product_name
                FROM stock_movements sm
                INNER JOIN inventory_items ii ON ii.id = sm.inventory_item_id
                ORDER BY sm.id DESC LIMIT 30
                """
            ).fetchall()
        ]

        pending_stock_count = int(
            conn.execute("SELECT COUNT(*) AS cnt FROM pending_stock_items WHERE status = 'pending'").fetchone()["cnt"]
        )

    return render_template(
        "inventory.html",
        items=items,
        summary=summary,
        categories=categories,
        purities=purities,
        movements=movements,
        pending_stock_count=pending_stock_count,
        filters={"q": q, "status": status_filter, "metal": metal_filter},
    )


@inventory_bp.route("/inventory/save", methods=["POST"])
@admin_required
def save():
    item_id = request.form.get("item_id", "").strip()
    tag_number = request.form.get("tag_number", "").strip().upper()
    product_name = request.form.get("product_name", "").strip()
    category = request.form.get("category", "Other").strip()
    metal_type = request.form.get("metal_type", "Gold").strip()
    purity = request.form.get("purity", "22K").strip()
    hsn_code = request.form.get("hsn_code", "7113" if metal_type == "Gold" else "7114").strip()
    huid = request.form.get("huid", "").strip().upper()
    supplier_name = request.form.get("supplier_name", "").strip()
    notes = request.form.get("notes", "").strip()
    making_type = request.form.get("default_making_type", "per_gram").strip()
    vendor_making_type = request.form.get("vendor_making_type", "per_gram").strip()
    if vendor_making_type not in ("per_gram", "fixed", "percent", "per_piece"):
        vendor_making_type = "per_gram"

    if not product_name:
        flash("Product name is required.", "error")
        return redirect(url_for("inventory.index"))

    try:
        gross_mg = grams_to_mg(request.form.get("gross_weight", 0))
        stone_mg = grams_to_mg(request.form.get("stone_weight", 0))
        other_mg = grams_to_mg(request.form.get("other_deduction", 0))
        net_mg = gross_mg - stone_mg - other_mg
        if net_mg < 0:
            raise ValueError("Net weight cannot be negative.")
        qty = max(1, int(request.form.get("quantity", 1) or 1))
        avail_qty = max(0, int(request.form.get("available_quantity", qty) or 0)) if item_id else qty
        purchase_cost_paise = rupees_to_paise(request.form.get("purchase_cost", 0))
        making_val_paise = percent_to_bps(request.form.get("default_making_value", 0)) if making_type == "percent" else rupees_to_paise(request.form.get("default_making_value", 0))
        wastage_bps = percent_to_bps(request.form.get("default_wastage_percent", 0))
        stone_charge_paise = rupees_to_paise(request.form.get("default_stone_charge", 0))
        vendor_wastage_bps = percent_to_bps(request.form.get("vendor_wastage_percent", 0))
        vendor_making_val_paise = (
            percent_to_bps(request.form.get("vendor_making_value", 0))
            if vendor_making_type == "percent"
            else rupees_to_paise(request.form.get("vendor_making_value", 0))
        )
        photo_file = request.files.get("photo")
        new_photo_filename = None
        if photo_file and photo_file.filename:
            new_photo_filename = save_stock_photo(photo_file)
        remove_photo = request.form.get("remove_photo") == "1"

        now = now_iso()
        with get_conn() as conn:
            if not tag_number:
                if item_id:
                    existing_tag = conn.execute(
                        "SELECT tag_number FROM inventory_items WHERE id = ?",
                        (int(item_id),),
                    ).fetchone()
                    tag_number = existing_tag["tag_number"] if existing_tag else generate_tag_number(conn, category, product_name)
                else:
                    tag_number = generate_tag_number(conn, category, product_name)
            if item_id:
                existing_row = conn.execute(
                    "SELECT photo_filename FROM inventory_items WHERE id = ?",
                    (int(item_id),),
                ).fetchone()
                final_photo = (
                    new_photo_filename
                    if new_photo_filename is not None
                    else ("" if remove_photo else (existing_row["photo_filename"] if existing_row else ""))
                )
                status = "available" if avail_qty > 0 else "sold"
                conn.execute(
                    """
                    UPDATE inventory_items SET
                        tag_number = ?, product_name = ?, category = ?, metal_type = ?, purity = ?,
                        gross_weight_mg = ?, stone_weight_mg = ?, other_deduction_mg = ?, net_weight_mg = ?,
                        quantity = ?, available_quantity = ?, purchase_cost_paise = ?,
                        default_making_type = ?, default_making_value_paise = ?,
                        default_wastage_bps = ?, default_stone_charge_paise = ?,
                        vendor_wastage_bps = ?, vendor_making_type = ?, vendor_making_value_paise = ?,
                        hsn_code = ?, huid = ?, supplier_name = ?, status = ?, notes = ?,
                        photo_filename = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        tag_number, product_name, category, metal_type, purity,
                        gross_mg, stone_mg, other_mg, net_mg,
                        qty, avail_qty, purchase_cost_paise,
                        making_type, making_val_paise, wastage_bps, stone_charge_paise,
                        vendor_wastage_bps, vendor_making_type, vendor_making_val_paise,
                        hsn_code, huid, supplier_name, status, notes,
                        final_photo, now, int(item_id),
                    ),
                )
                log_audit(conn, "update", "inventory", item_id, f"Updated tag {tag_number}")
                flash(f"Updated stock item {tag_number}.", "success")
            else:
                cur = conn.execute(
                    """
                    INSERT INTO inventory_items (
                        tag_number, product_name, category, metal_type, purity,
                        gross_weight_mg, stone_weight_mg, other_deduction_mg, net_weight_mg,
                        quantity, available_quantity, purchase_cost_paise,
                        default_making_type, default_making_value_paise,
                        default_wastage_bps, default_stone_charge_paise,
                        vendor_wastage_bps, vendor_making_type, vendor_making_value_paise,
                        hsn_code, huid, supplier_name, status, notes, photo_filename, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'available', ?, ?, ?, ?)
                    """,
                    (
                        tag_number, product_name, category, metal_type, purity,
                        gross_mg, stone_mg, other_mg, net_mg,
                        qty, qty, purchase_cost_paise,
                        making_type, making_val_paise, wastage_bps, stone_charge_paise,
                        vendor_wastage_bps, vendor_making_type, vendor_making_val_paise,
                        hsn_code, huid, supplier_name, notes, new_photo_filename or "", now, now,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO stock_movements (inventory_item_id, movement_type, quantity_change, weight_change_mg, reason, created_at)
                    VALUES (?, 'in', ?, ?, ?, ?)
                    """,
                    (cur.lastrowid, qty, net_mg, f"Initial stock added ({supplier_name or 'opening'})", now),
                )
                log_audit(conn, "create", "inventory", cur.lastrowid, f"Added tag {tag_number}")
                flash(f"Added stock item {tag_number}.", "success")
    except sqlite3.IntegrityError:
        flash(f"Tag number '{tag_number}' already exists. Please use a unique tag number.", "error")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("inventory.index"))


@inventory_bp.route("/inventory/<int:item_id>/archive", methods=["POST"])
@admin_required
def archive(item_id: int):
    with get_conn() as conn:
        conn.execute(
            "UPDATE inventory_items SET status = 'archived', updated_at = ? WHERE id = ?",
            (now_iso(), item_id),
        )
        conn.execute(
            """
            INSERT INTO stock_movements (inventory_item_id, movement_type, quantity_change, weight_change_mg, reason, created_at)
            VALUES (?, 'archive', 0, 0, 'Archived by user', ?)
            """,
            (item_id, now_iso()),
        )
    flash("Inventory item archived.", "success")
    return redirect(url_for("inventory.index"))


@inventory_bp.route("/api/inventory/search")
@login_required
def api_search():
    q = request.args.get("q", "").strip()
    with get_conn() as conn:
        if q:
            like = f"%{q}%"
            rows = conn.execute(
                """
                SELECT * FROM inventory_items
                WHERE status = 'available' AND available_quantity > 0
                  AND (tag_number LIKE ? OR product_name LIKE ? OR category LIKE ? OR huid LIKE ?)
                ORDER BY tag_number ASC LIMIT 20
                """,
                (like, like, like, like),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM inventory_items
                WHERE status = 'available' AND available_quantity > 0
                ORDER BY id DESC LIMIT 20
                """
            ).fetchall()
    return jsonify({"items": [dict(r) for r in rows]})


@inventory_bp.route("/api/inventory/next-tag")
@login_required
def api_next_tag():
    category = request.args.get("category", "").strip()
    product_name = request.args.get("product_name", "").strip()
    with get_conn() as conn:
        tag = generate_tag_number(conn, category=category, product_name=product_name)
    return jsonify({"tag_number": tag})
