"""Inventory management and stock movement helpers."""

from __future__ import annotations

import re
import sqlite3

from database import now_iso

CATEGORY_TAG_PREFIXES = {
    "ring": "RG",
    "necklace": "NK",
    "chain": "CH",
    "mangalsutra": "MS",
    "earrings": "ER",
    "earring": "ER",
    "bangles": "BG",
    "bangle": "BG",
    "bracelet": "BR",
    "pendant": "PD",
    "pandel": "PD",
    "nose pin": "NP",
    "nosepin": "NP",
    "anklet": "AK",
    "payal": "AK",
    "toe ring": "TR",
    "coin": "CN",
    "silver articles": "SA",
    "other": "JW",
}


def _derive_tag_prefix(category: str = "", product_name: str = "") -> str:
    """Derive a short uppercase prefix resembling the item category or name."""
    cat_key = (category or "").strip().lower()
    if cat_key in CATEGORY_TAG_PREFIXES and cat_key != "other":
        return CATEGORY_TAG_PREFIXES[cat_key]

    name_lower = (product_name or "").strip().lower()
    for word in re.findall(r"[a-z]+", name_lower):
        if word in CATEGORY_TAG_PREFIXES:
            return CATEGORY_TAG_PREFIXES[word]

    source = category if cat_key and cat_key != "other" else (product_name or category)
    letters = re.sub(r"[^A-Za-z]", "", source or "").upper()
    if len(letters) >= 2:
        return letters[:2]
    if len(letters) == 1:
        return letters + "J"
    return "JW"


def generate_tag_number(
    conn: sqlite3.Connection,
    category: str = "",
    product_name: str = "",
) -> str:
    """Generate the next unique tag number for an item (e.g. BR0001, RG0002)."""
    prefix = _derive_tag_prefix(category, product_name)
    rows = conn.execute(
        "SELECT tag_number FROM inventory_items WHERE UPPER(tag_number) LIKE ?",
        (f"{prefix}%",),
    ).fetchall()
    pattern = re.compile(rf"^{re.escape(prefix)}(\d+)$", re.IGNORECASE)
    max_seq = 0
    for row in rows:
        match = pattern.match(str(row["tag_number"] or "").strip())
        if match:
            max_seq = max(max_seq, int(match.group(1)))

    seq = max_seq + 1
    candidate = f"{prefix}{seq:04d}"
    while conn.execute(
        "SELECT 1 FROM inventory_items WHERE UPPER(tag_number) = ?",
        (candidate,),
    ).fetchone():
        seq += 1
        candidate = f"{prefix}{seq:04d}"
    return candidate


def adjust_stock_for_sale(
    conn: sqlite3.Connection,
    inventory_item_id: int,
    quantity: int,
    net_weight_mg: int,
    invoice_id: int,
    invoice_number: str,
) -> None:
    """Decrement available inventory atomically and prevent double-selling."""
    row = conn.execute(
        "SELECT id, tag_number, product_name, available_quantity, status FROM inventory_items WHERE id = ?",
        (inventory_item_id,),
    ).fetchone()
    if not row:
        raise ValueError(f"Inventory item #{inventory_item_id} not found.")
    if row["status"] == "archived":
        raise ValueError(f"Inventory item '{row['tag_number']}' is archived and cannot be sold.")
    if row["available_quantity"] < quantity:
        raise ValueError(
            f"Insufficient stock for tag '{row['tag_number']}' ({row['product_name']}). "
            f"Available: {row['available_quantity']}, requested: {quantity}."
        )
    new_qty = int(row["available_quantity"]) - int(quantity)
    new_status = "sold" if new_qty == 0 else "available"
    conn.execute(
        """
        UPDATE inventory_items
        SET available_quantity = ?, status = ?, updated_at = ?
        WHERE id = ?
        """,
        (new_qty, new_status, now_iso(), inventory_item_id),
    )
    conn.execute(
        """
        INSERT INTO stock_movements (
            inventory_item_id, movement_type, quantity_change, weight_change_mg,
            invoice_id, reason, created_at
        ) VALUES (?, 'sale', ?, ?, ?, ?, ?)
        """,
        (
            inventory_item_id,
            -int(quantity),
            -int(net_weight_mg),
            invoice_id,
            f"Sold on invoice {invoice_number}",
            now_iso(),
        ),
    )


