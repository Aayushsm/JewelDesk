# JewelDesk — Development Status

## Completed Features

### Priority 1 — Essential Working Application
- [x] Modular Flask + SQLite + Vanilla JS architecture (`127.0.0.1:5001`, offline-only, no CDNs/online fonts)
- [x] Automatic database initialization on first launch with integer paise / milligrams / basis points storage
- [x] First-launch setup screen (`/setup`) with no hardcoded default password
- [x] Password-protected login/logout with `scrypt` hashing, CSRF protection, and session management
- [x] Shop settings & branding (logo upload with validation/SVG sanitization, address, GSTIN, PAN, BIS, terms)
- [x] Daily Gold & Silver metal rates (24K/22K/20K/18K/14K, Silver 999/925, custom purities, per-g/10g/kg normalization, rate history, optional derive, outdated warning)
- [x] Complete Billing screen (customer lookup/create/walk-in, inventory tag picker, line items, edit/copy/remove, drafts & resume, sticky live summary, backend recalculation verification)
- [x] Decimal-safe jewellery formulas (net wt, wastage, fixed/per-gram/%/per-piece making, stone/other charges, item & bill discounts, round-off)
- [x] Editable GST (intra-state CGST+SGST, inter-state IGST, exempt; default 3% preset)
- [x] Old Gold & Silver exchange (kept separate from taxable sale value, manual override with reason)
- [x] Payment tracking (Cash, UPI, Credit/Debit Card, Bank Transfer, split/mixed, partial/credit, receipts, duplicate prevention)
- [x] A4 printable invoice & Save-as-PDF preview with permanent snapshots, amount in Indian words, duplicate copy label, FY invoice numbering (`JD/2026-27/0001`)
- [x] Invoice history (search, multi-filter, reprint, cancel with reason & full reversals, duplicate as draft, discard drafts)
- [x] Customer management (add/edit/search/archive, profile stats, full ledger, printable statement)
- [x] Basic & safe Backup & Restore (SQLite backup API, integrity check, schema check, pre-restore safety backup, download, history, auto daily backup)
- [x] macOS (`start_mac.command`) and Windows (`start_windows.bat`) launch scripts

### Priority 2 — Additional Functionality
- [x] Live database-backed Dashboard with 8 summary cards, 7-day SVG sales chart, recent transactions & pending payment reminders
- [x] Optional Inventory management (unique tags, HUID, stock summary by category/purity, atomic deduction & cancel restoration, movement history)
- [x] 12 SQL-backed reports with date range filters, CSV export, and A4 print/PDF views
- [x] Advanced filtering on invoices, payments, inventory, and rate history

### Priority 3 — Polish & Enhancements
- [x] Keyboard shortcuts (`F2`, `F4`, `F6`, `F8`, `F9`, `Esc`)
- [x] Responsive sidebar layout for smaller screens, toast notifications, empty states, confirmation dialogs
- [x] Clean offline local SVG icon sprite & bespoke brand mark

## Incomplete / Out-of-Scope Features
- Server-side binary PDF library (e.g., WeasyPrint/ReportLab) is intentionally omitted to avoid native binary setup failures on Windows/macOS; crisp A4 browser Print-to-PDF (`static/css/print.css`) is used offline instead.
- Multi-user role-based permissions (currently single owner account; `users.role` column is ready for extension).
- Barcode/QR label printing for inventory tags.

## Known Bugs
- None found during automated testing and live smoke verification (see test run summary).

## Untested Functionality (Requires Manual Verification)
- Double-click execution of `start_windows.bat` on a physical Windows machine.
- Physical printer paper margin calibration on your specific shop printer (A4 margins can be tweaked in `static/css/print.css`).
- GST treatment for complex scenarios (composition scheme, reverse charge, diamond/gemstone HSN splits, TCS/PAN threshold rules) — must be reviewed by an Indian Chartered Accountant.

## Recommended Next Steps
1. Verify all tax presets and invoice wording with your Chartered Accountant.
2. Test printing a sample invoice to your shop's printer (and Save as PDF).
3. Enter your actual opening metal rates and optionally upload your shop logo in Settings.
4. Set up a weekly habit of downloading a backup to an external pen drive.
5. Future enhancements: multi-staff logins, SMS/WhatsApp receipt share templates (offline text copy), and tag barcode printing.
