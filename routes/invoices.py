"""Invoice history, print view, cancellation, and duplication routes."""

from __future__ import annotations

from flask import Blueprint, flash, redirect, render_template, request, url_for

from config import PAYMENT_METHODS
from database import get_conn, today_iso
from services.formatting import amount_in_words_inr
from services.invoice_service import cancel_invoice, duplicate_invoice_as_draft, get_invoice_full
from services.security import admin_required, login_required

invoices_bp = Blueprint("invoices", __name__)


@invoices_bp.route("/invoices", methods=["GET"])
@login_required
def index():
    q = request.args.get("q", "").strip()
    start_date = request.args.get("start_date", "").strip()
    end_date = request.args.get("end_date", "").strip()
    status_filter = request.args.get("status", "").strip()
    payment_status = request.args.get("payment_status", "").strip()
    payment_method = request.args.get("payment_method", "").strip()
    metal_type = request.args.get("metal_type", "").strip()

    sql = "SELECT DISTINCT i.* FROM invoices i"
    joins = []
    where = ["1=1"]
    params = []

    if payment_method:
        joins.append("LEFT JOIN payments p ON p.invoice_id = i.id AND p.is_reversed = 0")
        where.append("p.payment_method = ?")
        params.append(payment_method)
    if metal_type in ("Gold", "Silver", "Other"):
        joins.append("LEFT JOIN invoice_items ii ON ii.invoice_id = i.id")
        where.append("ii.metal_type = ?")
        params.append(metal_type)
    if q:
        where.append("(i.invoice_number LIKE ? OR i.customer_name LIKE ? OR i.customer_mobile LIKE ?)")
        like = f"%{q}%"
        params.extend([like, like, like])
    if start_date:
        where.append("i.invoice_date >= ?")
        params.append(start_date)
    if end_date:
        where.append("i.invoice_date <= ?")
        params.append(end_date)
    if status_filter in ("finalized", "draft", "cancelled"):
        where.append("i.status = ?")
        params.append(status_filter)
    else:
        where.append("i.status IN ('finalized', 'cancelled', 'draft')")
    if payment_status in ("paid", "partially_paid", "unpaid", "cancelled"):
        where.append("i.payment_status = ?")
        params.append(payment_status)

    full_sql = sql + " " + " ".join(joins) + " WHERE " + " AND ".join(where) + " ORDER BY i.invoice_date DESC, i.id DESC LIMIT 300"

    with get_conn() as conn:
        rows = [dict(r) for r in conn.execute(full_sql, params).fetchall()]
        summary = {
            "count": len(rows),
            "active_total_paise": sum(int(r["total_invoice_paise"]) for r in rows if r["status"] == "finalized"),
            "active_paid_paise": sum(int(r["amount_paid_paise"]) for r in rows if r["status"] == "finalized"),
            "active_due_paise": sum(int(r["balance_due_paise"]) for r in rows if r["status"] == "finalized"),
        }

    return render_template(
        "invoices.html",
        invoices=rows,
        summary=summary,
        filters={
            "q": q,
            "start_date": start_date,
            "end_date": end_date,
            "status": status_filter,
            "payment_status": payment_status,
            "payment_method": payment_method,
            "metal_type": metal_type,
        },
        payment_methods=PAYMENT_METHODS,
        today=today_iso(),
    )


@invoices_bp.route("/invoices/<int:invoice_id>/print", methods=["GET"])
@login_required
def print_invoice(invoice_id: int):
    duplicate_copy = request.args.get("duplicate") == "1"
    with get_conn() as conn:
        inv = get_invoice_full(conn, invoice_id)
    if not inv:
        flash("Invoice not found.", "error")
        return redirect(url_for("invoices.index"))

    words = amount_in_words_inr(int(inv["final_payable_paise"]))
    gross_words = amount_in_words_inr(int(inv["total_invoice_paise"]))
    return render_template(
        "invoice_print.html",
        invoice=inv,
        shop=inv["shop_snapshot"],
        duplicate_copy=duplicate_copy,
        amount_words=words,
        gross_amount_words=gross_words,
    )


@invoices_bp.route("/invoices/<int:invoice_id>/cancel", methods=["POST"])
@admin_required
def cancel(invoice_id: int):
    reason = request.form.get("reason", "").strip()
    try:
        with get_conn() as conn:
            cancel_invoice(conn, invoice_id, reason)
        flash("Invoice cancelled. Associated inventory and payment records have been reversed.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("invoices.index"))


@invoices_bp.route("/invoices/<int:invoice_id>/duplicate", methods=["POST"])
@login_required
def duplicate(invoice_id: int):
    try:
        with get_conn() as conn:
            res = duplicate_invoice_as_draft(conn, invoice_id)
        flash(f"Duplicated as draft {res['invoice_number']}. Review and save when ready.", "success")
        return redirect(url_for("billing.index", draft_id=res["id"]))
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(url_for("invoices.index"))


@invoices_bp.route("/invoices/<int:invoice_id>/discard-draft", methods=["POST"])
@login_required
def discard_draft(invoice_id: int):
    with get_conn() as conn:
        inv = conn.execute("SELECT status, invoice_number FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
        if not inv or inv["status"] != "draft":
            flash("Only draft invoices can be discarded. Finalized invoices cannot be deleted.", "error")
        else:
            conn.execute("DELETE FROM invoices WHERE id = ? AND status = 'draft'", (invoice_id,))
            flash(f"Draft {inv['invoice_number']} discarded.", "success")
    return redirect(url_for("invoices.index"))