def restore_stock_for_cancellation(
    conn: sqlite3.Connection,
    inventory_item_id: int,
    quantity: int,
    net_weight_mg: int,
    invoice_id: int,
    invoice_number: str,
) -> None:
    """Restore available inventory when a finalized invoice is cancelled."""
    row = conn.execute(
        "SELECT id, available_quantity, quantity, status FROM inventory_items WHERE id = ?",
        (inventory_item_id,),
    ).fetchone()
    if not row:
        return
    new_qty = int(row["available_quantity"]) + int(quantity)
    new_status = "archived" if row["status"] == "archived" else "available"
    conn.execute(
        """
        UPDATE inventory_items
        SET available_quantity = ?, status = ?, updated_at = ?
        WHERE id = ?
        """,
        (new_qty, new_status, now_iso(), inventory_item_id),
    )
    conn.execute(
        """
        INSERT INTO stock_movements (
            inventory_item_id, movement_type, quantity_change, weight_change_mg,
            invoice_id, reason, created_at
        ) VALUES (?, 'cancel_restore', ?, ?, ?, ?, ?)
        """,
        (
            inventory_item_id,
            int(quantity),
            int(net_weight_mg),
            invoice_id,
            f"Restored from cancelled invoice {invoice_number}",
            now_iso(),
        ),
    )


def get_inventory_summary(conn: sqlite3.Connection) -> dict:
    """Compute available weight and count summaries."""
    totals = conn.execute(
        """
        SELECT
            COALESCE(SUM(CASE WHEN status = 'available' AND available_quantity > 0 THEN available_quantity ELSE 0 END), 0) AS total_items,
            COALESCE(SUM(CASE WHEN status = 'available' AND metal_type = 'Gold' AND available_quantity > 0
                THEN net_weight_mg * available_quantity / CASE WHEN quantity > 0 THEN quantity ELSE 1 END ELSE 0 END), 0) AS gold_net_mg,
            COALESCE(SUM(CASE WHEN status = 'available' AND metal_type = 'Silver' AND available_quantity > 0
                THEN net_weight_mg * available_quantity / CASE WHEN quantity > 0 THEN quantity ELSE 1 END ELSE 0 END), 0) AS silver_net_mg,
            COALESCE(SUM(CASE WHEN status = 'sold' THEN 1 ELSE 0 END), 0) AS sold_skus
        FROM inventory_items
        WHERE status != 'archived'
        """
    ).fetchone()

    by_category = conn.execute(
        """
        SELECT category, metal_type,
               SUM(available_quantity) AS qty,
               SUM(net_weight_mg * available_quantity / CASE WHEN quantity > 0 THEN quantity ELSE 1 END) AS net_mg
        FROM inventory_items
        WHERE status = 'available' AND available_quantity > 0
        GROUP BY category, metal_type
        ORDER BY metal_type, category
        """
    ).fetchall()

    by_purity = conn.execute(
        """
        SELECT metal_type, purity,
               SUM(available_quantity) AS qty,
               SUM(net_weight_mg * available_quantity / CASE WHEN quantity > 0 THEN quantity ELSE 1 END) AS net_mg
        FROM inventory_items
        WHERE status = 'available' AND available_quantity > 0
        GROUP BY metal_type, purity
        ORDER BY metal_type, purity
        """
    ).fetchall()

    return {
        "total_items": int(totals["total_items"]),
        "gold_net_mg": int(totals["gold_net_mg"]),
        "silver_net_mg": int(totals["silver_net_mg"]),
        "sold_skus": int(totals["sold_skus"]),
        "by_category": [dict(r) for r in by_category],
        "by_purity": [dict(r) for r in by_purity],
    }
