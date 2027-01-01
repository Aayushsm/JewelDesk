"""Decimal-safe jewellery billing, exchange, tax, and summary calculations.

All persisted values use exact integers:
  - Monetary amounts and rates: integer paise (100 paise = ₹1.00)
  - Weights: integer milligrams (1000 mg = 1.000 g)
  - Percentages: integer basis points (100 bps = 1.00%)

All intermediate math uses Python's Decimal with ROUND_HALF_UP.
"""

from __future__ import annotations

from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP
from typing import Any

from services.formatting import grams_to_mg, percent_to_bps, rupees_to_paise, to_decimal

ONE_PAISA = Decimal("1")
ONE_MG = Decimal("1")
ONE_THOUSAND = Decimal("1000")
TEN_THOUSAND = Decimal("10000")


def _round_int(value: Decimal) -> int:
    return int(value.quantize(ONE_PAISA, rounding=ROUND_HALF_UP))


def _paise_from_mg_and_rate(weight_mg: int, rate_paise_per_gram: int) -> int:
    """Compute value in paise = (weight_mg / 1000) * rate_paise_per_gram."""
    return _round_int((Decimal(weight_mg) * Decimal(rate_paise_per_gram)) / ONE_THOUSAND)


def _percent_of_paise(amount_paise: int, bps: int) -> int:
    """Compute percentage in paise = amount_paise * (bps / 10000)."""
    return _round_int((Decimal(amount_paise) * Decimal(bps)) / TEN_THOUSAND)


def _percent_of_mg(weight_mg: int, bps: int) -> int:
    """Compute percentage of weight in mg = weight_mg * (bps / 10000)."""
    return _round_int((Decimal(weight_mg) * Decimal(bps)) / TEN_THOUSAND)


def normalize_rate_to_per_gram_paise(entered_rate_rupees: object, unit: str) -> tuple[int, int]:
    """Return (entered_rate_paise, normalized_rate_paise_per_gram)."""
    entered_paise = rupees_to_paise(entered_rate_rupees)
    dec = Decimal(entered_paise)
    if unit == "per_gram":
        per_gram = entered_paise
    elif unit == "per_10g":
        per_gram = _round_int(dec / Decimal("10"))
    elif unit == "per_kg":
        per_gram = _round_int(dec / Decimal("1000"))
    else:
        raise ValueError(f"Unsupported rate unit: {unit}")
    return entered_paise, per_gram


