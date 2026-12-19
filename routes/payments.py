"""Payment tracking, recording future payments, and receipt printing routes."""

from __future__ import annotations

import secrets

from flask import Blueprint, flash, redirect, render_template, request, url_for

from config import PAYMENT_METHODS
from database import get_conn, get_settings, log_audit, today_iso
from services.formatting import amount_in_words_inr, rupees_to_paise
from services.payment_service import record_payment
from services.security import login_required

payments_bp = Blueprint("payments", __name__)


@payments_bp.route("/payments", methods=["GET"])
@login_required
def index():
    q = request.args.get("q", "").strip()
    method_filter = request.args.get("method", "").strip()
    invoice_id = request.args.get("invoice_id", type=int)

    where = ["1=1"]
    params = []
    if q:
        like = f"%{q}%"
        where.append("(p.receipt_number LIKE ? OR i.invoice_number LIKE ? OR i.customer_name LIKE ? OR p.reference_no LIKE ?)")
        params.extend([like, like, like, like])
    if method_filter:
        where.append("p.payment_method = ?")
        params.append(method_filter)

    with get_conn() as conn:
        pending_invoices = [
            dict(r)
            for r in conn.execute(
                """
                SELECT id, invoice_number, invoice_date, customer_name, customer_mobile,
                       final_payable_paise, amount_paid_paise, balance_due_paise, payment_status
                FROM invoices
                WHERE status = 'finalized' AND balance_due_paise > 0
                ORDER BY invoice_date ASC, id ASC
                """
            ).fetchall()
        ]
        payments = [
            dict(r)
            for r in conn.execute(
                f"""
                SELECT p.*, i.invoice_number, i.customer_name, i.customer_mobile
                FROM payments p
                INNER JOIN invoices i ON i.id = p.invoice_id
                WHERE {' AND '.join(where)}
                ORDER BY p.payment_date DESC, p.id DESC
                LIMIT 200
                """,
                params,
            ).fetchall()
        ]
        total_collected = sum(int(p["amount_paise"]) for p in payments if not p["is_reversed"])
        total_outstanding = sum(int(inv["balance_due_paise"]) for inv in pending_invoices)

    return render_template(
        "payments.html",
        pending_invoices=pending_invoices,
        payments=payments,
        total_collected_paise=total_collected,
        total_outstanding_paise=total_outstanding,
        payment_methods=PAYMENT_METHODS,
        selected_invoice_id=invoice_id,
        client_token=secrets.token_urlsafe(16),
        today=today_iso(),
        filters={"q": q, "method": method_filter},
    )


@payments_bp.route("/payments/record", methods=["POST"])
@login_required
def record():
    invoice_id = request.form.get("invoice_id", type=int)
    amount_raw = request.form.get("amount", "0")
    method = request.form.get("payment_method", "Cash").strip()
    pay_date = request.form.get("payment_date", today_iso()).strip()
    ref_no = request.form.get("reference_no", "").strip()
    notes = request.form.get("notes", "").strip()
    client_token = request.form.get("client_token", "").strip() or None

    if not invoice_id:
        flash("Please select an invoice.", "error")
        return redirect(url_for("payments.index"))

    try:
        amount_paise = rupees_to_paise(amount_raw)
        with get_conn() as conn:
            res = record_payment(
                conn,
                invoice_id=invoice_id,
                amount_paise=amount_paise,
                payment_method=method,
                payment_date=pay_date,
                reference_no=ref_no,
                notes=notes,
                client_token=client_token,
            )
            log_audit(conn, "record_payment", "payment", res["id"], f"Receipt {res['receipt_number']}")
        flash(f"Payment recorded successfully (Receipt: {res['receipt_number']}).", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("payments.index"))


@payments_bp.route("/payments/<int:payment_id>/receipt", methods=["GET"])
@login_required
def receipt(payment_id: int):
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT p.*, i.invoice_number, i.invoice_date, i.customer_name, i.customer_mobile,
                   i.customer_address, i.final_payable_paise, i.amount_paid_paise, i.balance_due_paise
            FROM payments p
            INNER JOIN invoices i ON i.id = p.invoice_id
            WHERE p.id = ?
            """,
            (payment_id,),
        ).fetchone()
        if not row:
            flash("Payment receipt not found.", "error")
            return redirect(url_for("payments.index"))
        settings = get_settings(conn)
    payment = dict(row)
    return render_template(
        "payment_receipt.html",
        payment=payment,
        shop=settings,
        amount_words=amount_in_words_inr(int(payment["amount_paise"])),
    )
