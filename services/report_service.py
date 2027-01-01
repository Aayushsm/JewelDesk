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


def get_inventory_stock_report(
    conn: sqlite3.Connection,
    *,
    category: str = "",
    metal: str = "",
    purity: str = "",
    status: str = "available",
    q: str = "",
    start_date: str = "",
    end_date: str = "",
    min_wt: str = "",
    max_wt: str = "",
    rates_map: dict[str, int] | None = None,
) -> tuple[list[dict], list[dict], dict]:
    """Build Excel-style Stock Report grouped by Particulars (Pcs, Wt, Amt) plus filtered items."""
    from decimal import Decimal, ROUND_HALF_UP

    where = ["1=1"]
    params: list = []

    if status in ("available", "sold", "reserved", "archived"):
        where.append("status = ?")
        params.append(status)
    elif status == "all":
        where.append("status != 'archived'")
    else:
        where.append("status = 'available'")
        status = "available"

    if category:
        where.append("category = ?")
        params.append(category)
    if metal in ("Gold", "Silver", "Other"):
        where.append("metal_type = ?")
        params.append(metal)
    if purity:
        where.append("purity = ?")
        params.append(purity)
    if q:
        like = f"%{q}%"
        where.append("(tag_number LIKE ? OR product_name LIKE ? OR category LIKE ? OR huid LIKE ? OR supplier_name LIKE ?)")
        params.extend([like, like, like, like, like])
    if start_date:
        where.append("SUBSTR(created_at, 1, 10) >= ?")
        params.append(start_date[:10])
    if end_date:
        where.append("SUBSTR(created_at, 1, 10) <= ?")
        params.append(end_date[:10])
    if min_wt:
        try:
            where.append("net_weight_mg >= ?")
            params.append(int(round(float(min_wt) * 1000)))
        except ValueError:
            pass
    if max_wt:
        try:
            where.append("net_weight_mg <= ?")
            params.append(int(round(float(max_wt) * 1000)))
        except ValueError:
            pass

    items = [
        dict(r)
        for r in conn.execute(
            f"SELECT * FROM inventory_items WHERE {' AND '.join(where)} ORDER BY category ASC, metal_type ASC, purity ASC, tag_number ASC",
            params,
        ).fetchall()
    ]

    rates_map = rates_map or {}
    groups: dict[str, dict] = {}
    total_pcs = 0
    total_wt_mg = 0
    total_amt_paise = 0

    for it in items:
        pcs = int(it["available_quantity"]) if status == "available" else max(1, int(it["quantity"] or 1))
        total_qty = max(1, int(it["quantity"] or 1))
        if status == "available" and pcs <= 0:
            continue
        wt_mg = int((Decimal(int(it["net_weight_mg"] or 0)) * Decimal(pcs) / Decimal(total_qty)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))

        # Use purchase_cost if entered; otherwise estimate value from latest active metal rate
        if int(it.get("purchase_cost_paise") or 0) > 0:
            amt_paise = int(
                (Decimal(int(it["purchase_cost_paise"])) * Decimal(pcs) / Decimal(total_qty)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            )
        else:
            rate_paise = int(rates_map.get(f"{it['metal_type']}|{it['purity']}") or 0)
            metal_paise = int(
                ((Decimal(wt_mg) * Decimal(rate_paise)) / Decimal(1000)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            )
            amt_paise = metal_paise

        it["report_pcs"] = pcs
        it["report_wt_mg"] = wt_mg
        it["report_amt_paise"] = amt_paise

        particular = it["category"] or it["product_name"] or "Other"
        if particular not in groups:
            groups[particular] = {
                "particulars": particular,
                "pcs": 0,
                "wt_mg": 0,
                "amt_paise": 0,
                "metals": set(),
                "purities": set(),
            }
        g = groups[particular]
        g["pcs"] += pcs
        g["wt_mg"] += wt_mg
        g["amt_paise"] += amt_paise
        g["metals"].add(it["metal_type"])
        g["purities"].add(it["purity"])

        total_pcs += pcs
        total_wt_mg += wt_mg
        total_amt_paise += amt_paise

    summary_rows = []
    for key in sorted(groups.keys()):
        g = groups[key]
        summary_rows.append(
            {
                "particulars": g["particulars"],
                "pcs": g["pcs"],
                "wt_mg": g["wt_mg"],
                "amt_paise": g["amt_paise"],
                "metals": ", ".join(sorted(g["metals"])),
                "purities": ", ".join(sorted(g["purities"])),
            }
        )

    totals = {
        "total_pcs": total_pcs,
        "total_wt_mg": total_wt_mg,
        "total_amt_paise": total_amt_paise,
        "group_count": len(summary_rows),
        "sku_count": sum(1 for it in items if it.get("report_pcs", 0) > 0),
    }
    filtered_items = [it for it in items if it.get("report_pcs", 0) > 0]
    return summary_rows, filtered_items, totals


def build_report_chart(report_type: str, rows: list[dict]) -> dict:
    """Return simple horizontal/vertical bar chart payload for any report tab."""
    if not rows:
        return {"title": "", "unit": "", "bars": []}

    bars: list[dict] = []
    title = ""
    unit = "inr"

    if report_type == "inventory":
        title = "Stock Weight by Particulars (g)"
        unit = "wt"
        for r in rows[:14]:
            bars.append({"label": r["particulars"], "value": int(r["wt_mg"]), "display": f"{r['wt_mg']/1000:.3f} g", "sub": f"{r['pcs']} pcs"})
    elif report_type in ("daily", "weekly", "monthly", "custom"):
        title = "Sales Total by Date"
        agg: dict[str, int] = {}
        for r in rows:
            agg[r["invoice_date"]] = agg.get(r["invoice_date"], 0) + int(r["total_invoice_paise"])
        for d in sorted(agg.keys())[-14:]:
            val = agg[d]
            bars.append({"label": d[5:], "value": val, "display": f"₹{val/100:,.0f}", "sub": ""})
    elif report_type in ("gold", "silver"):
        title = f"{report_type.title()} Sales by Purity"
        agg = {}
        for r in rows:
            agg[r["purity"]] = agg.get(r["purity"], 0) + int(r["line_total_paise"])
        for k, val in sorted(agg.items(), key=lambda kv: -kv[1])[:12]:
            bars.append({"label": k, "value": val, "display": f"₹{val/100:,.0f}", "sub": ""})
    elif report_type == "gst":
        title = "Taxable Value by Tax Mode"
        for r in rows[:10]:
            label = f"{r['tax_mode'].title()}"
            val = int(r["taxable_paise"])
            bars.append({"label": label, "value": val, "display": f"₹{val/100:,.0f}", "sub": f"Tax ₹{r['total_tax_paise']/100:,.0f}"})
    elif report_type == "payments":
        title = "Collections by Payment Method"
        for r in rows[:10]:
            val = int(r["total_paise"])
            bars.append({"label": r["payment_method"], "value": val, "display": f"₹{val/100:,.0f}", "sub": f"{r['tx_count']} tx"})
    elif report_type == "outstanding":
        title = "Top Outstanding Balances"
        agg = {}
        for r in rows:
            name = r["customer_name"] or "Customer"
            agg[name] = agg.get(name, 0) + int(r["balance_due_paise"])
        for k, val in sorted(agg.items(), key=lambda kv: -kv[1])[:12]:
            bars.append({"label": k[:16], "value": val, "display": f"₹{val/100:,.0f}", "sub": ""})
    elif report_type == "customers":
        title = "Top Customers by Purchase Value"
        for r in rows[:12]:
            val = int(r["total_purchase_paise"])
            bars.append({"label": (r["customer_name"] or "Customer")[:16], "value": val, "display": f"₹{val/100:,.0f}", "sub": f"{r['invoice_count']} bills"})
    elif report_type == "exchanges":
        title = "Exchange Value by Metal"
        agg = {}
        for r in rows:
            agg[r["metal_type"]] = agg.get(r["metal_type"], 0) + int(r["final_value_paise"])
        for k, val in sorted(agg.items(), key=lambda kv: -kv[1])[:10]:
            bars.append({"label": k, "value": val, "display": f"₹{val/100:,.0f}", "sub": ""})

    max_val = max((b["value"] for b in bars), default=0) or 1
    for b in bars:
        b["pct"] = round((b["value"] / max_val) * 100.0, 1)
    return {"title": title, "unit": unit, "bars": bars, "max_val": max_val}
