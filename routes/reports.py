"""Business reports, CSV export, and printable report routes."""

from __future__ import annotations

import csv
import io

from flask import Blueprint, Response, render_template, request

from database import get_all_categories, get_conn, get_settings
from services.formatting import format_bps, format_inr, format_weight
from services.inventory_service import get_inventory_summary
from services.rate_service import get_all_purities, get_latest_rates_map
from services.report_service import (
    build_report_chart,
    get_customer_purchase_report,
    get_date_range,
    get_exchange_report,
    get_gst_summary,
    get_inventory_stock_report,
    get_metal_sales,
    get_outstanding_report,
    get_payment_method_report,
    get_sales_invoices,
    get_sales_summary,
)
from services.security import admin_required

reports_bp = Blueprint("reports", __name__)

REPORT_TITLES = {
    "inventory": "Item-wise Inventory Report",
    "daily": "Daily Sales Report",
    "weekly": "Weekly Sales Report",
    "monthly": "Monthly Sales Report",
    "custom": "Custom Date Range Sales Report",
    "gold": "Gold Sales Report",
    "silver": "Silver Sales Report",
    "gst": "GST Summary Report",
    "payments": "Payment Method Report",
    "outstanding": "Outstanding Payments Report",
    "customers": "Customer Purchase Report",
    "exchanges": "Old Jewellery Exchange Report",
}


def _extract_inv_filters() -> dict[str, str]:
    return {
        "category": request.args.get("category", "").strip(),
        "metal": request.args.get("metal", "").strip(),
        "purity": request.args.get("purity", "").strip(),
        "status": request.args.get("status", "available").strip() or "available",
        "q": request.args.get("q", "").strip(),
        "min_wt": request.args.get("min_wt", "").strip(),
        "max_wt": request.args.get("max_wt", "").strip(),
        "inv_start": request.args.get("inv_start", "").strip(),
        "inv_end": request.args.get("inv_end", "").strip(),
    }


def _build_report(conn, report_type: str, start: str, end: str, inv_filters: dict | None = None) -> dict:
    if report_type not in REPORT_TITLES:
        report_type = "inventory"
    inv_filters = inv_filters or _extract_inv_filters()
    s_date, e_date = get_date_range(report_type, start, end)
    data = {
        "type": report_type,
        "title": "Stock Report" if report_type == "inventory" else REPORT_TITLES[report_type],
        "start_date": inv_filters["inv_start"] if report_type == "inventory" else s_date,
        "end_date": inv_filters["inv_end"] if report_type == "inventory" else e_date,
        "summary": get_sales_summary(conn, s_date, e_date),
        "rows": [],
        "detail_rows": [],
        "inventory_summary": None,
        "inv_totals": None,
        "inv_filters": inv_filters,
        "categories": get_all_categories(conn),
        "purities": [p for _m, p, _b in get_all_purities(conn)],
        "all_purities": get_all_purities(conn),
        "chart": {"title": "", "unit": "", "bars": []},
    }
    if report_type in ("daily", "weekly", "monthly", "custom"):
        data["rows"] = get_sales_invoices(conn, s_date, e_date)
    elif report_type == "gold":
        data["rows"] = get_metal_sales(conn, "Gold", s_date, e_date)
    elif report_type == "silver":
        data["rows"] = get_metal_sales(conn, "Silver", s_date, e_date)
    elif report_type == "gst":
        data["rows"] = get_gst_summary(conn, s_date, e_date)
    elif report_type == "payments":
        data["rows"] = get_payment_method_report(conn, s_date, e_date)
    elif report_type == "outstanding":
        data["rows"] = get_outstanding_report(conn)
        data["outstanding_summary"] = {
            "count": len(data["rows"]),
            "total_due_paise": sum(int(r["balance_due_paise"]) for r in data["rows"]),
            "total_paid_paise": sum(int(r["amount_paid_paise"]) for r in data["rows"]),
            "total_payable_paise": sum(int(r["final_payable_paise"]) for r in data["rows"]),
        }
    elif report_type == "customers":
        data["rows"] = get_customer_purchase_report(conn, s_date, e_date)
    elif report_type == "exchanges":
        data["rows"] = get_exchange_report(conn, s_date, e_date)
    elif report_type == "inventory":
        rates_map = get_latest_rates_map(conn)
        data["inventory_summary"] = get_inventory_summary(conn)
        summary_rows, detail_items, totals = get_inventory_stock_report(
            conn,
            category=inv_filters["category"],
            metal=inv_filters["metal"],
            purity=inv_filters["purity"],
            status=inv_filters["status"],
            q=inv_filters["q"],
            start_date=inv_filters["inv_start"],
            end_date=inv_filters["inv_end"],
            min_wt=inv_filters["min_wt"],
            max_wt=inv_filters["max_wt"],
            rates_map=rates_map,
        )
        data["rows"] = summary_rows
        data["detail_rows"] = detail_items
        data["inv_totals"] = totals

    data["chart"] = build_report_chart(report_type, data["rows"])
    return data


