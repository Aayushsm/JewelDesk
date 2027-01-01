"""Customer management, search API, ledger, and statement printing routes."""

from __future__ import annotations

from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for

from database import get_conn, get_settings, log_audit, now_iso
from services.invoice_service import _generate_customer_code
from services.security import admin_required, login_required

customers_bp = Blueprint("customers", __name__)


@customers_bp.route("/customers", methods=["GET"])
@login_required
def index():
    q = request.args.get("q", "").strip()
    show_archived = request.args.get("archived") == "1"
    where = "c.is_archived = 1" if show_archived else "c.is_archived = 0"
    params = []
    if q:
        where += " AND (c.full_name LIKE ? OR c.mobile LIKE ? OR c.customer_code LIKE ?)"
        like = f"%{q}%"
        params.extend([like, like, like])

    with get_conn() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                f"""
                SELECT c.*,
                    COUNT(CASE WHEN i.status = 'finalized' THEN 1 END) AS invoice_count,
                    COALESCE(SUM(CASE WHEN i.status = 'finalized' THEN i.total_invoice_paise ELSE 0 END), 0) AS total_purchases_paise,
                    COALESCE(SUM(CASE WHEN i.status = 'finalized' THEN i.amount_paid_paise ELSE 0 END), 0) AS total_paid_paise,
                    COALESCE(SUM(CASE WHEN i.status = 'finalized' THEN i.balance_due_paise ELSE 0 END), 0) AS balance_due_paise,
                    MAX(CASE WHEN i.status = 'finalized' THEN i.invoice_date END) AS last_purchase_date
                FROM customers c
                LEFT JOIN invoices i ON i.customer_id = c.id
                WHERE {where}
                GROUP BY c.id
                ORDER BY c.updated_at DESC, c.id DESC
                """,
                params,
            ).fetchall()
        ]
    return render_template("customers.html", customers=rows, q=q, show_archived=show_archived, detail=None)


@customers_bp.route("/customers/<int:customer_id>", methods=["GET"])
@login_required
def detail(customer_id: int):
    with get_conn() as conn:
        cust = conn.execute("SELECT * FROM customers WHERE id = ?", (customer_id,)).fetchone()
        if not cust:
            flash("Customer not found.", "error")
            return redirect(url_for("customers.index"))
        invoices = [
            dict(r)
            for r in conn.execute(
                """
                SELECT * FROM invoices
                WHERE customer_id = ? AND status IN ('finalized', 'cancelled')
                ORDER BY invoice_date DESC, id DESC
                """,
                (customer_id,),
            ).fetchall()
        ]
        payments = [
            dict(r)
            for r in conn.execute(
                """
                SELECT p.*, i.invoice_number
                FROM payments p
                INNER JOIN invoices i ON i.id = p.invoice_id
                WHERE p.customer_id = ?
                ORDER BY p.payment_date DESC, p.id DESC
                """,
                (customer_id,),
            ).fetchall()
        ]
        exchanges = [
            dict(r)
            for r in conn.execute(
                """
                SELECT ex.*, i.invoice_number
                FROM old_metal_exchanges ex
                INNER JOIN invoices i ON i.id = ex.invoice_id
                WHERE ex.customer_id = ? AND ex.is_reversed = 0
                ORDER BY ex.exchange_date DESC, ex.id DESC
                """,
                (customer_id,),
            ).fetchall()
        ]
        stats = {
            "total_purchases_paise": sum(int(i["total_invoice_paise"]) for i in invoices if i["status"] == "finalized"),
            "total_paid_paise": sum(int(p["amount_paise"]) for p in payments if not p["is_reversed"]),
            "balance_due_paise": sum(int(i["balance_due_paise"]) for i in invoices if i["status"] == "finalized"),
            "exchange_credit_paise": sum(int(e["final_value_paise"]) for e in exchanges),
            "last_purchase_date": next((i["invoice_date"] for i in invoices if i["status"] == "finalized"), None),
        }
    return render_template(
        "customers.html",
        customers=[],
        q="",
        show_archived=False,
        detail={"customer": dict(cust), "invoices": invoices, "payments": payments, "exchanges": exchanges, "stats": stats},
    )


@customers_bp.route("/customers/<int:customer_id>/statement", methods=["GET"])
@login_required
def statement(customer_id: int):
    with get_conn() as conn:
        cust = conn.execute("SELECT * FROM customers WHERE id = ?", (customer_id,)).fetchone()
        if not cust:
            flash("Customer not found.", "error")
            return redirect(url_for("customers.index"))
        settings = get_settings(conn)
        invoices = [
            dict(r)
            for r in conn.execute(
                """
                SELECT * FROM invoices
                WHERE customer_id = ? AND status = 'finalized'
                ORDER BY invoice_date ASC, id ASC
                """,
                (customer_id,),
            ).fetchall()
        ]
        payments = [
            dict(r)
            for r in conn.execute(
                """
                SELECT p.*, i.invoice_number FROM payments p
                INNER JOIN invoices i ON i.id = p.invoice_id
                WHERE p.customer_id = ? AND p.is_reversed = 0
                ORDER BY p.payment_date ASC, p.id ASC
                """,
                (customer_id,),
            ).fetchall()
        ]
        summary = {
            "total_billed_paise": sum(int(i["final_payable_paise"]) for i in invoices),
            "total_paid_paise": sum(int(p["amount_paise"]) for p in payments),
            "balance_due_paise": sum(int(i["balance_due_paise"]) for i in invoices),
        }
    return render_template(
        "customer_statement.html",
        customer=dict(cust),
        shop=settings,
        invoices=invoices,
        payments=payments,
        summary=summary,
    )


