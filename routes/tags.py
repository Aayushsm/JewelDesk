"""Jewellery Tags & Label Printing (Code 128 Barcode / QR Code) routes."""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

from flask import Blueprint, render_template, request

from database import get_conn
from services.label_codes import code128_svg, qr_svg
from services.rate_service import get_latest_rates_map
from services.security import login_required

tags_bp = Blueprint("tags", __name__)

LABEL_PRESETS = {
    "tail_tag": {
        "label": "Jewellery tail tag (label printer)",
        "width_mm": 80.0,
        "height_mm": 12.0,
        "panel_mm": 38.0,
        "is_sheet": False,
    },
    "sticker_small": {
        "label": "Small sticker label (50 x 25 mm)",
        "width_mm": 50.0,
        "height_mm": 25.0,
        "panel_mm": 50.0,
        "is_sheet": False,
    },
    "a4_sheet": {
        "label": "A4 label sheet (grid)",
        "width_mm": 63.5,
        "height_mm": 30.0,
        "panel_mm": 63.5,
        "is_sheet": True,
    },
    "custom": {
        "label": "Custom size",
        "width_mm": 80.0,
        "height_mm": 12.0,
        "panel_mm": 38.0,
        "is_sheet": False,
    },
}


def _estimate_price_paise(item: dict, rates_map: dict[str, int]) -> int:
    """Compute today's estimated price (pre-GST) for a stock item."""
    key = f"{item['metal_type']}|{item['purity']}"
    rate_paise = int(rates_map.get(key) or 0)
    if rate_paise <= 0:
        return 0
    net_mg = int(item.get("net_weight_mg") or 0)
    metal_paise = int(
        ((Decimal(net_mg) * Decimal(rate_paise)) / Decimal(1000)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    )
    wastage_bps = int(item.get("default_wastage_bps") or 0)
    wastage_mg = int(
        ((Decimal(net_mg) * Decimal(wastage_bps)) / Decimal(10000)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    )
    wastage_paise = int(
        ((Decimal(wastage_mg) * Decimal(rate_paise)) / Decimal(1000)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    )
    mk_type = item.get("default_making_type") or "per_gram"
    mk_val = int(item.get("default_making_value_paise") or 0)
    if mk_type == "percent":
        making_paise = int(
            ((Decimal(metal_paise) * Decimal(mk_val)) / Decimal(10000)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        )
    elif mk_type == "per_gram":
        making_paise = int(
            ((Decimal(net_mg) * Decimal(mk_val)) / Decimal(1000)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        )
    else:
        making_paise = mk_val
    stone_paise = int(item.get("default_stone_charge_paise") or 0)
    return metal_paise + wastage_paise + making_paise + stone_paise


def _clamp_mm(raw: str | None, fallback: float, lo: float = 8.0, hi: float = 210.0) -> float:
    try:
        val = float(raw) if raw not in (None, "") else fallback
    except (TypeError, ValueError):
        return fallback
    return max(lo, min(hi, round(val, 1)))


@tags_bp.route("/tags", methods=["GET"])
@login_required
def index():
    preset_key = request.args.get("stock", "tail_tag").strip()
    if preset_key not in LABEL_PRESETS:
        preset_key = "tail_tag"
    preset = LABEL_PRESETS[preset_key]

    code_type = request.args.get("code_type", "barcode").strip().lower()
    if code_type not in ("barcode", "qr"):
        code_type = "barcode"

    width_mm = _clamp_mm(request.args.get("width_mm"), preset["width_mm"], 15.0, 210.0)
    height_mm = _clamp_mm(request.args.get("height_mm"), preset["height_mm"], 8.0, 150.0)
    panel_mm = _clamp_mm(request.args.get("panel_mm"), preset["panel_mm"], 10.0, width_mm)
    show_price = request.args.get("show_price") == "1"

    raw_ids = request.args.get("ids", "").strip()
    selected_ids: list[int] = []
    if raw_ids:
        for part in raw_ids.split(","):
            part = part.strip()
            if part.isdigit():
                val = int(part)
                if val not in selected_ids:
                    selected_ids.append(val)

    with get_conn() as conn:
        rates_map = get_latest_rates_map(conn)
        all_stock = [
            dict(r)
            for r in conn.execute(
                """
                SELECT * FROM inventory_items
                WHERE status = 'available' AND available_quantity > 0
                ORDER BY id DESC LIMIT 400
                """
            ).fetchall()
        ]
        selected_items: list[dict] = []
        if selected_ids:
            placeholders = ",".join("?" for _ in selected_ids)
            rows = conn.execute(
                f"SELECT * FROM inventory_items WHERE id IN ({placeholders}) AND status != 'archived'",
                selected_ids,
            ).fetchall()
            row_map = {int(r["id"]): dict(r) for r in rows}
            selected_items = [row_map[i] for i in selected_ids if i in row_map]

    tags_data = []
    for item in selected_items:
        code_val = item["tag_number"]
        svg = qr_svg(code_val) if code_type == "qr" else code128_svg(code_val)
        tags_data.append(
            {
                "item": item,
                "code_svg": svg,
                "est_price_paise": _estimate_price_paise(item, rates_map),
            }
        )

    for st in all_stock:
        st["est_price_paise"] = _estimate_price_paise(st, rates_map)

    return render_template(
        "tags.html",
        presets=LABEL_PRESETS,
        preset_key=preset_key,
        is_sheet=preset["is_sheet"],
        code_type=code_type,
        width_mm=width_mm,
        height_mm=height_mm,
        panel_mm=panel_mm,
        show_price=show_price,
        selected_ids=selected_ids,
        tags_data=tags_data,
        all_stock=all_stock,
    )
