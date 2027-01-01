"""SQLite database connection, schema creation, and seed defaults for JewelDesk."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterator

from config import DB_PATH, DEFAULT_CATEGORIES, SCHEMA_VERSION, ensure_directories

DEFAULT_SETTINGS = {
    "shop_name": "JewelDesk Jewellery House",
    "shop_tagline": "Fine Gold & Silver Jewellery",
    "shop_address": "",
    "shop_city": "",
    "shop_state": "Maharashtra",
    "shop_pincode": "",
    "shop_phone": "",
    "shop_email": "",
    "shop_gstin": "",
    "shop_pan": "",
    "shop_bis_no": "",
    "shop_logo": "",
    "invoice_prefix": "JD",
    "invoice_next_seq": "1",
    "invoice_fy_auto": "1",
    "invoice_terms": (
        "1. Goods once sold will be taken back or exchanged only as per shop policy.\n"
        "2. All disputes are subject to local jurisdiction.\n"
        "3. Please verify weight, purity, and invoice details before leaving the counter.\n"
        "4. Taxes are charged as per applicable rules; verify tax treatment with a Chartered Accountant."
    ),
    "default_gst_bps": "300",          # 3.00%
    "default_cgst_bps": "150",         # 1.50%
    "default_sgst_bps": "150",         # 1.50%
    "default_igst_bps": "300",         # 3.00%
    "default_tax_mode": "intra",       # intra | inter | exempt
    "default_making_type": "per_gram", # fixed | per_gram | percent | per_piece
    "default_wastage_bps": "0",
    "weight_decimals": "3",
    "currency_symbol": "₹",
    "round_off_enabled": "1",          # 1 = round final invoice to nearest rupee
    "round_off_mode": "nearest",       # nearest | down | up | none
    "auto_backup_enabled": "1",
    "backup_dir": "",                  # Empty means default ./backups
    "backup_keep_count": "30",
    "rate_outdated_hours": "24",
    "default_hsn_gold": "7113",
    "default_hsn_silver": "7114",
    "custom_categories": json.dumps([]),
    "custom_purities": json.dumps([]),
    "tax_notes": (
        "Default jewellery GST preset is editable (3%: 1.5% CGST + 1.5% SGST intra-state, "
        "or 3% IGST inter-state). Old metal exchange credit is treated separately from taxable "
        "value by default. Consult an Indian Chartered Accountant to verify applicable GST rules "
        "and HSN codes before commercial deployment."
    ),
}

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'owner',
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS metal_rates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    metal_type TEXT NOT NULL CHECK (metal_type IN ('Gold', 'Silver', 'Other')),
    purity TEXT NOT NULL,
    purity_bps INTEGER NOT NULL DEFAULT 0,
    rate_paise_per_gram INTEGER NOT NULL CHECK (rate_paise_per_gram >= 0),
    entered_rate_paise INTEGER NOT NULL CHECK (entered_rate_paise >= 0),
    entered_unit TEXT NOT NULL CHECK (entered_unit IN ('per_gram', 'per_10g', 'per_kg')),
    is_derived INTEGER NOT NULL DEFAULT 0,
    source_rate_id INTEGER,
    effective_date TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    FOREIGN KEY (source_rate_id) REFERENCES metal_rates(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_metal_rates_lookup
    ON metal_rates (metal_type, purity, effective_date DESC, id DESC);

CREATE TABLE IF NOT EXISTS customers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_code TEXT NOT NULL UNIQUE,
    full_name TEXT NOT NULL,
    mobile TEXT NOT NULL DEFAULT '',
    alt_mobile TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    gstin TEXT NOT NULL DEFAULT '',
    pan TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    is_archived INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_customers_name ON customers (full_name);
CREATE INDEX IF NOT EXISTS idx_customers_mobile ON customers (mobile);

CREATE TABLE IF NOT EXISTS inventory_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tag_number TEXT NOT NULL UNIQUE,
    product_name TEXT NOT NULL,
    category TEXT NOT NULL,
    metal_type TEXT NOT NULL CHECK (metal_type IN ('Gold', 'Silver', 'Other')),
    purity TEXT NOT NULL,
    gross_weight_mg INTEGER NOT NULL CHECK (gross_weight_mg >= 0),
    stone_weight_mg INTEGER NOT NULL DEFAULT 0 CHECK (stone_weight_mg >= 0),
    other_deduction_mg INTEGER NOT NULL DEFAULT 0 CHECK (other_deduction_mg >= 0),
    net_weight_mg INTEGER NOT NULL CHECK (net_weight_mg >= 0),
    quantity INTEGER NOT NULL DEFAULT 1 CHECK (quantity >= 0),
    available_quantity INTEGER NOT NULL DEFAULT 1 CHECK (available_quantity >= 0),
    purchase_cost_paise INTEGER NOT NULL DEFAULT 0 CHECK (purchase_cost_paise >= 0),
    default_making_type TEXT NOT NULL DEFAULT 'per_gram',
    default_making_value_paise INTEGER NOT NULL DEFAULT 0,
    default_wastage_bps INTEGER NOT NULL DEFAULT 0,
    default_stone_charge_paise INTEGER NOT NULL DEFAULT 0,
    vendor_wastage_bps INTEGER NOT NULL DEFAULT 0,
    vendor_making_type TEXT NOT NULL DEFAULT 'per_gram',
    vendor_making_value_paise INTEGER NOT NULL DEFAULT 0,
    hsn_code TEXT NOT NULL DEFAULT '7113',
    huid TEXT NOT NULL DEFAULT '',
    supplier_name TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'available' CHECK (status IN ('available', 'sold', 'reserved', 'archived')),
    notes TEXT NOT NULL DEFAULT '',
    photo_filename TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_inventory_status ON inventory_items (status, metal_type, category);
CREATE INDEX IF NOT EXISTS idx_inventory_tag ON inventory_items (tag_number);

CREATE TABLE IF NOT EXISTS stock_movements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    inventory_item_id INTEGER NOT NULL,
    movement_type TEXT NOT NULL CHECK (movement_type IN ('in', 'sale', 'cancel_restore', 'adjustment', 'archive')),
    quantity_change INTEGER NOT NULL,
    weight_change_mg INTEGER NOT NULL DEFAULT 0,
    invoice_id INTEGER,
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    FOREIGN KEY (inventory_item_id) REFERENCES inventory_items(id) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS invoices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_number TEXT NOT NULL UNIQUE,
    client_token TEXT UNIQUE,
    financial_year TEXT NOT NULL,
    seq_number INTEGER NOT NULL,
    invoice_date TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'finalized' CHECK (status IN ('draft', 'finalized', 'cancelled')),
    customer_id INTEGER,
    customer_name TEXT NOT NULL,
    customer_mobile TEXT NOT NULL DEFAULT '',
    customer_address TEXT NOT NULL DEFAULT '',
    customer_gstin TEXT NOT NULL DEFAULT '',
    customer_pan TEXT NOT NULL DEFAULT '',
    is_walk_in INTEGER NOT NULL DEFAULT 0,
    tax_mode TEXT NOT NULL DEFAULT 'intra' CHECK (tax_mode IN ('intra', 'inter', 'exempt')),
    cgst_bps INTEGER NOT NULL DEFAULT 150,
    sgst_bps INTEGER NOT NULL DEFAULT 150,
    igst_bps INTEGER NOT NULL DEFAULT 300,
    total_metal_value_paise INTEGER NOT NULL DEFAULT 0,
    total_wastage_paise INTEGER NOT NULL DEFAULT 0,
    total_making_paise INTEGER NOT NULL DEFAULT 0,
    total_stone_paise INTEGER NOT NULL DEFAULT 0,
    total_other_paise INTEGER NOT NULL DEFAULT 0,
    total_item_discount_paise INTEGER NOT NULL DEFAULT 0,
    subtotal_paise INTEGER NOT NULL DEFAULT 0,
    bill_discount_type TEXT NOT NULL DEFAULT 'fixed' CHECK (bill_discount_type IN ('fixed', 'percent')),
    bill_discount_value INTEGER NOT NULL DEFAULT 0,
    bill_discount_paise INTEGER NOT NULL DEFAULT 0,
    taxable_amount_paise INTEGER NOT NULL DEFAULT 0,
    cgst_paise INTEGER NOT NULL DEFAULT 0,
    sgst_paise INTEGER NOT NULL DEFAULT 0,
    igst_paise INTEGER NOT NULL DEFAULT 0,
    total_tax_paise INTEGER NOT NULL DEFAULT 0,
    gross_invoice_paise INTEGER NOT NULL DEFAULT 0,
    round_off_paise INTEGER NOT NULL DEFAULT 0,
    total_invoice_paise INTEGER NOT NULL DEFAULT 0,
    exchange_credit_paise INTEGER NOT NULL DEFAULT 0,
    final_payable_paise INTEGER NOT NULL DEFAULT 0,
    amount_paid_paise INTEGER NOT NULL DEFAULT 0,
    balance_due_paise INTEGER NOT NULL DEFAULT 0,
    change_returned_paise INTEGER NOT NULL DEFAULT 0,
    payment_status TEXT NOT NULL DEFAULT 'unpaid' CHECK (payment_status IN ('paid', 'partially_paid', 'unpaid', 'cancelled')),
    notes TEXT NOT NULL DEFAULT '',
    shop_snapshot_json TEXT NOT NULL DEFAULT '{}',
    calculation_snapshot_json TEXT NOT NULL DEFAULT '{}',
    cancel_reason TEXT NOT NULL DEFAULT '',
    cancelled_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (customer_id) REFERENCES customers(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_invoices_date ON invoices (invoice_date DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_invoices_status ON invoices (status, payment_status);
CREATE INDEX IF NOT EXISTS idx_invoices_customer ON invoices (customer_id);
CREATE INDEX IF NOT EXISTS idx_invoices_fy_seq ON invoices (financial_year, seq_number);

CREATE TABLE IF NOT EXISTS invoice_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id INTEGER NOT NULL,
    inventory_item_id INTEGER,
    line_order INTEGER NOT NULL DEFAULT 0,
    product_name TEXT NOT NULL,
    product_code TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'Other',
    metal_type TEXT NOT NULL,
    purity TEXT NOT NULL,
    hsn_code TEXT NOT NULL DEFAULT '7113',
    huid TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    quantity INTEGER NOT NULL DEFAULT 1,
    weight_entry_mode TEXT NOT NULL DEFAULT 'total' CHECK (weight_entry_mode IN ('total', 'per_piece')),
    gross_weight_mg INTEGER NOT NULL DEFAULT 0,
    stone_weight_mg INTEGER NOT NULL DEFAULT 0,
    other_deduction_mg INTEGER NOT NULL DEFAULT 0,
    net_weight_mg INTEGER NOT NULL DEFAULT 0,
    rate_paise_per_gram INTEGER NOT NULL DEFAULT 0,
    metal_value_paise INTEGER NOT NULL DEFAULT 0,
    wastage_bps INTEGER NOT NULL DEFAULT 0,
    wastage_weight_mg INTEGER NOT NULL DEFAULT 0,
    wastage_amount_paise INTEGER NOT NULL DEFAULT 0,
    making_charge_type TEXT NOT NULL DEFAULT 'per_gram' CHECK (making_charge_type IN ('fixed', 'per_gram', 'percent', 'per_piece')),
    making_charge_input INTEGER NOT NULL DEFAULT 0,
    making_amount_paise INTEGER NOT NULL DEFAULT 0,
    stone_charge_paise INTEGER NOT NULL DEFAULT 0,
    other_charge_paise INTEGER NOT NULL DEFAULT 0,
    item_discount_paise INTEGER NOT NULL DEFAULT 0,
    line_total_paise INTEGER NOT NULL DEFAULT 0,
    stock_mode TEXT NOT NULL DEFAULT 'none',
    vendor_code TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (invoice_id) REFERENCES invoices(id) ON DELETE CASCADE,
    FOREIGN KEY (inventory_item_id) REFERENCES inventory_items(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_invoice_items_invoice ON invoice_items (invoice_id);

CREATE TABLE IF NOT EXISTS old_metal_exchanges (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id INTEGER NOT NULL,
    customer_id INTEGER,
    line_order INTEGER NOT NULL DEFAULT 0,
    metal_type TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    gross_weight_mg INTEGER NOT NULL DEFAULT 0,
    deduction_weight_mg INTEGER NOT NULL DEFAULT 0,
    net_weight_mg INTEGER NOT NULL DEFAULT 0,
    tested_purity_bps INTEGER NOT NULL DEFAULT 0,
    fine_weight_mg INTEGER NOT NULL DEFAULT 0,
    base_rate_paise_per_gram INTEGER NOT NULL DEFAULT 0,
    raw_value_paise INTEGER NOT NULL DEFAULT 0,
    deduction_bps INTEGER NOT NULL DEFAULT 0,
    deduction_percent_paise INTEGER NOT NULL DEFAULT 0,
    additional_deduction_paise INTEGER NOT NULL DEFAULT 0,
    calculated_value_paise INTEGER NOT NULL DEFAULT 0,
    final_value_paise INTEGER NOT NULL DEFAULT 0,
    is_manual_override INTEGER NOT NULL DEFAULT 0,
    override_reason TEXT NOT NULL DEFAULT '',
    exchange_date TEXT NOT NULL,
    is_reversed INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    FOREIGN KEY (invoice_id) REFERENCES invoices(id) ON DELETE CASCADE,
    FOREIGN KEY (customer_id) REFERENCES customers(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_exchanges_invoice ON old_metal_exchanges (invoice_id);
CREATE INDEX IF NOT EXISTS idx_exchanges_date ON old_metal_exchanges (exchange_date DESC);

CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    receipt_number TEXT NOT NULL UNIQUE,
    client_token TEXT UNIQUE,
    invoice_id INTEGER NOT NULL,
    customer_id INTEGER,
    payment_date TEXT NOT NULL,
    amount_paise INTEGER NOT NULL CHECK (amount_paise > 0),
    payment_method TEXT NOT NULL,
    reference_no TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    is_reversed INTEGER NOT NULL DEFAULT 0,
    reversal_reason TEXT NOT NULL DEFAULT '',
    reversed_at TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (invoice_id) REFERENCES invoices(id) ON DELETE RESTRICT,
    FOREIGN KEY (customer_id) REFERENCES customers(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_payments_invoice ON payments (invoice_id);
CREATE INDEX IF NOT EXISTS idx_payments_date ON payments (payment_date DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_payments_customer ON payments (customer_id);

CREATE TABLE IF NOT EXISTS backup_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    filename TEXT NOT NULL,
    filepath TEXT NOT NULL,
    backup_type TEXT NOT NULL CHECK (backup_type IN ('manual', 'auto', 'pre_restore')),
    size_bytes INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'success',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pending_stock_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id INTEGER NOT NULL,
    invoice_item_id INTEGER,
    invoice_number TEXT NOT NULL,
    product_name TEXT NOT NULL,
    product_code TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'Other',
    metal_type TEXT NOT NULL,
    purity TEXT NOT NULL,
    hsn_code TEXT NOT NULL DEFAULT '7113',
    huid TEXT NOT NULL DEFAULT '',
    quantity INTEGER NOT NULL DEFAULT 1,
    gross_weight_mg INTEGER NOT NULL DEFAULT 0,
    stone_weight_mg INTEGER NOT NULL DEFAULT 0,
    other_deduction_mg INTEGER NOT NULL DEFAULT 0,
    net_weight_mg INTEGER NOT NULL DEFAULT 0,
    making_charge_type TEXT NOT NULL DEFAULT 'per_gram',
    making_charge_input INTEGER NOT NULL DEFAULT 0,
    wastage_bps INTEGER NOT NULL DEFAULT 0,
    stone_charge_paise INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'added', 'matched', 'dismissed')),
    resolved_inventory_item_id INTEGER,
    resolution_note TEXT NOT NULL DEFAULT '',
    resolved_at TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (invoice_id) REFERENCES invoices(id) ON DELETE CASCADE,
    FOREIGN KEY (invoice_item_id) REFERENCES invoice_items(id) ON DELETE SET NULL,
    FOREIGN KEY (resolved_inventory_item_id) REFERENCES inventory_items(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_pending_stock_status ON pending_stock_items (status, id DESC);

CREATE TABLE IF NOT EXISTS urd_purchases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    purchase_number TEXT NOT NULL UNIQUE,
    financial_year TEXT NOT NULL,
    seq_number INTEGER NOT NULL,
    purchase_date TEXT NOT NULL,
    customer_id INTEGER,
    seller_name TEXT NOT NULL,
    seller_mobile TEXT NOT NULL DEFAULT '',
    seller_address TEXT NOT NULL DEFAULT '',
    seller_id_proof TEXT NOT NULL DEFAULT '',
    metal_type TEXT NOT NULL CHECK (metal_type IN ('Gold', 'Silver', 'Other')),
    description TEXT NOT NULL DEFAULT '',
    gross_weight_mg INTEGER NOT NULL DEFAULT 0,
    deduction_weight_mg INTEGER NOT NULL DEFAULT 0,
    net_weight_mg INTEGER NOT NULL DEFAULT 0,
    tested_purity_bps INTEGER NOT NULL DEFAULT 0,
    fine_weight_mg INTEGER NOT NULL DEFAULT 0,
    base_rate_paise_per_gram INTEGER NOT NULL DEFAULT 0,
    deduction_bps INTEGER NOT NULL DEFAULT 0,
    deduction_percent_paise INTEGER NOT NULL DEFAULT 0,
    additional_deduction_paise INTEGER NOT NULL DEFAULT 0,
    calculated_value_paise INTEGER NOT NULL DEFAULT 0,
    final_payout_paise INTEGER NOT NULL DEFAULT 0,
    is_manual_override INTEGER NOT NULL DEFAULT 0,
    override_reason TEXT NOT NULL DEFAULT '',
    payment_method TEXT NOT NULL DEFAULT 'Cash',
    reference_no TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'completed' CHECK (status IN ('completed', 'cancelled')),
    cancel_reason TEXT NOT NULL DEFAULT '',
    cancelled_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (customer_id) REFERENCES customers(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_urd_date ON urd_purchases (purchase_date DESC, id DESC);

CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    action TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL DEFAULT '',
    details TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
"""


