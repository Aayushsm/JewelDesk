# JewelDesk — Offline Jewellery Shop Billing & Management

JewelDesk is a lightweight, fast, completely offline jewellery shop billing and management application built for everyday commercial use in India.

- **Local-only:** Runs on `http://127.0.0.1:5001` with a permanent local SQLite database (`data/jeweldesk.db`).
- **Offline after setup:** Zero CDNs, zero online fonts, zero paid APIs, zero cloud sync.
- **Indian jewellery ready:** Gross/stone/net weight (3 decimals), purity-specific daily gold & silver rates, wastage %, making charges (fixed, per gram, %, per piece), old metal exchange credit, editable GST (default 3%: 1.5% CGST + 1.5% SGST or 3% IGST), Indian currency formatting (`₹1,25,000.00`), amount in words (Crore/Lakh), A4 print/PDF invoices, and financial-year numbering (`JD/2026-27/0001`).

> **Important Tax Disclaimer:** Default GST settings (3%: 1.5% CGST + 1.5% SGST for intra-state, 3% IGST for inter-state) and default HSN codes (`7113` gold, `7114` silver) are **editable presets only**. Old metal exchange credit is kept separate from taxable sale value by default. Consult an Indian Chartered Accountant to verify GST rules, HSN codes, and invoice format requirements for your specific business before commercial deployment.

---

## Requirements

- **Python 3.10 or newer** (Python 3.11 / 3.12 / 3.13 recommended)
- **Operating System:** macOS or Windows 10/11
- Any modern web browser (Safari, Chrome, Edge, Firefox)

---

## One-Time Installation

### macOS

1. Open **Terminal** and go to the `JewelDesk` folder:
   ```bash
   cd /path/to/JewelDesk
   ```
2. Create a Python virtual environment:
   ```bash
   python3 -m venv .venv
   ```
3. Activate it:
   ```bash
   source .venv/bin/activate
   ```
4. Install the single dependency (`Flask`):
   ```bash
   pip install -r requirements.txt
   ```
5. Make the macOS launcher executable (only once):
   ```bash
   chmod +x start_mac.command
   ```
6. Double-click **`start_mac.command`** (or run `./start_mac.command`). Your browser will open automatically at `http://127.0.0.1:5001`.

### Windows

1. Open **Command Prompt** inside the `JewelDesk` folder.
2. Create a Python virtual environment:
   ```bat
   python -m venv .venv
   ```
3. Activate it:
   ```bat
   .venv\Scripts\activate
   ```
4. Install the dependency:
   ```bat
   pip install -r requirements.txt
   ```
5. Double-click **`Create_Desktop_Shortcut_Windows.bat`** (only once) to place a **JewelDesk** icon (with the diamond logo) on your Windows Desktop.
6. From then on, double-click the **JewelDesk** Desktop icon — it launches silently (no black Command Prompt window) and opens `http://127.0.0.1:5001` in your browser. *(You can also double-click **`start_windows.bat`** anytime if you prefer seeing the console log window.)*

---

## First Launch

On first launch, JewelDesk automatically creates the database (`data/jeweldesk.db`) and opens the **First-Time Setup** screen where you enter:
- Your shop name, phone, address, state, GSTIN (optional), logo (optional), and invoice prefix.
- Your personal owner username and password (**there is no default hardcoded password**).

---

## Everyday Usage Tips

- **Keyboard Shortcuts:**
  - `F2` — Open New Bill
  - `F4` — Search Customer (on billing screen)
  - `F6` — Add Item to Bill
  - `F8` — Save Bill
  - `F9` — Save & Print Invoice
  - `Esc` — Close open dialogs / dropdowns
- **Saving PDF Invoices:** Open any invoice preview and click **Print / Save as PDF**, then choose **Save as PDF** as the printer destination in your browser.
- **Backing Up to Pen Drive / External Hard Disk:**
  1. Go to **Backup & Restore** in the sidebar.
  2. Click **Create Backup Now** (JewelDesk also creates one automatic daily backup when launched).
  3. Click **Download** on the newest `.db` file (for example `JewelDesk_Backup_2026-12-19_180000.db`).
  4. Copy that `.db` file onto your USB pen drive or external hard disk.
  5. Keep at least two backup copies in different locations.
- **Updating JewelDesk Safely:** Never delete the `data/` or `backups/` folders when updating code files.

---

## Troubleshooting

- **"Virtual environment not found (.venv)":** Complete the one-time installation steps above inside the `JewelDesk` folder.
- **macOS says `start_mac.command` cannot be opened because it is from an unidentified developer:** Right-click the file → click **Open** → click **Open** again.
- **Port 5001 already in use:** If JewelDesk is already running, simply open `http://127.0.0.1:5001` in your browser. If another app uses port 5001, close that app or set `JEWELDESK_PORT=5002` before running `app.py`.
- **Forgot password / unexpected error:** Check `logs/jeweldesk.log` for diagnostic messages (no passwords or customer details are logged).

---

## Running Automated Tests

```bash
source .venv/bin/activate   # On Windows: .venv\Scripts\activate
python -m unittest discover -s tests -v
```