@reports_bp.route("/reports", methods=["GET"])
@admin_required
def index():
    report_type = request.args.get("type", "inventory").strip()
    start = request.args.get("start", "").strip()
    end = request.args.get("end", "").strip()
    inv_filters = _extract_inv_filters()
    with get_conn() as conn:
        report = _build_report(conn, report_type, start, end, inv_filters)
    return render_template("reports.html", report=report, report_titles=REPORT_TITLES)


@reports_bp.route("/reports/print", methods=["GET"])
@admin_required
def print_report():
    report_type = request.args.get("type", "inventory").strip()
    start = request.args.get("start", "").strip()
    end = request.args.get("end", "").strip()
    inv_filters = _extract_inv_filters()
    with get_conn() as conn:
        report = _build_report(conn, report_type, start, end, inv_filters)
        shop = get_settings(conn)
    return render_template("report_print.html", report=report, shop=shop)


@reports_bp.route("/reports/export", methods=["GET"])
@admin_required
def export_csv():
    report_type = request.args.get("type", "inventory").strip()
    start = request.args.get("start", "").strip()
    end = request.args.get("end", "").strip()
    inv_filters = _extract_inv_filters()
    with get_conn() as conn:
        report = _build_report(conn, report_type, start, end, inv_filters)

    output = io.StringIO()
    writer = csv.writer(output)
    rows = report["rows"]

    if report_type in ("daily", "weekly", "monthly", "custom"):
        writer.writerow(["Invoice No", "Date", "Customer", "Mobile", "Taxable (INR)", "CGST", "SGST", "IGST", "Invoice Total", "Exchange Credit", "Final Payable", "Paid", "Balance Due", "Status"])
        for r in rows:
            writer.writerow([
                r["invoice_number"], r["invoice_date"], r["customer_name"], r["customer_mobile"],
                f"{r['taxable_amount_paise']/100:.2f}", f"{r['cgst_paise']/100:.2f}",
                f"{r['sgst_paise']/100:.2f}", f"{r['igst_paise']/100:.2f}",
                f"{r['total_invoice_paise']/100:.2f}", f"{r['exchange_credit_paise']/100:.2f}",
                f"{r['final_payable_paise']/100:.2f}", f"{r['amount_paid_paise']/100:.2f}",
                f"{r['balance_due_paise']/100:.2f}", r["payment_status"],
            ])
    elif report_type in ("gold", "silver"):
        writer.writerow(["Date", "Invoice No", "Customer", "Product", "Purity", "Qty", "Gross (g)", "Net (g)", "Rate/g", "Metal Value", "Wastage", "Making", "Stone Chg", "Total"])
        for r in rows:
            writer.writerow([
                r["invoice_date"], r["invoice_number"], r["customer_name"], r["product_name"],
                r["purity"], r["quantity"], format_weight(r["gross_weight_mg"]), format_weight(r["net_weight_mg"]),
                f"{r['rate_paise_per_gram']/100:.2f}", f"{r['metal_value_paise']/100:.2f}",
                f"{r['wastage_amount_paise']/100:.2f}", f"{r['making_amount_paise']/100:.2f}",
                f"{r['stone_charge_paise']/100:.2f}", f"{r['line_total_paise']/100:.2f}",
            ])
    elif report_type == "gst":
        writer.writerow(["Tax Mode", "CGST %", "SGST %", "IGST %", "Invoices", "Taxable", "CGST", "SGST", "IGST", "Total Tax", "Invoice Total"])
        for r in rows:
            writer.writerow([
                r["tax_mode"], format_bps(r["cgst_bps"]), format_bps(r["sgst_bps"]), format_bps(r["igst_bps"]),
                r["invoice_count"], f"{r['taxable_paise']/100:.2f}", f"{r['cgst_paise']/100:.2f}",
                f"{r['sgst_paise']/100:.2f}", f"{r['igst_paise']/100:.2f}",
                f"{r['total_tax_paise']/100:.2f}", f"{r['total_invoice_paise']/100:.2f}",
            ])
    elif report_type == "payments":
        writer.writerow(["Payment Method", "Transactions", "Total Collected (INR)"])
        for r in rows:
            writer.writerow([r["payment_method"], r["tx_count"], f"{r['total_paise']/100:.2f}"])
    elif report_type == "outstanding":
        writer.writerow(["Invoice No", "Date", "Customer", "Mobile", "Final Payable", "Paid", "Balance Due", "Status"])
        for r in rows:
            writer.writerow([
                r["invoice_number"], r["invoice_date"], r["customer_name"], r["customer_mobile"],
                f"{r['final_payable_paise']/100:.2f}", f"{r['amount_paid_paise']/100:.2f}",
                f"{r['balance_due_paise']/100:.2f}", r["payment_status"],
            ])
    elif report_type == "customers":
        writer.writerow(["Customer", "Mobile", "Invoices", "Total Purchase", "Exchange Credit", "Paid", "Balance Due", "Last Purchase"])
        for r in rows:
            writer.writerow([
                r["customer_name"], r["customer_mobile"], r["invoice_count"],
                f"{r['total_purchase_paise']/100:.2f}", f"{r['exchange_credit_paise']/100:.2f}",
                f"{r['paid_paise']/100:.2f}", f"{r['balance_due_paise']/100:.2f}", r["last_date"],
            ])
    elif report_type == "exchanges":
        writer.writerow(["Date", "Invoice No", "Customer", "Metal", "Description", "Gross (g)", "Net (g)", "Purity %", "Fine (g)", "Base Rate/g", "Final Value"])
        for r in rows:
            writer.writerow([
                r["exchange_date"], r["invoice_number"], r["customer_name"], r["metal_type"], r["description"],
                format_weight(r["gross_weight_mg"]), format_weight(r["net_weight_mg"]),
                format_bps(r["tested_purity_bps"]), format_weight(r["fine_weight_mg"]),
                f"{r['base_rate_paise_per_gram']/100:.2f}", f"{r['final_value_paise']/100:.2f}",
            ])
    elif report_type == "inventory":
        writer.writerow(["Stock Report", "", "", ""])
        writer.writerow(["Date", report["start_date"] or "All", report["end_date"] or "All", ""])
        writer.writerow([])
        writer.writerow(["Particulars", "Pcs", "Wt (g)", "Amt (INR)"])
        for r in rows:
            writer.writerow([
                r["particulars"],
                r["pcs"],
                format_weight(r["wt_mg"]),
                f"{r['amt_paise']/100:.2f}",
            ])
        if report.get("inv_totals"):
            t = report["inv_totals"]
            writer.writerow(["Total", t["total_pcs"], format_weight(t["total_wt_mg"]), f"{t['total_amt_paise']/100:.2f}"])

    filename = f"JewelDesk_{report_type}_{report['start_date'] or 'all'}_to_{report['end_date'] or 'all'}.csv"
    # Prepend UTF-8 BOM so Microsoft Excel renders ₹ and Indian names cleanly.
    return Response(
        "\ufeff" + output.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