def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def get_db_path(override: Path | str | None = None) -> Path:
    return Path(override) if override is not None else DB_PATH


def connect_db(db_path: Path | str | None = None) -> sqlite3.Connection:
    path = get_db_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    return conn


@contextmanager
def get_conn(db_path: Path | str | None = None) -> Iterator[sqlite3.Connection]:
    """Context manager providing a transactional SQLite connection."""
    conn = connect_db(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _migrate_schema(conn: sqlite3.Connection) -> None:
    """Safely add new columns to existing databases without data loss."""
    user_cols = {r["name"] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
    if "is_active" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1")

    item_cols = {r["name"] for r in conn.execute("PRAGMA table_info(invoice_items)").fetchall()}
    if "stock_mode" not in item_cols:
        conn.execute("ALTER TABLE invoice_items ADD COLUMN stock_mode TEXT NOT NULL DEFAULT 'none'")
    if "vendor_code" not in item_cols:
        conn.execute("ALTER TABLE invoice_items ADD COLUMN vendor_code TEXT NOT NULL DEFAULT ''")

    inv_cols = {r["name"] for r in conn.execute("PRAGMA table_info(inventory_items)").fetchall()}
    if "vendor_wastage_bps" not in inv_cols:
        conn.execute("ALTER TABLE inventory_items ADD COLUMN vendor_wastage_bps INTEGER NOT NULL DEFAULT 0")
    if "vendor_making_type" not in inv_cols:
        conn.execute("ALTER TABLE inventory_items ADD COLUMN vendor_making_type TEXT NOT NULL DEFAULT 'per_gram'")
    if "vendor_making_value_paise" not in inv_cols:
        conn.execute("ALTER TABLE inventory_items ADD COLUMN vendor_making_value_paise INTEGER NOT NULL DEFAULT 0")
    if "photo_filename" not in inv_cols:
        conn.execute("ALTER TABLE inventory_items ADD COLUMN photo_filename TEXT NOT NULL DEFAULT ''")


def init_db(db_path: Path | str | None = None) -> None:
    """Create tables and populate default settings on first launch."""
    ensure_directories()
    now = now_iso()
    with get_conn(db_path) as conn:
        conn.executescript(SCHEMA_SQL)
        _migrate_schema(conn)
        conn.execute(
            "INSERT OR IGNORE INTO schema_meta (key, value) VALUES ('schema_version', ?)",
            (str(SCHEMA_VERSION),),
        )
        for key, value in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                (key, value, now),
            )


def get_settings(conn: sqlite3.Connection) -> dict[str, str]:
    rows = conn.execute("SELECT key, value FROM settings").fetchall()
    data = dict(DEFAULT_SETTINGS)
    for row in rows:
        data[row["key"]] = row["value"]
    return data


def get_setting(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else DEFAULT_SETTINGS.get(key, default)


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        """
        INSERT INTO settings (key, value, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
        """,
        (key, str(value), now_iso()),
    )


def get_all_categories(conn: sqlite3.Connection) -> list[str]:
    raw = get_setting(conn, "custom_categories", "[]")
    try:
        custom = json.loads(raw) if raw else []
    except json.JSONDecodeError:
        custom = []
    combined = list(DEFAULT_CATEGORIES)
    for cat in custom:
        cat_clean = str(cat).strip()
        if cat_clean and cat_clean not in combined:
            combined.append(cat_clean)
    return combined


def log_audit(
    conn: sqlite3.Connection,
    action: str,
    entity_type: str,
    entity_id: str | int = "",
    details: str = "",
) -> None:
    conn.execute(
        """
        INSERT INTO audit_logs (action, entity_type, entity_id, details, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (action, entity_type, str(entity_id), details, now_iso()),
    )
