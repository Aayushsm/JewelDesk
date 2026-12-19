"""Automated tests for JewelDesk business logic, DB transactions, and backup/restore."""

from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from database import get_conn, init_db
from services.backup_service import create_backup, restore_from_backup, validate_backup_file
from services.calculations import calculate_exchange_item, calculate_invoice, calculate_line_item
from services.formatting import amount_in_words_inr, format_inr, get_financial_year
from services.invoice_service import cancel_invoice, get_invoice_full, save_invoice
from services.payment_service import record_payment
from services.rate_service import get_latest_rates_map, save_rate


class TestJewelDeskCalculations(unittest.TestCase):
    def test_prompt_reference_example_exact(self):
        """Verify the exact Section 22 reference calculation to the paisa."""
        calc = calculate_invoice(
            items_raw=[
                {
                    "product_name": "22K Gold Necklace",
                    "metal_type": "Gold",
                    "purity": "22K",
                    "quantity": 1,
                    "gross_weight": "10",
                    "stone_weight": "1",
                    "other_deduction": "0",
                    "rate_per_gram": "8000",
                    "wastage_percent": "5",
                    "making_charge_type": "per_gram",
                    "making_charge_value": "500",
                    "stone_charges": "1000",
                    "other_charges": "0",
                    "item_discount": "0",
                }
            ],
            exchanges_raw=[
                {
                    "metal_type": "Gold",
                    "description": "Old gold exchange",
                    "gross_weight": "1.250",
                    "deduction_weight": "0",
                    "tested_purity": "100",
                    "base_rate": "8000",
                    "deduction_percent": "0",
                    "additional_deduction": "0",
                }
            ],
            tax_mode="intra",
            cgst_bps=150,
            sgst_bps=150,
            round_off_mode="nearest",
            total_payment_paise=7353300,
        )
        item = calc["items"][0]
        self.assertEqual(item["net_weight_mg"], 9000)
        self.assertEqual(item["metal_value_paise"], 7200000)
        self.assertEqual(item["wastage_amount_paise"], 360000)
        self.assertEqual(item["making_amount_paise"], 450000)
        self.assertEqual(item["stone_charge_paise"], 100000)
        self.assertEqual(calc["taxable_amount_paise"], 8110000)
        self.assertEqual(calc["total_tax_paise"], 243300)
        self.assertEqual(calc["cgst_paise"], 121650)
        self.assertEqual(calc["sgst_paise"], 121650)
        self.assertEqual(calc["total_invoice_paise"], 8353300)
        self.assertEqual(calc["exchange_credit_paise"], 1000000)
        self.assertEqual(calc["final_payable_paise"], 7353300)
        self.assertEqual(calc["balance_due_paise"], 0)
        self.assertEqual(calc["payment_status"], "paid")

    def test_making_charge_modes(self):
        fixed = calculate_line_item({
            "product_name": "Ring", "gross_weight": 5, "rate_per_gram": 7000,
            "making_charge_type": "fixed", "making_charge_value": 1200,
        })
        self.assertEqual(fixed["making_amount_paise"], 120000)

        pct = calculate_line_item({
            "product_name": "Chain", "gross_weight": 10, "rate_per_gram": 8000,
            "making_charge_type": "percent", "making_charge_value": 10,
        })
        self.assertEqual(pct["metal_value_paise"], 8000000)
        self.assertEqual(pct["making_amount_paise"], 800000)

        per_pc = calculate_line_item({
            "product_name": "Nose pin", "quantity": 3, "gross_weight": 1.5,
            "rate_per_gram": 8000, "making_charge_type": "per_piece", "making_charge_value": 250,
        })
        self.assertEqual(per_pc["making_amount_paise"], 75000)

    def test_multiple_items_discount_and_igst(self):
        calc = calculate_invoice(
            items_raw=[
                {"product_name": "A", "gross_weight": 5, "rate_per_gram": 8000, "making_charge_type": "fixed", "making_charge_value": 1000},
                {"product_name": "B", "gross_weight": 2, "rate_per_gram": 8000, "making_charge_type": "fixed", "making_charge_value": 500},
            ],
            bill_discount_type="percent",
            bill_discount_value="10",
            tax_mode="inter",
            igst_bps=300,
            round_off_mode="none",
        )
        # Subtotal = 41000 + 16500 = 57500; 10% discount = 5750; taxable = 51750; IGST 3% = 1552.50
        self.assertEqual(calc["subtotal_paise"], 5750000)
        self.assertEqual(calc["bill_discount_paise"], 575000)
        self.assertEqual(calc["taxable_amount_paise"], 5175000)
        self.assertEqual(calc["igst_paise"], 155250)
        self.assertEqual(calc["cgst_paise"], 0)
        self.assertEqual(calc["total_invoice_paise"], 5330250)

    def test_old_gold_exchange_with_deductions(self):
        ex = calculate_exchange_item({
            "metal_type": "Gold", "description": "Old bangle",
            "gross_weight": 10, "deduction_weight": 0.5,
            "tested_purity": 91.6, "base_rate": 8000,
            "deduction_percent": 2, "additional_deduction": 100,
        })
        # net=9.5g, fine=8.702g, raw=69616.00, 2% ded=1392.32, add ded=100 => 68123.68
        self.assertEqual(ex["net_weight_mg"], 9500)
        self.assertEqual(ex["fine_weight_mg"], 8702)
        self.assertEqual(ex["raw_value_paise"], 6961600)
        self.assertEqual(ex["final_value_paise"], 6812368)

    def test_formatting_and_words(self):
        self.assertEqual(format_inr(12500000), "₹1,25,000.00")
        self.assertEqual(amount_in_words_inr(7353300), "Rupees Seventy Three Thousand Five Hundred Thirty Three Only")
        self.assertEqual(get_financial_year("2026-12-19"), "2026-27")
        self.assertEqual(get_financial_year("2027-02-10"), "2026-27")


