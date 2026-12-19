"""Daily metal rate storage, history, normalization, and outdated detection."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP

from config import DEFAULT_PURITIES
from database import get_setting, now_iso, today_iso
from services.calculations import normalize_rate_to_per_gram_paise


def get_all_purities(conn: sqlite3.Connection) -> list[tuple[str, str, int]]:
    """Return list of (metal_type, purity, purity_bps) including custom purities."""
    raw = get_setting(conn, "custom_purities", "[]")
    try:
        custom = json.loads(raw) if raw else []
    except json.JSONDecodeError:
        custom = []
    result = list(DEFAULT_PURITIES)
    existing = {(m, p) for m, p, _ in result}
    for item in custom:
        metal = str(item.get("metal_type", "Gold")).strip()
        purity = str(item.get("purity", "")).strip()
        bps = int(item.get("purity_bps", 0))
        if purity and (metal, purity) not in existing:
            result.append((metal, purity, bps))
            existing.add((metal, purity))
    return result


def get_latest_rates(conn: sqlite3.Connection) -> list[dict]:
    """Return the most recent saved rate for each (metal_type, purity) by effective_date, then id."""
    rows = conn.execute(
        """
        WITH ranked AS (
            SELECT *,
                   ROW_NUMBER() OVER (
                       PARTITION BY metal_type, purity
                       ORDER BY effective_date DESC, id DESC
                   ) AS rn
            FROM metal_rates
        )
        SELECT id, metal_type, purity, purity_bps, rate_paise_per_gram,
               entered_rate_paise, entered_unit, is_derived, source_rate_id,
               effective_date, notes, created_at
        FROM ranked
        WHERE rn = 1
        ORDER BY
            CASE metal_type WHEN 'Gold' THEN 1 WHEN 'Silver' THEN 2 ELSE 3 END,
            purity_bps DESC,
            purity ASC
        """
    ).fetchall()
    return [dict(row) for row in rows]


def get_latest_rates_map(conn: sqlite3.Connection) -> dict[str, int]:
    """Return dict mapping 'Metal|Purity' -> rate_paise_per_gram."""
    rates = get_latest_rates(conn)
    return {f"{r['metal_type']}|{r['purity']}": int(r["rate_paise_per_gram"]) for r in rates}


def is_rate_outdated(conn: sqlite3.Connection) -> tuple[bool, str | None, str]:
    """Check if the most recent metal rate update is older than the configured threshold."""
    row = conn.execute(
        "SELECT MAX(created_at) AS last_at, MAX(effective_date) AS last_date FROM metal_rates"
    ).fetchone()
    if not row or not row["last_at"]:
        return True, None, "No metal rates have been saved yet."
    threshold_hours = int(get_setting(conn, "rate_outdated_hours", "24") or 24)
    try:
        last_dt = datetime.strptime(row["last_at"][:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return True, row["last_at"], "Metal rates need verification."
    hours_ago = (datetime.now() - last_dt).total_seconds() / 3600.0
    if hours_ago > threshold_hours or row["last_date"] < today_iso():
        return True, row["last_at"], f"Metal rates were last updated on {row['last_date']} ({int(hours_ago)}h ago)."
    return False, row["last_at"], ""


def save_rate(
    conn: sqlite3.Connection,
    *,
    metal_type: str,
    purity: str,
    entered_rate_rupees: object,
    entered_unit: str = "per_gram",
    purity_bps: int | None = None,
    effective_date: str | None = None,
    notes: str = "",
    derive_lower: bool = False,
) -> dict:
    """Save a metal rate (normalized to per-gram paise) and optionally derive purity rates."""
    if metal_type not in ("Gold", "Silver", "Other"):
        raise ValueError("Metal type must be Gold, Silver, or Other.")
    purity = purity.strip()
    if not purity:
        raise ValueError("Purity is required.")
    if entered_unit not in ("per_gram", "per_10g", "per_kg"):
        raise ValueError("Invalid rate unit.")

    entered_paise, per_gram_paise = normalize_rate_to_per_gram_paise(entered_rate_rupees, entered_unit)
    if per_gram_paise <= 0:
        raise ValueError("Metal rate must be greater than zero.")

    known_map = {(m, p): bps for m, p, bps in get_all_purities(conn)}
    if purity_bps is None:
        purity_bps = known_map.get((metal_type, purity), 10000 if purity in ("24K", "999") else 0)

    eff_date = (effective_date or today_iso())[:10]
    now = now_iso()

    cur = conn.execute(
        """
        INSERT INTO metal_rates (
            metal_type, purity, purity_bps, rate_paise_per_gram,
            entered_rate_paise, entered_unit, is_derived, source_rate_id,
            effective_date, notes, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, 0, NULL, ?, ?, ?)
        """,
        (metal_type, purity, int(purity_bps), per_gram_paise, entered_paise, entered_unit, eff_date, notes.strip(), now),
    )
    source_id = cur.lastrowid
    derived_count = 0

    if derive_lower and purity_bps and purity_bps > 0:
        # Convert base rate into pure (10000 bps) equivalent, then derive other purities of same metal.
        pure_rate = (Decimal(per_gram_paise) * Decimal("10000")) / Decimal(purity_bps)
        for m_type, p_name, p_bps in get_all_purities(conn):
            if m_type == metal_type and p_name != purity and p_bps > 0:
                derived_per_gram = int(
                    ((pure_rate * Decimal(p_bps)) / Decimal("10000")).quantize(
                        Decimal("1"), rounding=ROUND_HALF_UP
                    )
                )
                conn.execute(
                    """
                    INSERT INTO metal_rates (
                        metal_type, purity, purity_bps, rate_paise_per_gram,
                        entered_rate_paise, entered_unit, is_derived, source_rate_id,
                        effective_date, notes, created_at
                    ) VALUES (?, ?, ?, ?, ?, 'per_gram', 1, ?, ?, ?, ?)
                    """,
                    (
                        metal_type,
                        p_name,
                        int(p_bps),
                        derived_per_gram,
                        derived_per_gram,
                        source_id,
                        eff_date,
                        f"Derived from {metal_type} {purity}",
                        now,
                    ),
                )
                derived_count += 1

    return {
        "id": source_id,
        "metal_type": metal_type,
        "purity": purity,
        "rate_paise_per_gram": per_gram_paise,
        "derived_count": derived_count,
    }
