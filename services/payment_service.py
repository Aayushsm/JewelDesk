"""Payment recording, receipt numbering, and invoice balance synchronization."""

from __future__ import annotations

import sqlite3
from datetime import datetime

from database import now_iso, today_iso


def generate_receipt_number(conn: sqlite3.Connection, payment_date: str | None = None) -> str:
    """Generate a unique sequential payment receipt number like RCP-2026-0001."""
    year = (payment_date or today_iso())[:4]
    prefix = f"RCP-{year}-"
    row = conn.execute(
        "SELECT MAX(receipt_number) AS max_no FROM payments WHERE receipt_number LIKE ?",
        (prefix + "%",),
    ).fetchone()
    if row and row["max_no"]:
        try:
            seq = int(str(row["max_no"]).split("-")[-1]) + 1
        except ValueError:
            seq = 1
    else:
        seq = 1
    candidate = f"{prefix}{seq:04d}"
    while conn.execute("SELECT 1 FROM payments WHERE receipt_number = ?", (candidate,)).fetchone():
        seq += 1
        candidate = f"{prefix}{seq:04d}"
    return candidate


def refresh_invoice_payment_status(conn: sqlite3.Connection, invoice_id: int) -> dict:
    """Recompute amount_paid, balance_due, change_returned, and payment_status from active payments."""
    inv = conn.execute(
        "SELECT id, status, final_payable_paise FROM invoices WHERE id = ?",
        (invoice_id,),
    ).fetchone()
    if not inv:
        raise ValueError("Invoice not found.")

    if inv["status"] == "cancelled":
        conn.execute(
            """
            UPDATE invoices
            SET payment_status = 'cancelled', balance_due_paise = 0, updated_at = ?
            WHERE id = ?
            """,
            (now_iso(), invoice_id),
        )
        return {"payment_status": "cancelled", "amount_paid_paise": 0, "balance_due_paise": 0}

    row = conn.execute(
        """
        SELECT COALESCE(SUM(amount_paise), 0) AS paid
        FROM payments
        WHERE invoice_id = ? AND is_reversed = 0
        """,
        (invoice_id,),
    ).fetchone()
    total_paid = int(row["paid"])
    final_payable = int(inv["final_payable_paise"])

    if total_paid >= final_payable:
        applied = final_payable
        balance = 0
        change = total_paid - final_payable
        status = "paid"
    elif total_paid > 0:
        applied = total_paid
        balance = final_payable - total_paid
        change = 0
        status = "partially_paid"
    else:
        applied = 0
        balance = final_payable
        change = 0
        status = "unpaid"

    conn.execute(
        """
        UPDATE invoices
        SET amount_paid_paise = ?, balance_due_paise = ?, change_returned_paise = ?,
            payment_status = ?, updated_at = ?
        WHERE id = ?
        """,
        (applied, balance, change, status, now_iso(), invoice_id),
    )
    return {
        "payment_status": status,
        "amount_paid_paise": applied,
        "balance_due_paise": balance,
        "change_returned_paise": change,
    }


def record_payment(
    conn: sqlite3.Connection,
    *,
    invoice_id: int,
    amount_paise: int,
    payment_method: str,
    payment_date: str | None = None,
    reference_no: str = "",
    notes: str = "",
    client_token: str | None = None,
    allow_overpay: bool = False,
) -> dict:
    """Record a single payment entry atomically with duplicate-submission protection."""
    if amount_paise <= 0:
        raise ValueError("Payment amount must be greater than zero.")
    method = payment_method.strip()
    if not method:
        raise ValueError("Payment method is required.")

    if client_token:
        existing = conn.execute(
            "SELECT * FROM payments WHERE client_token = ?", (client_token,)
        ).fetchone()
        if existing:
            return dict(existing)

    inv = conn.execute(
        "SELECT id, invoice_number, status, customer_id, balance_due_paise, final_payable_paise FROM invoices WHERE id = ?",
        (invoice_id,),
    ).fetchone()
    if not inv:
        raise ValueError("Invoice not found.")
    if inv["status"] != "finalized":
        raise ValueError("Payments can only be recorded for finalized invoices.")
    if not allow_overpay and amount_paise > int(inv["balance_due_paise"]):
        raise ValueError("Payment amount exceeds the remaining balance due.")

    pay_date = (payment_date or today_iso())[:10]
    try:
        datetime.strptime(pay_date, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError("Invalid payment date format. Use YYYY-MM-DD.") from exc

    receipt_no = generate_receipt_number(conn, pay_date)
    cur = conn.execute(
        """
        INSERT INTO payments (
            receipt_number, client_token, invoice_id, customer_id,
            payment_date, amount_paise, payment_method, reference_no,
            notes, is_reversed, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
        """,
        (
            receipt_no,
            client_token or None,
            invoice_id,
            inv["customer_id"],
            pay_date,
            int(amount_paise),
            method,
            reference_no.strip(),
            notes.strip(),
            now_iso(),
        ),
    )
    payment_id = cur.lastrowid
    status_info = refresh_invoice_payment_status(conn, invoice_id)
    return {
        "id": payment_id,
        "receipt_number": receipt_no,
        "invoice_id": invoice_id,
        "amount_paise": int(amount_paise),
        **status_info,
    }
