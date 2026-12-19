"""SQL-backed analytics and business reporting service."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta

from database import today_iso


def get_date_range(report_type: str, start: str = "", end: str = "") -> tuple[str, str]:
    today = datetime.strptime(today_iso(), "%Y-%m-%d").date()
    if report_type == "daily":
        d = (start or today.isoformat())[:10]
        return d, d
    if report_type == "weekly":
        return (today - timedelta(days=6)).isoformat(), today.isoformat()
    if report_type == "monthly":
        return today.replace(day=1).isoformat(), today.isoformat()
    s = (start or today.replace(day=1).isoformat())[:10]
    e = (end or today.isoformat())[:10]
    if s > e:
        s, e = e, s
    return s, e


def get_sales_summary(conn: sqlite3.Connection, start_date: str, end_date: str) -> dict:
    row = conn.execute(
        """
        SELECT
            COUNT(*) AS invoice_count,
            COALESCE(SUM(subtotal_paise), 0) AS subtotal_paise,
            COALESCE(SUM(bill_discount_paise), 0) AS discount_paise,
            COALESCE(SUM(taxable_amount_paise), 0) AS taxable_paise,
            COALESCE(SUM(cgst_paise), 0) AS cgst_paise,
            COALESCE(SUM(sgst_paise), 0) AS sgst_paise,
            COALESCE(SUM(igst_paise), 0) AS igst_paise,
            COALESCE(SUM(total_tax_paise), 0) AS total_tax_paise,
            COALESCE(SUM(round_off_paise), 0) AS round_off_paise,
            COALESCE(SUM(total_invoice_paise), 0) AS total_sales_paise,
            COALESCE(SUM(exchange_credit_paise), 0) AS exchange_credit_paise,
            COALESCE(SUM(final_payable_paise), 0) AS final_payable_paise,
            COALESCE(SUM(amount_paid_paise), 0) AS applied_paid_paise,
            COALESCE(SUM(balance_due_paise), 0) AS balance_due_paise
        FROM invoices
        WHERE status = 'finalized' AND invoice_date BETWEEN ? AND ?
        """,
        (start_date, end_date),
    ).fetchone()

    collections = conn.execute(
        """
        SELECT COALESCE(SUM(amount_paise), 0) AS collected_paise, COUNT(*) AS payment_count
        FROM payments
        WHERE is_reversed = 0 AND payment_date BETWEEN ? AND ?
        """,
        (start_date, end_date),
    ).fetchone()

    cancelled = conn.execute(
        """
        SELECT COUNT(*) AS count, COALESCE(SUM(total_invoice_paise), 0) AS total_paise
        FROM invoices
        WHERE status = 'cancelled' AND invoice_date BETWEEN ? AND ?
        """,
        (start_date, end_date),
    ).fetchone()

    return {
        **dict(row),
        "collected_paise": int(collections["collected_paise"]),
        "payment_count": int(collections["payment_count"]),
        "cancelled_count": int(cancelled["count"]),
        "cancelled_total_paise": int(cancelled["total_paise"]),
    }


def get_sales_invoices(conn: sqlite3.Connection, start_date: str, end_date: str) -> list[dict]:
    rows = conn.execute(
        """
        SELECT id, invoice_number, invoice_date, customer_name, customer_mobile,
               taxable_amount_paise, cgst_paise, sgst_paise, igst_paise, total_tax_paise,
               total_invoice_paise, exchange_credit_paise, final_payable_paise,
               amount_paid_paise, balance_due_paise, payment_status, status
        FROM invoices
        WHERE status = 'finalized' AND invoice_date BETWEEN ? AND ?
        ORDER BY invoice_date DESC, id DESC
        """,
        (start_date, end_date),
    ).fetchall()
    return [dict(r) for r in rows]


def get_metal_sales(conn: sqlite3.Connection, metal_type: str, start_date: str, end_date: str) -> list[dict]:
    rows = conn.execute(
        """
        SELECT ii.purity, i.invoice_date, i.invoice_number, i.customer_name,
               ii.product_name, ii.quantity, ii.gross_weight_mg, ii.net_weight_mg,
               ii.rate_paise_per_gram, ii.metal_value_paise, ii.wastage_amount_paise,
               ii.making_amount_paise, ii.stone_charge_paise, ii.line_total_paise
        FROM invoice_items ii
        INNER JOIN invoices i ON i.id = ii.invoice_id
        WHERE i.status = 'finalized' AND ii.metal_type = ? AND i.invoice_date BETWEEN ? AND ?
        ORDER BY i.invoice_date DESC, i.id DESC, ii.line_order
        """,
        (metal_type, start_date, end_date),
    ).fetchall()
    return [dict(r) for r in rows]


def get_gst_summary(conn: sqlite3.Connection, start_date: str, end_date: str) -> list[dict]:
    rows = conn.execute(
        """
        SELECT tax_mode, cgst_bps, sgst_bps, igst_bps,
               COUNT(*) AS invoice_count,
               SUM(taxable_amount_paise) AS taxable_paise,
               SUM(cgst_paise) AS cgst_paise,
               SUM(sgst_paise) AS sgst_paise,
               SUM(igst_paise) AS igst_paise,
               SUM(total_tax_paise) AS total_tax_paise,
               SUM(total_invoice_paise) AS total_invoice_paise
        FROM invoices
        WHERE status = 'finalized' AND invoice_date BETWEEN ? AND ?
        GROUP BY tax_mode, cgst_bps, sgst_bps, igst_bps
        ORDER BY tax_mode
        """,
        (start_date, end_date),
    ).fetchall()
    return [dict(r) for r in rows]


def get_payment_method_report(conn: sqlite3.Connection, start_date: str, end_date: str) -> list[dict]:
    rows = conn.execute(
        """
        SELECT payment_method, COUNT(*) AS tx_count, SUM(amount_paise) AS total_paise
        FROM payments
        WHERE is_reversed = 0 AND payment_date BETWEEN ? AND ?
        GROUP BY payment_method
        ORDER BY total_paise DESC
        """,
        (start_date, end_date),
    ).fetchall()
    return [dict(r) for r in rows]


def get_outstanding_report(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """
        SELECT id, invoice_number, invoice_date, customer_id, customer_name, customer_mobile,
               final_payable_paise, amount_paid_paise, balance_due_paise, payment_status
        FROM invoices
        WHERE status = 'finalized' AND balance_due_paise > 0
        ORDER BY invoice_date ASC, id ASC
        """
    ).fetchall()
    return [dict(r) for r in rows]


def get_customer_purchase_report(conn: sqlite3.Connection, start_date: str, end_date: str) -> list[dict]:
    rows = conn.execute(
        """
        SELECT customer_name, customer_mobile,
               COUNT(*) AS invoice_count,
               SUM(total_invoice_paise) AS total_purchase_paise,
               SUM(exchange_credit_paise) AS exchange_credit_paise,
               SUM(amount_paid_paise) AS paid_paise,
               SUM(balance_due_paise) AS balance_due_paise,
               MAX(invoice_date) AS last_date
        FROM invoices
        WHERE status = 'finalized' AND invoice_date BETWEEN ? AND ?
        GROUP BY COALESCE('id:' || customer_id, 'name:' || customer_name || '|' || customer_mobile)
        ORDER BY total_purchase_paise DESC
        """,
        (start_date, end_date),
    ).fetchall()
    return [dict(r) for r in rows]


def get_exchange_report(conn: sqlite3.Connection, start_date: str, end_date: str) -> list[dict]:
    rows = conn.execute(
        """
        SELECT ex.*, i.invoice_number, i.customer_name, i.customer_mobile
        FROM old_metal_exchanges ex
        INNER JOIN invoices i ON i.id = ex.invoice_id
        WHERE i.status = 'finalized' AND ex.is_reversed = 0 AND ex.exchange_date BETWEEN ? AND ?
        ORDER BY ex.exchange_date DESC, ex.id DESC
        """,
        (start_date, end_date),
    ).fetchall()
    return [dict(r) for r in rows]


def get_last_7_days_sales(conn: sqlite3.Connection) -> list[dict]:
    today = datetime.strptime(today_iso(), "%Y-%m-%d").date()
    start = (today - timedelta(days=6)).isoformat()
    rows = conn.execute(
        """
        SELECT invoice_date, COALESCE(SUM(total_invoice_paise), 0) AS total_paise, COUNT(*) AS count
        FROM invoices
        WHERE status = 'finalized' AND invoice_date BETWEEN ? AND ?
        GROUP BY invoice_date
        """,
        (start, today.isoformat()),
    ).fetchall()
    lookup = {r["invoice_date"]: (int(r["total_paise"]), int(r["count"])) for r in rows}
    result = []
    for offset in range(6, -1, -1):
        d = today - timedelta(days=offset)
        iso = d.isoformat()
        total_paise, count = lookup.get(iso, (0, 0))
        result.append(
            {
                "date": iso,
                "label": d.strftime("%d %b"),
                "day": d.strftime("%a"),
                "total_paise": total_paise,
                "total_rupees": round(total_paise / 100.0, 2),
                "count": count,
            }
        )
    return result