class TestJewelDeskPersistence(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test_jeweldesk.db"
        self.backup_dir = Path(self.tmpdir.name) / "backups"
        self.backup_dir.mkdir()
        init_db(self.db_path)

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_end_to_end_billing_inventory_payments_cancel_and_history(self):
        with get_conn(self.db_path) as conn:
            # 1. Save rate
            save_rate(conn, metal_type="Gold", purity="22K", entered_rate_rupees="80000", entered_unit="per_10g")
            rates = get_latest_rates_map(conn)
            self.assertEqual(rates["Gold|22K"], 800000)

            # 2. Add stock item
            cur = conn.execute(
                """
                INSERT INTO inventory_items (
                    tag_number, product_name, category, metal_type, purity,
                    gross_weight_mg, stone_weight_mg, other_deduction_mg, net_weight_mg,
                    quantity, available_quantity, status, created_at, updated_at
                ) VALUES ('TAG-01', 'Gold Bangle', 'Bangles', 'Gold', '22K',
                    10000, 1000, 0, 9000, 1, 1, 'available', '2026-12-19 10:00:00', '2026-12-19 10:00:00')
                """
            )
            inv_item_id = cur.lastrowid

            # 3. Create invoice with split + partial payments (Total 50,000-style check)
            res = save_invoice(
                conn,
                {
                    "action": "finalize",
                    "client_token": "tok-abc-123",
                    "invoice_date": "2026-12-19",
                    "customer_name": "Anita Sharma",
                    "customer_mobile": "9876543210",
                    "create_customer": True,
                    "tax_mode": "intra",
                    "items": [
                        {
                            "inventory_item_id": inv_item_id,
                            "product_name": "Gold Bangle",
                            "metal_type": "Gold",
                            "purity": "22K",
                            "gross_weight": 10,
                            "stone_weight": 1,
                            "rate_per_gram": 8000,
                            "wastage_percent": 5,
                            "making_charge_type": "per_gram",
                            "making_charge_value": 500,
                            "stone_charges": 1000,
                        }
                    ],
                    "payments": [
                        {"method": "Cash", "amount": 20000},
                        {"method": "UPI", "amount": 25000},
                    ],
                },
            )
            inv_id = res["id"]
            self.assertEqual(res["invoice_number"], "JD/2026-27/0001")
            self.assertEqual(res["payment_status"], "partially_paid")

            # Duplicate submission with same token returns existing invoice without duplicating.
            dup = save_invoice(conn, {"action": "finalize", "client_token": "tok-abc-123", "customer_name": "Anita Sharma", "items": []})
            self.assertTrue(dup["duplicate"])
            self.assertEqual(dup["id"], inv_id)

            # Stock deducted and marked sold
            stock = conn.execute("SELECT available_quantity, status FROM inventory_items WHERE id = ?", (inv_item_id,)).fetchone()
            self.assertEqual(stock["available_quantity"], 0)
            self.assertEqual(stock["status"], "sold")

            # Record remaining balance payment
            inv_full = get_invoice_full(conn, inv_id)
            self.assertEqual(inv_full["balance_due_paise"], 8353300 - 4500000)
            pay_res = record_payment(
                conn,
                invoice_id=inv_id,
                amount_paise=inv_full["balance_due_paise"],
                payment_method="Bank Transfer",
                reference_no="UTR998877",
                client_token="pay-tok-1",
            )
            self.assertEqual(pay_res["payment_status"], "paid")
            self.assertEqual(pay_res["balance_due_paise"], 0)

            # Changing metal rate must NOT affect historical invoice
            save_rate(conn, metal_type="Gold", purity="22K", entered_rate_rupees="9500", entered_unit="per_gram")
            after_rate_inv = get_invoice_full(conn, inv_id)
            self.assertEqual(after_rate_inv["items"][0]["rate_paise_per_gram"], 800000)
            self.assertEqual(after_rate_inv["total_invoice_paise"], 8353300)

            # Attempting to double-sell TAG-01 must fail
            with self.assertRaises(ValueError):
                save_invoice(
                    conn,
                    {
                        "action": "finalize",
                        "customer_name": "Second Buyer",
                        "items": [{"inventory_item_id": inv_item_id, "product_name": "Gold Bangle", "gross_weight": 10, "rate_per_gram": 9500}],
                    },
                )

            # Cancel invoice -> restores stock & marks payments reversed, keeps invoice record
            cancel_invoice(conn, inv_id, "Customer returned item")
            stock_after = conn.execute("SELECT available_quantity, status FROM inventory_items WHERE id = ?", (inv_item_id,)).fetchone()
            self.assertEqual(stock_after["available_quantity"], 1)
            self.assertEqual(stock_after["status"], "available")
            cancelled_inv = get_invoice_full(conn, inv_id)
            self.assertEqual(cancelled_inv["status"], "cancelled")
            self.assertTrue(all(p["is_reversed"] == 1 for p in cancelled_inv["payments"]))

    def test_backup_validate_and_restore(self):
        with get_conn(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO customers (customer_code, full_name, mobile, created_at, updated_at)
                VALUES ('CUST-0001', 'Rajesh Mehta', '9800000001', '2026-12-19 10:00:00', '2026-12-19 10:00:00')
                """
            )

        backup_info = create_backup(backup_type="manual", notes="test backup", db_path=self.db_path, dest_dir=self.backup_dir)
        ok, msg = validate_backup_file(backup_info["filepath"])
        self.assertTrue(ok, msg)

        # Mutate live DB after backup
        with get_conn(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO customers (customer_code, full_name, mobile, created_at, updated_at)
                VALUES ('CUST-0002', 'Temp Customer', '9800000002', '2026-12-19 11:00:00', '2026-12-19 11:00:00')
                """
            )

        # Reject invalid/corrupt file
        bad_file = self.backup_dir / "bad.db"
        bad_file.write_text("not a sqlite db", encoding="utf-8")
        ok_bad, _ = validate_backup_file(bad_file)
        self.assertFalse(ok_bad)

        # Restore valid backup -> Temp Customer disappears, Rajesh remains
        res = restore_from_backup(backup_info["filepath"], db_path=self.db_path, backup_dir=self.backup_dir)
        self.assertIsNotNone(res["pre_restore_backup"])
        # Backup must be single portable file (no -wal/-shm sidecars)
        self.assertFalse(Path(backup_info["filepath"] + "-wal").exists())
        self.assertFalse(Path(backup_info["filepath"] + "-shm").exists())
        with get_conn(self.db_path) as conn:
            names = [r["full_name"] for r in conn.execute("SELECT full_name FROM customers ORDER BY id").fetchall()]
            self.assertEqual(names, ["Rajesh Mehta"])
            # Pre-restore safety backup entry must be preserved inside restored DB backup_logs
            pre_logs = conn.execute("SELECT filename FROM backup_logs WHERE backup_type = 'pre_restore'").fetchall()
            self.assertTrue(any(r["filename"] == res["pre_restore_backup"] for r in pre_logs))

    def test_overpayment_caps_ledger_and_tracks_change(self):
        with get_conn(self.db_path) as conn:
            res = save_invoice(
                conn,
                {
                    "action": "finalize",
                    "invoice_date": "2026-12-19",
                    "customer_name": "Meera Joshi",
                    "tax_mode": "exempt",
                    "items": [{"product_name": "Silver Coin", "metal_type": "Silver", "purity": "999", "gross_weight": 10, "rate_per_gram": 100}],
                    "payments": [{"method": "Cash", "amount": 1500}],  # Payable ₹1,000, tendered ₹1,500
                },
            )
            inv = get_invoice_full(conn, res["id"])
            self.assertEqual(inv["final_payable_paise"], 100000)
            self.assertEqual(inv["amount_paid_paise"], 100000)
            self.assertEqual(inv["change_returned_paise"], 50000)
            self.assertEqual(inv["payments"][0]["amount_paise"], 100000)  # Net applied, NOT tendered!

    def test_backdated_rate_does_not_override_newer_effective_date(self):
        with get_conn(self.db_path) as conn:
            save_rate(conn, metal_type="Gold", purity="22K", entered_rate_rupees="8200", entered_unit="per_gram", effective_date="2026-12-19")
            save_rate(conn, metal_type="Gold", purity="22K", entered_rate_rupees="7900", entered_unit="per_gram", effective_date="2026-12-15")
            rates = get_latest_rates_map(conn)
            self.assertEqual(rates["Gold|22K"], 820000)

    def test_invoice_number_mid_year_jump_and_new_fy_rollover(self):
        from database import set_setting
        with get_conn(self.db_path) as conn:
            r1 = save_invoice(conn, {
                "action": "finalize", "invoice_date": "2026-12-19", "customer_name": "A",
                "items": [{"product_name": "Ring", "gross_weight": 1, "rate_per_gram": 8000}],
            })
            self.assertEqual(r1["invoice_number"], "JD/2026-27/0001")
            # Manual mid-year jump in settings to 50 for FY 2026-27
            set_setting(conn, "invoice_next_seq", "50")
            set_setting(conn, "invoice_next_seq_fy", "2026-27")
            r2 = save_invoice(conn, {
                "action": "finalize", "invoice_date": "2026-12-20", "customer_name": "B",
                "items": [{"product_name": "Ring", "gross_weight": 1, "rate_per_gram": 8000}],
            })
            self.assertEqual(r2["invoice_number"], "JD/2026-27/0050")
            # Next financial year (April 2027) rolls over cleanly to 0001
            r3 = save_invoice(conn, {
                "action": "finalize", "invoice_date": "2027-04-02", "customer_name": "C",
                "items": [{"product_name": "Ring", "gross_weight": 1, "rate_per_gram": 8000}],
            })
            self.assertEqual(r3["invoice_number"], "JD/2027-28/0001")

    def test_excess_exchange_credit_tracked(self):
        calc = calculate_invoice(
            items_raw=[{"product_name": "Ring", "gross_weight": 2, "rate_per_gram": 8000}],
            exchanges_raw=[{"metal_type": "Gold", "description": "Heavy chain", "gross_weight": 5, "tested_purity": 100, "base_rate": 8000}],
            tax_mode="intra", cgst_bps=150, sgst_bps=150, round_off_mode="nearest",
        )
        # Invoice total = 16000 + 480 = 16480; Exchange = 40000 => Payable 0, Excess 23520
        self.assertEqual(calc["final_payable_paise"], 0)
        self.assertEqual(calc["exchange_excess_paise"], 2352000)


if __name__ == "__main__":
    unittest.main()
