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


if __name__ == "__main__":
    unittest.main()