@customers_bp.route("/customers/save", methods=["POST"])
@login_required
def save():
    customer_id = request.form.get("customer_id", "").strip()
    full_name = request.form.get("full_name", "").strip()
    mobile = request.form.get("mobile", "").strip()
    alt_mobile = request.form.get("alt_mobile", "").strip()
    address = request.form.get("address", "").strip()
    email = request.form.get("email", "").strip()
    gstin = request.form.get("gstin", "").strip().upper()
    pan = request.form.get("pan", "").strip().upper()
    notes = request.form.get("notes", "").strip()

    if not full_name:
        flash("Customer full name is required.", "error")
        return redirect(url_for("customers.index"))

    now = now_iso()
    with get_conn() as conn:
        if customer_id:
            conn.execute(
                """
                UPDATE customers
                SET full_name = ?, mobile = ?, alt_mobile = ?, address = ?, email = ?,
                    gstin = ?, pan = ?, notes = ?, updated_at = ?
                WHERE id = ?
                """,
                (full_name, mobile, alt_mobile, address, email, gstin, pan, notes, now, int(customer_id)),
            )
            log_audit(conn, "update", "customer", customer_id, f"Updated {full_name}")
            flash("Customer updated successfully.", "success")
            return redirect(url_for("customers.detail", customer_id=int(customer_id)))
        else:
            code = _generate_customer_code(conn)
            cur = conn.execute(
                """
                INSERT INTO customers (
                    customer_code, full_name, mobile, alt_mobile, address, email,
                    gstin, pan, notes, is_archived, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (code, full_name, mobile, alt_mobile, address, email, gstin, pan, notes, now, now),
            )
            log_audit(conn, "create", "customer", cur.lastrowid, f"Created {full_name}")
            flash(f"Customer '{full_name}' added.", "success")
            return redirect(url_for("customers.index"))


@customers_bp.route("/customers/<int:customer_id>/archive", methods=["POST"])
@admin_required
def toggle_archive(customer_id: int):
    action = request.form.get("action", "archive")
    archived = 1 if action == "archive" else 0
    with get_conn() as conn:
        conn.execute(
            "UPDATE customers SET is_archived = ?, updated_at = ? WHERE id = ?",
            (archived, now_iso(), customer_id),
        )
        log_audit(conn, action, "customer", customer_id, f"Customer {action}d")
    flash(f"Customer {'archived' if archived else 'restored'}.", "success")
    return redirect(url_for("customers.index"))


@customers_bp.route("/api/customers/search")
@login_required
def api_search():
    q = request.args.get("q", "").strip()
    with get_conn() as conn:
        if not q:
            rows = conn.execute(
                """
                SELECT id, customer_code, full_name, mobile, address, gstin, pan
                FROM customers WHERE is_archived = 0
                ORDER BY updated_at DESC LIMIT 15
                """
            ).fetchall()
        else:
            like = f"%{q}%"
            rows = conn.execute(
                """
                SELECT id, customer_code, full_name, mobile, address, gstin, pan
                FROM customers
                WHERE is_archived = 0 AND (full_name LIKE ? OR mobile LIKE ? OR customer_code LIKE ?)
                ORDER BY full_name ASC LIMIT 20
                """,
                (like, like, like),
            ).fetchall()
    return jsonify({"customers": [dict(r) for r in rows]})


@customers_bp.route("/api/customers/create", methods=["POST"])
@login_required
def api_create():
    data = request.get_json(silent=True) or {}
    full_name = str(data.get("full_name", "")).strip()
    if not full_name:
        return jsonify({"ok": False, "error": "Customer name is required."}), 400
    now = now_iso()
    with get_conn() as conn:
        code = _generate_customer_code(conn)
        cur = conn.execute(
            """
            INSERT INTO customers (customer_code, full_name, mobile, address, gstin, pan, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                code,
                full_name,
                str(data.get("mobile", "")).strip(),
                str(data.get("address", "")).strip(),
                str(data.get("gstin", "")).strip().upper(),
                str(data.get("pan", "")).strip().upper(),
                now,
                now,
            ),
        )
        cust = dict(conn.execute("SELECT id, customer_code, full_name, mobile, address, gstin, pan FROM customers WHERE id = ?", (cur.lastrowid,)).fetchone())
    return jsonify({"ok": True, "customer": cust})


@customers_bp.route("/api/customers/<int:customer_id>/update", methods=["POST"])
@login_required
def api_update(customer_id: int):
    data = request.get_json(silent=True) or {}
    full_name = str(data.get("full_name", "")).strip()
    if not full_name:
        return jsonify({"ok": False, "error": "Customer name is required."}), 400
    mobile = str(data.get("mobile", "")).strip()
    address = str(data.get("address", "")).strip()
    gstin = str(data.get("gstin", "")).strip().upper()
    pan = str(data.get("pan", "")).strip().upper()

    with get_conn() as conn:
        existing = conn.execute("SELECT id FROM customers WHERE id = ?", (customer_id,)).fetchone()
        if not existing:
            return jsonify({"ok": False, "error": "Customer record not found."}), 404
        conn.execute(
            """
            UPDATE customers
            SET full_name = ?, mobile = ?, address = ?, gstin = ?, pan = ?, updated_at = ?
            WHERE id = ?
            """,
            (full_name, mobile, address, gstin, pan, now_iso(), customer_id),
        )
        log_audit(conn, "update", "customer", customer_id, f"Updated from billing: {full_name}")
        cust = dict(
            conn.execute(
                "SELECT id, customer_code, full_name, mobile, address, gstin, pan FROM customers WHERE id = ?",
                (customer_id,),
            ).fetchone()
        )
    return jsonify({"ok": True, "customer": cust})
