# JewelDesk — Architecture Reference

## 1. Design Goals & Principles

- **Offline-first & local-only:** Flask bound strictly to `127.0.0.1:5001`, SQLite database in `data/jeweldesk.db`, local SVG icons & system fonts only.
- **Zero floating-point financial errors:** Money and rates are stored in SQLite as **integer paise** (`100 paise = ₹1.00`), weights as **integer milligrams** (`1000 mg = 1.000 g`), and percentages as **integer basis points** (`100 bps = 1.00%`). Intermediate arithmetic uses Python `decimal.Decimal` with `ROUND_HALF_UP`.
- **Immutable historical records:** Every finalized invoice saves a full JSON snapshot of shop settings (`shop_snapshot_json`), tax/calculation parameters (`calculation_snapshot_json`), and per-line values (rates, weights, making charges). Updating daily rates, customer details, or shop settings never alters past invoices.
- **Atomic transactions:** Finalizing a bill writes the invoice, line items, exchange records, inventory stock deductions, stock movement logs, initial split payments, and invoice sequence increment inside a single SQLite transaction. Any error rolls back the entire transaction.
- **No silent deletion:** Finalized invoices can only be cancelled with a mandatory reason; cancellations preserve the audit record while reversing linked inventory, payments, and exchange entries.

## 2. Project Structure

```
JewelDesk/
├── app.py                   # Flask app factory, logging, CSRF, filters, blueprints
├── config.py                # Paths, constants, secret key loader, defaults
├── database.py              # SQLite connection helper, schema DDL, settings API
├── requirements.txt         # Flask>=3.0,<4.0
├── start_mac.command        # macOS double-click launcher
├── start_windows.bat        # Windows double-click launcher
├── routes/                  # HTTP & JSON API Blueprints (11 modules)
│   ├── auth.py              # /setup, /login, /logout, /uploads/<file>
│   ├── dashboard.py         # / (live SQL metrics + 7-day sales chart)
│   ├── billing.py           # /billing, /api/billing/calculate, /api/billing/save
│   ├── invoices.py          # /invoices, print, cancel, duplicate, discard draft
│   ├── customers.py         # /customers, detail ledger, statement, search/create API
│   ├── inventory.py         # /inventory, CRUD, archive, tag search API
│   ├── rates.py             # /rates, batch update, single save + derive, custom purity
│   ├── payments.py          # /payments, record future payment, receipt print
│   ├── reports.py           # /reports, print view, CSV export
│   ├── backup.py            # /backup, manual backup, download, validate & restore
│   └── settings.py          # /settings, shop profile, tax/billing prefs, password
├── services/                # Pure business logic & DB helpers
│   ├── calculations.py      # Decimal-safe line, exchange, GST, round-off, invoice math
│   ├── formatting.py        # Indian number/currency formatting, words, FY label
│   ├── security.py          # scrypt password hashing, CSRF, safe logo uploads
│   ├── rate_service.py      # Rate normalization, history, outdated detection
│   ├── inventory_service.py # Atomic stock deduction/restore + summaries
│   ├── payment_service.py   # Receipt numbering + status synchronization
│   ├── invoice_service.py   # FY numbering, atomic save, cancel, duplicate
│   ├── backup_service.py    # SQLite backup API, integrity check, auto-backup, restore
│   └── report_service.py    # SQL aggregations for 12 report types
├── templates/               # Jinja2 templates (desktop UI + A4 print views)
├── static/
│   ├── css/                 # style.css (UI theme) & print.css (A4 PDF print)
│   ├── js/                  # app.js, billing.js, charts.js (vanilla JS)
│   ├── icons/sprite.svg     # All UI vector icons bundled locally
│   └── images/logo-default.svg
├── data/                    # Runtime DB (jeweldesk.db), .secret_key, uploads/
├── backups/                 # Verified SQLite backup snapshots
├── logs/                    # Rotating application log (jeweldesk.log)
└── tests/test_jeweldesk.py  # Automated unit & integration tests
```

## 3. Database Schema & Relationships