def calculate_line_item(raw: dict[str, Any]) -> dict[str, Any]:
    """Calculate a single jewellery billing line independently on the backend."""
    product_name = str(raw.get("product_name", "")).strip() or "Jewellery Item"
    product_code = str(raw.get("product_code", "")).strip()
    category = str(raw.get("category", "Other")).strip() or "Other"
    metal_type = str(raw.get("metal_type", "Gold")).strip() or "Gold"
    if metal_type not in ("Gold", "Silver", "Other"):
        metal_type = "Other"
    purity = str(raw.get("purity", "22K")).strip() or "22K"
    hsn_code = str(raw.get("hsn_code", "7113")).strip() or "7113"
    huid = str(raw.get("huid", "")).strip()
    description = str(raw.get("description", "")).strip()
    vendor_code = str(raw.get("vendor_code", "")).strip().upper()

    qty_dec = to_decimal(raw.get("quantity", 1))
    quantity = int(qty_dec)
    if quantity <= 0:
        raise ValueError(f"Quantity must be at least 1 for '{product_name}'.")

    weight_entry_mode = str(raw.get("weight_entry_mode", "total")).strip().lower()
    if weight_entry_mode not in ("total", "per_piece"):
        weight_entry_mode = "total"

    gross_input_mg = grams_to_mg(raw.get("gross_weight", 0))
    stone_input_mg = grams_to_mg(raw.get("stone_weight", 0))
    other_input_mg = grams_to_mg(raw.get("other_deduction", 0))

    if weight_entry_mode == "per_piece":
        gross_weight_mg = gross_input_mg * quantity
        stone_weight_mg = stone_input_mg * quantity
        other_deduction_mg = other_input_mg * quantity
    else:
        gross_weight_mg = gross_input_mg
        stone_weight_mg = stone_input_mg
        other_deduction_mg = other_input_mg

    net_weight_mg = gross_weight_mg - stone_weight_mg - other_deduction_mg
    if net_weight_mg < 0:
        raise ValueError(f"Net weight cannot be negative for '{product_name}'. Check stone/deduction weights.")

    rate_paise_per_gram = rupees_to_paise(raw.get("rate_per_gram", 0))
    metal_value_paise = _paise_from_mg_and_rate(net_weight_mg, rate_paise_per_gram)

    wastage_bps = percent_to_bps(raw.get("wastage_percent", 0), max_percent=Decimal("100"))
    wastage_weight_mg = _percent_of_mg(net_weight_mg, wastage_bps)
    wastage_amount_paise = _paise_from_mg_and_rate(wastage_weight_mg, rate_paise_per_gram)

    making_charge_type = str(raw.get("making_charge_type", "per_gram")).strip().lower()
    if making_charge_type not in ("fixed", "per_gram", "percent", "per_piece"):
        raise ValueError(f"Invalid making charge type: {making_charge_type}")

    making_raw = raw.get("making_charge_value", 0)
    if making_charge_type == "percent":
        making_charge_input = percent_to_bps(making_raw, max_percent=Decimal("500"))
        making_amount_paise = _percent_of_paise(metal_value_paise, making_charge_input)
    elif making_charge_type == "per_gram":
        making_charge_input = rupees_to_paise(making_raw)
        making_amount_paise = _paise_from_mg_and_rate(net_weight_mg, making_charge_input)
    elif making_charge_type == "per_piece":
        making_charge_input = rupees_to_paise(making_raw)
        making_amount_paise = making_charge_input * quantity
    else:  # fixed
        making_charge_input = rupees_to_paise(making_raw)
        making_amount_paise = making_charge_input

    stone_charge_paise = rupees_to_paise(raw.get("stone_charges", 0))
    other_charge_paise = rupees_to_paise(raw.get("other_charges", 0))
    item_discount_paise = rupees_to_paise(raw.get("item_discount", 0))

    pre_discount_paise = (
        metal_value_paise
        + wastage_amount_paise
        + making_amount_paise
        + stone_charge_paise
        + other_charge_paise
    )
    if item_discount_paise > pre_discount_paise:
        raise ValueError(f"Item discount exceeds item amount for '{product_name}'.")

    line_total_paise = pre_discount_paise - item_discount_paise

    inventory_item_id = raw.get("inventory_item_id")
    if inventory_item_id in ("", None, 0, "0"):
        inventory_item_id = None
    else:
        inventory_item_id = int(inventory_item_id)

    stock_mode = str(raw.get("stock_mode") or "").strip().lower()
    if inventory_item_id:
        stock_mode = "linked"
    elif stock_mode not in ("add_later", "none"):
        stock_mode = "none"

    return {
        "inventory_item_id": inventory_item_id,
        "stock_mode": stock_mode,
        "product_name": product_name,
        "product_code": product_code,
        "category": category,
        "metal_type": metal_type,
        "purity": purity,
        "hsn_code": hsn_code,
        "huid": huid,
        "description": description,
        "vendor_code": vendor_code,
        "quantity": quantity,
        "weight_entry_mode": weight_entry_mode,
        "gross_weight_mg": gross_weight_mg,
        "stone_weight_mg": stone_weight_mg,
        "other_deduction_mg": other_deduction_mg,
        "net_weight_mg": net_weight_mg,
        "rate_paise_per_gram": rate_paise_per_gram,
        "metal_value_paise": metal_value_paise,
        "wastage_bps": wastage_bps,
        "wastage_weight_mg": wastage_weight_mg,
        "wastage_amount_paise": wastage_amount_paise,
        "making_charge_type": making_charge_type,
        "making_charge_input": making_charge_input,
        "making_amount_paise": making_amount_paise,
        "stone_charge_paise": stone_charge_paise,
        "other_charge_paise": other_charge_paise,
        "item_discount_paise": item_discount_paise,
        "line_total_paise": line_total_paise,
    }


