"""Tests for Admin/Staff access, customer inline update, tags/labels, and pending stock."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import database
from services.label_codes import _CODE128_PATTERNS, _build_qr_matrix, code128_encode_values, code128_svg, qr_svg
from services.rate_service import save_rate
from services.security import hash_password


class TestLabelCodes(unittest.TestCase):
    def test_code128_bar_widths_and_svg(self):
        vals = code128_encode_values("PD0001")
        self.assertEqual(vals[0], 104)  # Start B
        self.assertEqual(vals[-1], 106)  # Stop
        for v in vals[:-1]:
            self.assertEqual(sum(int(ch) for ch in _CODE128_PATTERNS[v]), 11)
        self.assertEqual(sum(int(ch) for ch in _CODE128_PATTERNS[vals[-1]]), 13)
        svg = code128_svg("PD0001")
        self.assertIn("<svg", svg)
        self.assertIn("<rect", svg)

    def test_qr_matrix_structure_and_svg(self):
        for payload in ("PD0001", "BR0002-22K-HUID889977", "https://jeweldesk.local/PD0001"):
            m = _build_qr_matrix(payload)
            n = len(m)
            self.assertEqual(n, len(m[0]))
            self.assertEqual((n - 17) % 4, 0)
            # Verify top-left finder outer border is all dark (1)
            for i in range(7):
                self.assertEqual(m[0][i], 1)
                self.assertEqual(m[6][i], 1)
                self.assertEqual(m[i][0], 1)
                self.assertEqual(m[i][6], 1)
            # Dark module at (n - 8, 8)
            self.assertEqual(m[n - 8][8], 1)
            svg = qr_svg(payload)
            self.assertIn("<svg", svg)
            self.assertIn("<path", svg)


class TestNewFeaturesIntegration(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test.db"
        self.patcher = patch.object(database, "DB_PATH", self.db_path)
        self.patcher.start()
        database.init_db(self.db_path)

        # Create app in testing mode (disables auto-backup)
        from app import create_app

        self.app = create_app({"TESTING": True})
        self.client = self.app.test_client()

        now = database.now_iso()
        with database.get_conn(self.db_path) as conn:
            conn.execute(
                "INSERT INTO users (username, display_name, password_hash, role, is_active, created_at, updated_at) VALUES (?, ?, ?, 'owner', 1, ?, ?)",
                ("admin", "Owner Admin", hash_password("admin123"), now, now),
            )
            conn.execute(
                "INSERT INTO users (username, display_name, password_hash, role, is_active, created_at, updated_at) VALUES (?, ?, ?, 'staff', 1, ?, ?)",
                ("rahul", "Rahul Staff", hash_password("staff123"), now, now),
            )
            conn.execute(
                "INSERT INTO customers (customer_code, full_name, mobile, address, gstin, pan, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ("CUST-0001", "Meera Sharma", "9876543210", "Old Addr", "", "", now, now),
            )
            conn.execute(
                """
                INSERT INTO inventory_items (
                    tag_number, product_name, category, metal_type, purity,
                    gross_weight_mg, stone_weight_mg, other_deduction_mg, net_weight_mg,
                    quantity, available_quantity, default_making_type, default_making_value_paise,
                    default_wastage_bps, default_stone_charge_paise, hsn_code, huid, status, created_at, updated_at
                ) VALUES ('PD0001', 'Pandel', 'Pendant', 'Gold', '22K', 2350, 0, 0, 2350, 1, 1, 'per_gram', 50000, 500, 0, '7113', '123456', 'available', ?, ?)
                """,
                (now, now),
            )
            save_rate(conn, metal_type="Gold", purity="22K", entered_rate_rupees="8000", entered_unit="per_gram")

    def tearDown(self):
        self.patcher.stop()
        self.tmpdir.cleanup()

    def _csrf(self) -> str:
        with self.client.session_transaction() as sess:
            token = sess.get("_csrf_token")
            if not token:
                token = "test-csrf-token"
                sess["_csrf_token"] = token
            return token

    def _login(self, username: str, password: str):
        tok = self._csrf()
        return self.client.post(
            "/login",
            data={"username": username, "password": password, "_csrf_token": tok},
            follow_redirects=False,
        )

    def test_staff_and_admin_access_control(self):
        # Staff login redirects to /billing
        resp = self._login("rahul", "staff123")
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp.location.endswith("/billing"))

        # Staff can access billing, customers, inventory, tags, rates (view), invoices, payments
        for path in ("/billing", "/customers", "/inventory", "/tags", "/rates", "/invoices", "/payments"):
            r = self.client.get(path)
            self.assertEqual(r.status_code, 200, f"Staff should access {path}")

        # Staff is blocked from admin pages
        for path in ("/settings", "/reports", "/backup"):
            r = self.client.get(path, follow_redirects=False)
            self.assertEqual(r.status_code, 302, f"Staff should be blocked from {path}")
            self.assertTrue(r.location.endswith("/billing"))

        # Staff is redirected from / (dashboard) to /billing
        r_dash = self.client.get("/", follow_redirects=False)
        self.assertEqual(r_dash.status_code, 302)
        self.assertTrue(r_dash.location.endswith("/billing"))

        # Staff cannot update rates or save inventory
        tok = self._csrf()
        r_rate = self.client.post("/rates/save", data={"_csrf_token": tok, "metal_type": "Gold", "purity": "22K", "rate": "9000"})
        self.assertEqual(r_rate.status_code, 302)
        r_inv = self.client.post("/inventory/save", data={"_csrf_token": tok, "tag_number": "X1", "product_name": "Test"})
        self.assertEqual(r_inv.status_code, 302)

        # Log out and log in as Admin
        self.client.post("/logout", data={"_csrf_token": tok})
        resp_admin = self._login("admin", "admin123")
        self.assertEqual(resp_admin.status_code, 302)
        self.assertTrue(resp_admin.location.endswith("/"))
        for path in ("/", "/settings", "/reports", "/backup", "/tags"):
            self.assertEqual(self.client.get(path).status_code, 200)

        # Admin disables staff; staff can no longer log in
        tok = self._csrf()
        with database.get_conn(self.db_path) as conn:
            staff_id = conn.execute("SELECT id FROM users WHERE username='rahul'").fetchone()["id"]
        self.client.post(f"/settings/users/{staff_id}/toggle-active", data={"_csrf_token": tok})
        self.client.post("/logout", data={"_csrf_token": tok})
        r_disabled = self._login("rahul", "staff123")
        self.assertEqual(r_disabled.status_code, 200)
        self.assertIn(b"disabled", r_disabled.data.lower())

    def test_update_customer_inline_during_billing(self):
        self._login("rahul", "staff123")
        tok = self._csrf()
        with database.get_conn(self.db_path) as conn:
            cid = conn.execute("SELECT id FROM customers WHERE customer_code='CUST-0001'").fetchone()["id"]

        res = self.client.post(
            f"/api/customers/{cid}/update",
            json={
                "full_name": "Meera S. Patel",
                "mobile": "9998887776",
                "address": "MG Road, Pune",
                "gstin": "27abcde1234f1z5",
                "pan": "abcde1234f",
            },
            headers={"X-CSRF-Token": tok},
        )
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["customer"]["full_name"], "Meera S. Patel")
        self.assertEqual(data["customer"]["gstin"], "27ABCDE1234F1Z5")

        with database.get_conn(self.db_path) as conn:
            row = conn.execute("SELECT * FROM customers WHERE id=?", (cid,)).fetchone()
            self.assertEqual(row["mobile"], "9998887776")
            self.assertEqual(row["address"], "MG Road, Pune")

    def test_tags_page_barcode_and_qr_with_price(self):
        self._login("admin", "admin123")
        with database.get_conn(self.db_path) as conn:
            item_id = conn.execute("SELECT id FROM inventory_items WHERE tag_number='PD0001'").fetchone()["id"]

        r_bar = self.client.get(f"/tags?ids={item_id}&code_type=barcode&show_price=1&stock=tail_tag")
        self.assertEqual(r_bar.status_code, 200)
        self.assertIn(b"PD0001", r_bar.data)
        self.assertIn(b"label-barcode-svg", r_bar.data)
        self.assertIn(b"G 2.350 N 2.350", r_bar.data)
        self.assertIn(b"123456", r_bar.data)
        self.assertIn("₹".encode("utf-8"), r_bar.data)

        r_qr = self.client.get(f"/tags?ids={item_id}&code_type=qr&stock=tail_tag")
        self.assertEqual(r_qr.status_code, 200)
        self.assertIn(b"label-qr-svg", r_qr.data)

    def test_sold_but_not_yet_in_stock_all_three_resolutions(self):
        self._login("rahul", "staff123")
        tok = self._csrf()

        # Finalize bill with 3 unlinked items marked "add_later"
        res = self.client.post(
            "/api/billing/save",
            json={
                "action": "finalize",
                "customer_name": "Test Buyer",
                "is_walk_in": False,
                "tax_mode": "intra",
                "items": [
                    {
                        "product_name": "Pandel A",
                        "metal_type": "Gold",
                        "purity": "22K",
                        "gross_weight": "1.220",
                        "rate_per_gram": "8000",
                        "stock_mode": "add_later",
                    },
                    {
                        "product_name": "Pandel B",
                        "metal_type": "Gold",
                        "purity": "22K",
                        "gross_weight": "2.350",
                        "rate_per_gram": "8000",
                        "stock_mode": "add_later",
                    },
                    {
                        "product_name": "Chain C",
                        "metal_type": "Gold",
                        "purity": "22K",
                        "gross_weight": "5.000",
                        "rate_per_gram": "8000",
                        "stock_mode": "add_later",
                    },
                ],
                "payments": [],
            },
            headers={"X-CSRF-Token": tok},
        )
        self.assertEqual(res.status_code, 200)

        with database.get_conn(self.db_path) as conn:
            pend = [dict(r) for r in conn.execute("SELECT * FROM pending_stock_items WHERE status='pending' ORDER BY id ASC").fetchall()]
            inv_id = conn.execute("SELECT id FROM inventory_items WHERE tag_number='PD0001'").fetchone()["id"]
        self.assertEqual(len(pend), 3)

        # Billing page shows the banner
        page = self.client.get("/billing")
        self.assertIn(b"Sold but not yet in stock records", page.data)
        self.assertIn(b'<span id="pendingStockCount">3</span>', page.data)

        # 1. Add details to stock
        r1 = self.client.post(
            f"/api/billing/pending-stock/{pend[0]['id']}/add",
            json={"tag_number": "PD0099", "product_name": "Pandel A", "supplier_name": "Local Karigar"},
            headers={"X-CSRF-Token": tok},
        )
        self.assertEqual(r1.status_code, 200)
        with database.get_conn(self.db_path) as conn:
            it = conn.execute("SELECT status, available_quantity FROM inventory_items WHERE tag_number='PD0099'").fetchone()
            self.assertEqual(it["status"], "sold")
            self.assertEqual(it["available_quantity"], 0)

        # 2. Match existing stock code (PD0001)
        r2 = self.client.post(
            f"/api/billing/pending-stock/{pend[1]['id']}/match",
            json={"inventory_item_id": inv_id},
            headers={"X-CSRF-Token": tok},
        )
        self.assertEqual(r2.status_code, 200)
        with database.get_conn(self.db_path) as conn:
            it2 = conn.execute("SELECT status, available_quantity FROM inventory_items WHERE id=?", (inv_id,)).fetchone()
            self.assertEqual(it2["status"], "sold")
            self.assertEqual(it2["available_quantity"], 0)

        # 3. Dismiss (No stock effect)
        r3 = self.client.post(
            f"/api/billing/pending-stock/{pend[2]['id']}/dismiss",
            json={},
            headers={"X-CSRF-Token": tok},
        )
        self.assertEqual(r3.status_code, 200)

        with database.get_conn(self.db_path) as conn:
            left = conn.execute("SELECT COUNT(*) AS cnt FROM pending_stock_items WHERE status='pending'").fetchone()["cnt"]
            self.assertEqual(left, 0)

    def test_auto_generated_tag_numbers(self):
        self._login("admin", "admin123")
        tok = self._csrf()

        # Bracelet -> BR0001
        r1 = self.client.get("/api/inventory/next-tag?category=Bracelet&product_name=Gold+Bracelet")
        self.assertEqual(r1.get_json()["tag_number"], "BR0001")

        # Pendant -> PD0002 (PD0001 already exists from setUp)
        r2 = self.client.get("/api/inventory/next-tag?category=Pendant&product_name=Pandel")
        self.assertEqual(r2.get_json()["tag_number"], "PD0002")

        # Other with Pandel in name -> PD0002
        r3 = self.client.get("/api/inventory/next-tag?category=Other&product_name=Gold+Pandel")
        self.assertEqual(r3.get_json()["tag_number"], "PD0002")

        # Saving a new stock item with blank tag auto-generates BR0001
        resp = self.client.post(
            "/inventory/save",
            data={
                "_csrf_token": tok,
                "tag_number": "",
                "product_name": "Fancy Bracelet",
                "category": "Bracelet",
                "metal_type": "Gold",
                "purity": "22K",
                "gross_weight": "10.000",
                "stone_weight": "0",
                "other_deduction": "0",
                "quantity": "1",
            },
            follow_redirects=False,
        )
        self.assertEqual(resp.status_code, 302)
        with database.get_conn(self.db_path) as conn:
            row = conn.execute("SELECT tag_number FROM inventory_items WHERE product_name='Fancy Bracelet'").fetchone()
            self.assertEqual(row["tag_number"], "BR0001")

        # Next Bracelet tag increments to BR0002
        r4 = self.client.get("/api/inventory/next-tag?category=Bracelet&product_name=Another+Bracelet")
        self.assertEqual(r4.get_json()["tag_number"], "BR0002")

    def test_vendor_fields_and_invoice_print_layout(self):
        self._login("admin", "admin123")
        tok = self._csrf()

        # 1. Stock save stores vendor wastage & vendor making (type + value)
        resp = self.client.post(
            "/inventory/save",
            data={
                "_csrf_token": tok,
                "tag_number": "",
                "product_name": "Vendor Ring",
                "category": "Ring",
                "metal_type": "Gold",
                "purity": "22K",
                "gross_weight": "5.000",
                "stone_weight": "0",
                "other_deduction": "0",
                "quantity": "1",
                "vendor_wastage_percent": "3.25",
                "vendor_making_type": "percent",
                "vendor_making_value": "4.50",
            },
            follow_redirects=False,
        )
        self.assertEqual(resp.status_code, 302)
        with database.get_conn(self.db_path) as conn:
            row = conn.execute("SELECT * FROM inventory_items WHERE product_name='Vendor Ring'").fetchone()
            self.assertEqual(row["vendor_wastage_bps"], 325)
            self.assertEqual(row["vendor_making_type"], "percent")
            self.assertEqual(row["vendor_making_value_paise"], 450)

        # 2. Billing persists vendor_code on invoice_items
        res = self.client.post(
            "/api/billing/save",
            json={
                "action": "finalize",
                "customer_name": "Print Test Buyer",
                "tax_mode": "intra",
                "items": [
                    {
                        "product_name": "Gold Ring",
                        "metal_type": "Gold",
                        "purity": "22K",
                        "gross_weight": "5.000",
                        "rate_per_gram": "8000",
                        "wastage_percent": "5",
                        "making_charge_type": "per_gram",
                        "making_charge_value": "500",
                        "vendor_code": "vnd-77",
                        "stock_mode": "none",
                    }
                ],
                "payments": [],
            },
            headers={"X-CSRF-Token": tok},
        )
        self.assertEqual(res.status_code, 200)
        inv_id = res.get_json()["id"]
        with database.get_conn(self.db_path) as conn:
            it_row = conn.execute("SELECT vendor_code FROM invoice_items WHERE invoice_id=?", (inv_id,)).fetchone()
            self.assertEqual(it_row["vendor_code"], "VND-77")

        # 3. Print invoice hides Wastage column and Metal Value / Making Charges / Subtotal rows
        pr = self.client.get(f"/invoices/{inv_id}/print")
        self.assertEqual(pr.status_code, 200)
        self.assertNotIn(b'<th class="r">Wastage</th>', pr.data)
        self.assertNotIn(b"<td>Metal Value</td>", pr.data)
        self.assertNotIn(b"<td>Making Charges</td>", pr.data)
        self.assertNotIn(b"<strong>Subtotal</strong>", pr.data)
        self.assertIn(b"<strong>Taxable Value</strong>", pr.data)
        self.assertIn(b"Final Payable", pr.data)

    def test_urd_purchase_create_print_and_cancel(self):
        # Staff can access and create a URD purchase
        self._login("rahul", "staff123")
        tok = self._csrf()
        self.assertEqual(self.client.get("/urd").status_code, 200)

        resp = self.client.post(
            "/urd/save",
            data={
                "_csrf_token": tok,
                "purchase_date": "2027-01-01",
                "seller_name": "Sunita Devi",
                "seller_mobile": "9876540001",
                "seller_id_proof": "ABCDE1234F",
                "metal_type": "Gold",
                "description": "Old 22K bangles",
                "gross_weight": "10.000",
                "deduction_weight": "0.500",
                "tested_purity": "91.6",
                "base_rate": "8000",
                "deduction_percent": "2",
                "additional_deduction": "0",
                "payment_method": "UPI",
                "reference_no": "UTR123456",
            },
            follow_redirects=False,
        )
        self.assertEqual(resp.status_code, 302)
        with database.get_conn(self.db_path) as conn:
            row = conn.execute("SELECT * FROM urd_purchases WHERE seller_name='Sunita Devi'").fetchone()
            self.assertIsNotNone(row)
            self.assertTrue(row["purchase_number"].startswith("URD/"))
            self.assertEqual(row["payment_method"], "UPI")
            self.assertEqual(row["status"], "completed")
            urd_id = row["id"]

        # Voucher print renders cleanly
        v = self.client.get(f"/urd/{urd_id}/print")
        self.assertEqual(v.status_code, 200)
        self.assertIn(b"Sunita Devi", v.data)
        self.assertIn(b"URD Purchase Voucher", v.data)

        # Staff cannot cancel; Admin can
        self.client.post(f"/urd/{urd_id}/cancel", data={"_csrf_token": tok, "reason": "Mistake"})
        with database.get_conn(self.db_path) as conn:
            self.assertEqual(conn.execute("SELECT status FROM urd_purchases WHERE id=?", (urd_id,)).fetchone()["status"], "completed")

        self.client.post("/logout", data={"_csrf_token": tok})
        self._login("admin", "admin123")
        tok = self._csrf()
        self.client.post(f"/urd/{urd_id}/cancel", data={"_csrf_token": tok, "reason": "Duplicate"})
        with database.get_conn(self.db_path) as conn:
            self.assertEqual(conn.execute("SELECT status FROM urd_purchases WHERE id=?", (urd_id,)).fetchone()["status"], "cancelled")

    def test_edit_finalized_invoice_keeps_number_and_restores_stock(self):
        self._login("admin", "admin123")
        tok = self._csrf()
        with database.get_conn(self.db_path) as conn:
            inv_item_id = conn.execute("SELECT id FROM inventory_items WHERE tag_number='PD0001'").fetchone()["id"]

        # Finalize invoice selling PD0001
        r1 = self.client.post(
            "/api/billing/save",
            json={
                "action": "finalize",
                "customer_name": "Kiran Mehta",
                "tax_mode": "intra",
                "items": [{
                    "inventory_item_id": inv_item_id,
                    "product_name": "Pandel",
                    "product_code": "PD0001",
                    "metal_type": "Gold",
                    "purity": "22K",
                    "gross_weight": "2.350",
                    "rate_per_gram": "8000",
                }],
                "payments": [{"method": "Cash", "amount": "10000"}],
            },
            headers={"X-CSRF-Token": tok},
        )
        self.assertEqual(r1.status_code, 200)
        inv_id = r1.get_json()["id"]
        orig_no = r1.get_json()["invoice_number"]
        with database.get_conn(self.db_path) as conn:
            self.assertEqual(conn.execute("SELECT status FROM inventory_items WHERE id=?", (inv_item_id,)).fetchone()["status"], "sold")

        # Edit finalized invoice: unlink PD0001, change item/payment
        r2 = self.client.post(
            "/api/billing/save",
            json={
                "action": "finalize",
                "edit_invoice_id": inv_id,
                "customer_name": "Kiran M. Mehta",
                "tax_mode": "intra",
                "items": [{
                    "product_name": "Gold Ring",
                    "metal_type": "Gold",
                    "purity": "22K",
                    "gross_weight": "4.000",
                    "rate_per_gram": "8000",
                    "stock_mode": "none",
                }],
                "payments": [{"method": "UPI", "amount": "15000", "reference_no": "UPI999"}],
            },
            headers={"X-CSRF-Token": tok},
        )
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.get_json()["invoice_number"], orig_no)

        with database.get_conn(self.db_path) as conn:
            self.assertEqual(conn.execute("SELECT status, available_quantity FROM inventory_items WHERE id=?", (inv_item_id,)).fetchone()["status"], "available")
            inv = conn.execute("SELECT customer_name, amount_paid_paise FROM invoices WHERE id=?", (inv_id,)).fetchone()
            self.assertEqual(inv["customer_name"], "Kiran M. Mehta")
            self.assertEqual(inv["amount_paid_paise"], 1500000)
            active_pays = conn.execute("SELECT * FROM payments WHERE invoice_id=? AND is_reversed=0", (inv_id,)).fetchall()
            self.assertEqual(len(active_pays), 1)
            self.assertEqual(active_pays[0]["payment_method"], "UPI")

        # Staff cannot edit finalized invoice
        self.client.post("/logout", data={"_csrf_token": tok})
        self._login("rahul", "staff123")
        tok = self._csrf()
        r_staff = self.client.get(f"/billing?edit_invoice_id={inv_id}", follow_redirects=False)
        self.assertEqual(r_staff.status_code, 302)

    def test_stock_photo_upload_and_billing_wheel_guard(self):
        import io
        self._login("admin", "admin123")
        tok = self._csrf()
        # Valid minimal 1x1 PNG bytes
        png_bytes = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc\x00\x01"
            b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        resp = self.client.post(
            "/inventory/save",
            data={
                "_csrf_token": tok,
                "tag_number": "",
                "product_name": "Photo Chain",
                "category": "Chain",
                "metal_type": "Gold",
                "purity": "22K",
                "gross_weight": "6.000",
                "photo": (io.BytesIO(png_bytes), "chain.png"),
            },
            content_type="multipart/form-data",
            follow_redirects=False,
        )
        self.assertEqual(resp.status_code, 302)
        with database.get_conn(self.db_path) as conn:
            row = conn.execute("SELECT photo_filename FROM inventory_items WHERE product_name='Photo Chain'").fetchone()
            self.assertTrue(row["photo_filename"].endswith(".png"))
            saved_name = row["photo_filename"]
        # Clean uploaded test file afterwards
        from config import UPLOADS_DIR
        saved_path = UPLOADS_DIR / saved_name
        try:
            self.assertIn(saved_name.encode(), self.client.get("/inventory").data)
            self.assertEqual(self.client.get(f"/uploads/{saved_name}").status_code, 200)
        finally:
            if saved_path.exists():
                saved_path.unlink()

        # Verify wheel scroll guard exists in billing.js
        js_text = (ROOT / "static" / "js" / "billing.js").read_text(encoding="utf-8")
        self.assertIn('"wheel"', js_text)
        self.assertIn('target.type === "number"', js_text)

    def test_item_wise_inventory_report_filters_chart_and_excel_columns(self):
        self._login("admin", "admin123")
        tok = self._csrf()
        # Add a Bracelet item with purchase cost and a Ring item with 18K purity
        self.client.post(
            "/inventory/save",
            data={
                "_csrf_token": tok, "tag_number": "BR0001", "product_name": "Gold Bracelet",
                "category": "Bracelet", "metal_type": "Gold", "purity": "22K",
                "gross_weight": "10.000", "quantity": "2", "purchase_cost": "100000",
            },
        )
        self.client.post(
            "/inventory/save",
            data={
                "_csrf_token": tok, "tag_number": "RG0001", "product_name": "Diamond Ring",
                "category": "Ring", "metal_type": "Gold", "purity": "18K",
                "gross_weight": "4.000", "quantity": "1",
            },
        )

        # Default /reports opens Item-wise Inventory with Excel-style columns & chart
        r_def = self.client.get("/reports")
        self.assertEqual(r_def.status_code, 200)
        self.assertIn(b"<th>Particulars</th>", r_def.data)
        self.assertIn(b'<th class="num">Pcs</th>', r_def.data)
        self.assertIn(b'<th class="num">Wt (g)</th>', r_def.data)
        self.assertIn(b"Visual Tabular Chart", r_def.data)
        self.assertIn(b"Bracelet", r_def.data)
        self.assertIn(b"Ring", r_def.data)

        # Filter by category=Bracelet & purity=22K excludes Ring
        r_filt = self.client.get("/reports?type=inventory&category=Bracelet&purity=22K")
        self.assertEqual(r_filt.status_code, 200)
        self.assertIn(b"1,00,000.00", r_filt.data)
        self.assertNotIn(b"Diamond Ring", r_filt.data)

        # CSV export uses Stock Report / Particulars / Pcs / Wt / Amt header
        r_csv = self.client.get("/reports/export?type=inventory&category=Bracelet")
        self.assertEqual(r_csv.status_code, 200)
        self.assertIn(b"Particulars,Pcs,Wt (g),Amt (INR)", r_csv.data)
        self.assertIn(b"Bracelet,2,10.000,100000.00", r_csv.data)

        # Print view uses Particulars / Pcs / Wt (g) / Amt
        r_pr = self.client.get("/reports/print?type=inventory&category=Bracelet")
        self.assertEqual(r_pr.status_code, 200)
        self.assertIn(b"<th>Particulars</th>", r_pr.data)
        self.assertIn(b"<th>Pcs</th>".replace(b"<th>", b'<th class="r">'), r_pr.data)

    def test_whatsapp_wa_me_cta_in_invoice_preview(self):
        self._login("admin", "admin123")
        tok = self._csrf()
        res = self.client.post(
            "/api/billing/save",
            json={
                "action": "finalize",
                "customer_name": "Priya Nair",
                "customer_mobile": "98765 43210",
                "tax_mode": "intra",
                "items": [{
                    "product_name": "Gold Chain",
                    "metal_type": "Gold",
                    "purity": "22K",
                    "gross_weight": "5.000",
                    "rate_per_gram": "8000",
                    "stock_mode": "none",
                }],
                "payments": [],
            },
            headers={"X-CSRF-Token": tok},
        )
        inv_id = res.get_json()["id"]
        pr = self.client.get(f"/invoices/{inv_id}/print")
        self.assertEqual(pr.status_code, 200)
        self.assertIn(b"https://wa.me/919876543210?text=", pr.data)
        self.assertIn(b"Send on WhatsApp", pr.data)
        self.assertIn(b"Priya%20Nair", pr.data)

    def test_first_launch_setup_renders_and_creates_owner(self):
        # Simulate fresh install with zero users
        with database.get_conn(self.db_path) as conn:
            conn.execute("DELETE FROM users")

        # Hitting / or /login redirects to /setup, and GET /setup returns 200 (never 500)
        r_root = self.client.get("/", follow_redirects=True)
        self.assertEqual(r_root.status_code, 200)
        self.assertIn(b"First-Time Setup", r_root.data)

        r_setup = self.client.get("/setup")
        self.assertEqual(r_setup.status_code, 200)

        # Complete setup and verify owner lands on dashboard with Admin role
        tok = self._csrf()
        r_post = self.client.post(
            "/setup",
            data={
                "_csrf_token": tok,
                "shop_name": "Fresh Shop",
                "shop_phone": "9999999999",
                "shop_address": "Main Rd",
                "shop_state": "Maharashtra",
                "invoice_prefix": "FS",
                "display_name": "Owner",
                "username": "owner1",
                "password": "password123",
                "confirm_password": "password123",
            },
            follow_redirects=False,
        )
        self.assertEqual(r_post.status_code, 302)
        self.assertTrue(r_post.location.endswith("/"))
        with self.client.session_transaction() as sess:
            self.assertEqual(sess.get("role"), "owner")


if __name__ == "__main__":
    unittest.main()
