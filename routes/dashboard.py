"""Dashboard route with live SQLite metrics."""

from __future__ import annotations

from flask import Blueprint, render_template

from database import get_conn, today_iso
from services.rate_service import get_latest_rates, is_rate_outdated
from services.report_service import get_last_7_days_sales
from services.security import admin_required, is_admin, login_required

dashboard_bp = Blueprint("dashboard", __name__)


@dashboard_bp.route("/")
@login_required
def index():
    if not is_admin():
        from flask import redirect, url_for
        return redirect(url_for("billing.index"))
    today = today_iso()
    month_start = today[:7] + "-01"

    with get_conn() as conn:
        today_sales_row = conn.execute(
            """
            SELECT COUNT(*) AS inv_count, COALESCE(SUM(total_invoice_paise), 0) AS sales_paise
            FROM invoices
            WHERE status = 'finalized' AND invoice_date = ?
            """,
            (today,),
        ).fetchone()

        today_received_row = conn.execute(
            """
            SELECT COALESCE(SUM(amount_paise), 0) AS received_paise
            FROM payments
            WHERE is_reversed = 0 AND payment_date = ?
            """,
            (today,),
        ).fetchone()

        outstanding_row = conn.execute(
            """
            SELECT COALESCE(SUM(balance_due_paise), 0) AS due_paise, COUNT(*) AS due_count
            FROM invoices
            WHERE status = 'finalized' AND balance_due_paise > 0
            """
        ).fetchone()

        monthly_row = conn.execute(
            """
            SELECT COALESCE(SUM(total_invoice_paise), 0) AS sales_paise, COUNT(*) AS inv_count
            FROM invoices
            WHERE status = 'finalized' AND invoice_date BETWEEN ? AND ?
            """,
            (month_start, today),
        ).fetchone()

        customer_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM customers WHERE is_archived = 0"
        ).fetchone()

        recent_invoices = [
            dict(r)
            for r in conn.execute(
                """
                SELECT id, invoice_number, invoice_date, customer_name, customer_mobile,
                       total_invoice_paise, final_payable_paise, amount_paid_paise,
                       balance_due_paise, payment_status, status
                FROM invoices
                WHERE status IN ('finalized', 'cancelled')
                ORDER BY id DESC
                LIMIT 8
                """
            ).fetchall()
        ]

        pending_reminders = [
            dict(r)
            for r in conn.execute(
                """
                SELECT id, invoice_number, invoice_date, customer_name, customer_mobile,
                       final_payable_paise, balance_due_paise
                FROM invoices
                WHERE status = 'finalized' AND balance_due_paise > 0
                ORDER BY invoice_date ASC, id ASC
                LIMIT 6
                """
            ).fetchall()
        ]

        drafts_count = int(
            conn.execute("SELECT COUNT(*) AS cnt FROM invoices WHERE status = 'draft'").fetchone()["cnt"]
        )

        latest_rates = get_latest_rates(conn)
        outdated, last_rate_at, outdated_msg = is_rate_outdated(conn)
        sales_7d = get_last_7_days_sales(conn)

    # Pick prominent gold (22K preferred, else 24K) and silver (999 preferred) rates for cards.
    gold_rate = next((r for r in latest_rates if r["metal_type"] == "Gold" and r["purity"] == "22K"), None)
    if not gold_rate:
        gold_rate = next((r for r in latest_rates if r["metal_type"] == "Gold"), None)
    silver_rate = next((r for r in latest_rates if r["metal_type"] == "Silver" and r["purity"] == "999"), None)
    if not silver_rate:
        silver_rate = next((r for r in latest_rates if r["metal_type"] == "Silver"), None)

    metrics = {
        "today_sales_paise": int(today_sales_row["sales_paise"]),
        "today_invoices": int(today_sales_row["inv_count"]),
        "today_received_paise": int(today_received_row["received_paise"]),
        "outstanding_paise": int(outstanding_row["due_paise"]),
        "outstanding_count": int(outstanding_row["due_count"]),
        "monthly_sales_paise": int(monthly_row["sales_paise"]),
        "monthly_invoices": int(monthly_row["inv_count"]),
        "total_customers": int(customer_row["cnt"]),
        "drafts_count": drafts_count,
    }

    return render_template(
        "dashboard.html",
        metrics=metrics,
        gold_rate=gold_rate,
        silver_rate=silver_rate,
        rate_outdated=outdated,
        last_rate_at=last_rate_at,
        outdated_msg=outdated_msg,
        recent_invoices=recent_invoices,
        pending_reminders=pending_reminders,
        sales_7d=sales_7d,
    )