def calculate_exchange_item(raw: dict[str, Any]) -> dict[str, Any]:
    """Calculate old gold/silver exchange item value.

    Exchange credit is kept strictly separate from taxable sale value by default.
    """
    metal_type = str(raw.get("metal_type", "Gold")).strip() or "Gold"
    description = str(raw.get("description", "")).strip() or f"Old {metal_type}"

    gross_weight_mg = grams_to_mg(raw.get("gross_weight", 0))
    deduction_weight_mg = grams_to_mg(raw.get("deduction_weight", 0))
    net_weight_mg = gross_weight_mg - deduction_weight_mg
    if net_weight_mg < 0:
        raise ValueError(f"Exchange net weight cannot be negative for '{description}'.")

    tested_purity_bps = percent_to_bps(raw.get("tested_purity", 0), max_percent=Decimal("100"))
    fine_weight_mg = _percent_of_mg(net_weight_mg, tested_purity_bps)

    base_rate_paise_per_gram = rupees_to_paise(raw.get("base_rate", 0))
    raw_value_paise = _paise_from_mg_and_rate(fine_weight_mg, base_rate_paise_per_gram)

    deduction_bps = percent_to_bps(raw.get("deduction_percent", 0), max_percent=Decimal("100"))
    deduction_percent_paise = _percent_of_paise(raw_value_paise, deduction_bps)
    additional_deduction_paise = rupees_to_paise(raw.get("additional_deduction", 0))

    calculated_value_paise = max(0, raw_value_paise - deduction_percent_paise - additional_deduction_paise)

    is_manual_override = bool(raw.get("is_manual_override", False))
    override_reason = str(raw.get("override_reason", "")).strip()
    if is_manual_override:
        final_value_paise = rupees_to_paise(raw.get("final_value", calculated_value_paise / 100))
    else:
        manual_val = raw.get("manual_value")
        if manual_val not in (None, ""):
            is_manual_override = True
            final_value_paise = rupees_to_paise(manual_val)
        else:
            final_value_paise = calculated_value_paise

    return {
        "metal_type": metal_type,
        "description": description,
        "gross_weight_mg": gross_weight_mg,
        "deduction_weight_mg": deduction_weight_mg,
        "net_weight_mg": net_weight_mg,
        "tested_purity_bps": tested_purity_bps,
        "fine_weight_mg": fine_weight_mg,
        "base_rate_paise_per_gram": base_rate_paise_per_gram,
        "raw_value_paise": raw_value_paise,
        "deduction_bps": deduction_bps,
        "deduction_percent_paise": deduction_percent_paise,
        "additional_deduction_paise": additional_deduction_paise,
        "calculated_value_paise": calculated_value_paise,
        "final_value_paise": final_value_paise,
        "is_manual_override": 1 if is_manual_override else 0,
        "override_reason": override_reason,
    }


def apply_round_off(amount_paise: int, mode: str = "nearest") -> tuple[int, int]:
    """Return (round_off_delta_paise, rounded_total_paise)."""
    if mode == "none":
        return 0, amount_paise
    rupees = Decimal(amount_paise) / Decimal("100")
    if mode == "down":
        rounded_rupees = rupees.to_integral_value(rounding=ROUND_FLOOR)
    elif mode == "up":
        rounded_rupees = rupees.to_integral_value(rounding=ROUND_CEILING)
    else:
        rounded_rupees = rupees.to_integral_value(rounding=ROUND_HALF_UP)
    rounded_paise = int(rounded_rupees * Decimal("100"))
    return rounded_paise - amount_paise, rounded_paise