| Table | Purpose | Key Relationships |
|---|---|---|
| `schema_meta` | Schema version for safe backup compatibility checks | — |
| `users` | Local owner login accounts (`scrypt` password hashes) | — |
| `settings` | Key-value persistent configuration | — |
| `metal_rates` | Daily purity-wise rates normalized to `rate_paise_per_gram` | Self-FK `source_rate_id` for derived rates |
| `customers` | Customer directory & archive flag | Referenced by `invoices`, `payments`, `old_metal_exchanges` |
| `inventory_items` | Optional tagged jewellery stock | Referenced by `stock_movements`, `invoice_items` |
| `stock_movements` | Immutable ledger of stock additions, sales, restorations | FK → `inventory_items.id` |
| `invoices` | Draft, finalized & cancelled bills + immutable JSON snapshots | FK → `customers.id` |
| `invoice_items` | Per-line calculated weights, rates, making, wastage, totals | FK → `invoices.id` (CASCADE), `inventory_items.id` |
| `old_metal_exchanges` | Separate old gold/silver exchange credits | FK → `invoices.id` (CASCADE), `customers.id` |
| `payments` | Receipts, split payments, reversals (`client_token` idempotency) | FK → `invoices.id` (RESTRICT), `customers.id` |
| `backup_logs` | History of manual, auto, and pre-restore backups | — |
| `audit_logs` | Non-sensitive audit trail of state-changing actions | — |

## 4. Core Calculation Formulas (`services/calculations.py`)

### Jewellery Line Item
- `net_weight_mg = gross_weight_mg - stone_weight_mg - other_deduction_mg` (multiplied by `quantity` only when `weight_entry_mode == 'per_piece'`).
- `metal_value_paise = round(net_weight_mg × rate_paise_per_gram / 1000)`
- `wastage_weight_mg = round(net_weight_mg × wastage_bps / 10000)`
- `wastage_amount_paise = round(wastage_weight_mg × rate_paise_per_gram / 1000)`
- `making_amount_paise`:
  - `fixed`: entered fixed amount
  - `per_gram`: `round(net_weight_mg × making_paise_per_gram / 1000)`
  - `percent`: `round(metal_value_paise × making_bps / 10000)`
  - `per_piece`: `making_paise_per_piece × quantity`
- `line_total_paise = metal_value + wastage_amount + making_amount + stone_charge + other_charge - item_discount`

### Old Metal Exchange (Separate from Taxable Value)
- `net_weight_mg = gross_weight_mg - deduction_weight_mg`
- `fine_weight_mg = round(net_weight_mg × tested_purity_bps / 10000)`
- `raw_value_paise = round(fine_weight_mg × pure_base_rate_paise_per_gram / 1000)`
- `calculated_value_paise = max(0, raw_value - percent_deduction - additional_deduction)`
- Manual override supported with optional reason.

### Invoice Summary & GST
- `subtotal = Σ line_total`
- `taxable_amount = subtotal - bill_discount`
- `intra`: `CGST = taxable × cgst_bps / 10000`, `SGST = taxable × sgst_bps / 10000`
- `inter`: `IGST = taxable × igst_bps / 10000`
- `exempt`: `0`
- `total_invoice = round_off(taxable_amount + total_tax)`
- `final_payable = max(0, total_invoice - exchange_credit)` (exchange does **not** reduce taxable value by default)

## 5. How to Extend JewelDesk

1. **Add a new report:** Add the SQL query helper in `services/report_service.py`, register its key/title in `REPORT_TITLES` inside `routes/reports.py`, add its CSV rows in `export_csv`, and render the table in `templates/reports.html` and `templates/report_print.html`.
2. **Add a new module:** Create a Blueprint in `routes/`, register it in `app.py`, add a sidebar link in `templates/base.html`, and add any new schema tables to `database.py` (bump `SCHEMA_VERSION` and update `REQUIRED_TABLES` in `services/backup_service.py`).
3. **Add tests:** Extend `tests/test_jeweldesk.py` and run `python -m unittest discover -s tests -v`.