def calculate_invoice(
    items_raw: list[dict[str, Any]],
    exchanges_raw: list[dict[str, Any]] | None = None,
    *,
    bill_discount_type: str = "fixed",
    bill_discount_value: object = 0,
    tax_mode: str = "intra",
    cgst_bps: int = 150,
    sgst_bps: int = 150,
    igst_bps: int = 300,
    round_off_mode: str = "nearest",
    total_payment_paise: int = 0,
) -> dict[str, Any]:
    """Calculate complete invoice breakdown independently and deterministically."""
    exchanges_raw = exchanges_raw or []
    items = [calculate_line_item(item) for item in items_raw]
    exchanges = [calculate_exchange_item(ex) for ex in exchanges_raw]

    total_metal_value_paise = sum(i["metal_value_paise"] for i in items)
    total_wastage_paise = sum(i["wastage_amount_paise"] for i in items)
    total_making_paise = sum(i["making_amount_paise"] for i in items)
    total_stone_paise = sum(i["stone_charge_paise"] for i in items)
    total_other_paise = sum(i["other_charge_paise"] for i in items)
    total_item_discount_paise = sum(i["item_discount_paise"] for i in items)
    subtotal_paise = sum(i["line_total_paise"] for i in items)

    bill_discount_type = bill_discount_type if bill_discount_type in ("fixed", "percent") else "fixed"
    if bill_discount_type == "percent":
        disc_input = percent_to_bps(bill_discount_value, max_percent=Decimal("100"))
        bill_discount_paise = _percent_of_paise(subtotal_paise, disc_input)
    else:
        disc_input = rupees_to_paise(bill_discount_value)
        bill_discount_paise = disc_input

    if bill_discount_paise > subtotal_paise:
        raise ValueError("Bill discount cannot exceed subtotal.")

    taxable_amount_paise = subtotal_paise - bill_discount_paise

    if tax_mode == "intra":
        eff_cgst_bps = int(cgst_bps)
        eff_sgst_bps = int(sgst_bps)
        eff_igst_bps = 0
        cgst_paise = _percent_of_paise(taxable_amount_paise, eff_cgst_bps)
        sgst_paise = _percent_of_paise(taxable_amount_paise, eff_sgst_bps)
        igst_paise = 0
    elif tax_mode == "inter":
        eff_cgst_bps = 0
        eff_sgst_bps = 0
        eff_igst_bps = int(igst_bps)
        cgst_paise = 0
        sgst_paise = 0
        igst_paise = _percent_of_paise(taxable_amount_paise, eff_igst_bps)
    else:
        tax_mode = "exempt"
        eff_cgst_bps = 0
        eff_sgst_bps = 0
        eff_igst_bps = 0
        cgst_paise = 0
        sgst_paise = 0
        igst_paise = 0

    total_tax_paise = cgst_paise + sgst_paise + igst_paise
    gross_invoice_paise = taxable_amount_paise + total_tax_paise

    round_off_paise, total_invoice_paise = apply_round_off(gross_invoice_paise, round_off_mode)

    # Exchange credit is subtracted strictly AFTER tax calculation so taxable value is preserved.
    exchange_credit_paise = sum(ex["final_value_paise"] for ex in exchanges)
    final_payable_paise = max(0, total_invoice_paise - exchange_credit_paise)
    exchange_excess_paise = max(0, exchange_credit_paise - total_invoice_paise)

    paid = max(0, int(total_payment_paise))
    if paid >= final_payable_paise:
        applied_paid = final_payable_paise
        balance_due_paise = 0
        change_returned_paise = paid - final_payable_paise
    else:
        applied_paid = paid
        balance_due_paise = final_payable_paise - paid
        change_returned_paise = 0

    if final_payable_paise == 0 or balance_due_paise == 0:
        payment_status = "paid"
    elif applied_paid > 0:
        payment_status = "partially_paid"
    else:
        payment_status = "unpaid"

    return {
        "items": items,
        "exchanges": exchanges,
        "tax_mode": tax_mode,
        "cgst_bps": eff_cgst_bps,
        "sgst_bps": eff_sgst_bps,
        "igst_bps": eff_igst_bps,
        "total_metal_value_paise": total_metal_value_paise,
        "total_wastage_paise": total_wastage_paise,
        "total_making_paise": total_making_paise,
        "total_stone_paise": total_stone_paise,
        "total_other_paise": total_other_paise,
        "total_item_discount_paise": total_item_discount_paise,
        "subtotal_paise": subtotal_paise,
        "bill_discount_type": bill_discount_type,
        "bill_discount_value": disc_input,
        "bill_discount_paise": bill_discount_paise,
        "taxable_amount_paise": taxable_amount_paise,
        "cgst_paise": cgst_paise,
        "sgst_paise": sgst_paise,
        "igst_paise": igst_paise,
        "total_tax_paise": total_tax_paise,
        "gross_invoice_paise": gross_invoice_paise,
        "round_off_paise": round_off_paise,
        "total_invoice_paise": total_invoice_paise,
        "exchange_credit_paise": exchange_credit_paise,
        "exchange_excess_paise": exchange_excess_paise,
        "final_payable_paise": final_payable_paise,
        "amount_paid_paise": applied_paid,
        "balance_due_paise": balance_due_paise,
        "change_returned_paise": change_returned_paise,
        "payment_status": payment_status,
    }
