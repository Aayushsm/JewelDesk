"""Formatting, parsing, and Indian numbering utilities."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

PAISE_QUANT = Decimal("0.01")
MG_QUANT = Decimal("0.001")
BPS_QUANT = Decimal("0.01")


def to_decimal(value: object, default: str = "0") -> Decimal:
    """Safely convert user input to Decimal without floating-point errors."""
    if value is None:
        return Decimal(default)
    if isinstance(value, Decimal):
        return value
    text = str(value).strip().replace(",", "").replace("₹", "").strip()
    if text == "":
        return Decimal(default)
    try:
        dec = Decimal(text)
        if not dec.is_finite():
            raise ValueError("Invalid numeric value")
        return dec
    except InvalidOperation as exc:
        raise ValueError(f"Invalid number: {value}") from exc


def rupees_to_paise(value: object, allow_negative: bool = False) -> int:
    """Convert rupee amount to integer paise using ROUND_HALF_UP."""
    dec = to_decimal(value)
    if not allow_negative and dec < 0:
        raise ValueError("Amount cannot be negative")
    return int((dec * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def grams_to_mg(value: object, allow_negative: bool = False) -> int:
    """Convert weight in grams to integer milligrams using ROUND_HALF_UP."""
    dec = to_decimal(value)
    if not allow_negative and dec < 0:
        raise ValueError("Weight cannot be negative")
    return int((dec * Decimal("1000")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def percent_to_bps(value: object, max_percent: Decimal = Decimal("100")) -> int:
    """Convert percentage (e.g. 1.5) to integer basis points (150)."""
    dec = to_decimal(value)
    if dec < 0 or dec > max_percent:
        raise ValueError(f"Percentage must be between 0 and {max_percent}")
    return int((dec * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def paise_to_rupees_decimal(paise: int) -> Decimal:
    return (Decimal(int(paise)) / Decimal("100")).quantize(PAISE_QUANT, rounding=ROUND_HALF_UP)


def mg_to_grams_decimal(mg: int) -> Decimal:
    return (Decimal(int(mg)) / Decimal("1000")).quantize(MG_QUANT, rounding=ROUND_HALF_UP)


def bps_to_percent_decimal(bps: int) -> Decimal:
    return (Decimal(int(bps)) / Decimal("100")).quantize(BPS_QUANT, rounding=ROUND_HALF_UP)


def format_indian_number(value: Decimal | int | float, decimals: int = 2) -> str:
    """Format a number using Indian grouping (1,25,000.00)."""
    dec = to_decimal(value)
    neg = dec < 0
    dec = abs(dec)
    quant = Decimal("1") if decimals <= 0 else Decimal("1." + "0" * decimals)
    formatted = f"{dec.quantize(quant, rounding=ROUND_HALF_UP):f}"
    if "." in formatted:
        int_part, frac_part = formatted.split(".", 1)
    else:
        int_part, frac_part = formatted, ""

    if len(int_part) > 3:
        last3 = int_part[-3:]
        rest = int_part[:-3]
        groups = []
        while len(rest) > 2:
            groups.append(rest[-2:])
            rest = rest[:-2]
        if rest:
            groups.append(rest)
        groups.reverse()
        int_part = ",".join(groups) + "," + last3

    result = f"{int_part}.{frac_part}" if frac_part else int_part
    return f"-{result}" if neg else result


def format_inr(paise: int | None, symbol: str = "₹", show_decimals: bool = True) -> str:
    """Format integer paise as Indian currency string (e.g. ₹1,25,000.00)."""
    if paise is None:
        paise = 0
    neg = int(paise) < 0
    abs_rupees = paise_to_rupees_decimal(abs(int(paise)))
    text = format_indian_number(abs_rupees, decimals=2 if show_decimals else 0)
    return f"-{symbol}{text}" if neg else f"{symbol}{text}"


def format_weight(mg: int | None, decimals: int = 3) -> str:
    """Format integer milligrams as grams string."""
    if mg is None:
        mg = 0
    grams = Decimal(int(mg)) / Decimal("1000")
    quant = Decimal("1") if decimals <= 0 else Decimal("1." + "0" * decimals)
    return f"{grams.quantize(quant, rounding=ROUND_HALF_UP):f}"


def format_bps(bps: int | None) -> str:
    """Format integer basis points as percentage without trailing zeros when clean."""
    if bps is None:
        bps = 0
    val = bps_to_percent_decimal(int(bps))
    text = f"{val:f}".rstrip("0").rstrip(".")
    return text or "0"


def format_date_in(date_str: str | None) -> str:
    """Format YYYY-MM-DD (or timestamp) to DD-MM-YYYY."""
    if not date_str:
        return ""
    raw = str(date_str).strip()
    try:
        if len(raw) >= 10:
            dt = datetime.strptime(raw[:10], "%Y-%m-%d")
            return dt.strftime("%d-%m-%Y")
    except ValueError:
        pass
    return raw


def format_datetime_in(dt_str: str | None) -> str:
    """Format YYYY-MM-DD HH:MM:SS to DD-MM-YYYY, HH:MM."""
    if not dt_str:
        return ""
    raw = str(dt_str).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            dt = datetime.strptime(raw[:19], fmt)
            return dt.strftime("%d-%m-%Y, %I:%M %p")
        except ValueError:
            continue
    return format_date_in(raw)


_ONES = [
    "", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine",
    "Ten", "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen",
    "Seventeen", "Eighteen", "Nineteen",
]
_TENS = [
    "", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety",
]


def _two_digit_words(n: int) -> str:
    if n < 20:
        return _ONES[n]
    tens, ones = divmod(n, 10)
    return _TENS[tens] + (" " + _ONES[ones] if ones else "")


def _three_digit_words(n: int) -> str:
    hundreds, rem = divmod(n, 100)
    parts = []
    if hundreds:
        parts.append(f"{_ONES[hundreds]} Hundred")
    if rem:
        parts.append(_two_digit_words(rem))
    return " ".join(parts)


def integer_to_indian_words(n: int) -> str:
    """Convert non-negative integer to Indian numbering words (Crore, Lakh, Thousand)."""
    if n == 0:
        return "Zero"
    parts = []
    crore, n = divmod(n, 10_000_000)
    lakh, n = divmod(n, 100_000)
    thousand, n = divmod(n, 1_000)
    if crore:
        parts.append(f"{integer_to_indian_words(crore)} Crore")
    if lakh:
        parts.append(f"{_two_digit_words(lakh)} Lakh")
    if thousand:
        parts.append(f"{_two_digit_words(thousand)} Thousand")
    if n:
        parts.append(_three_digit_words(n))
    return " ".join(parts)


def amount_in_words_inr(paise: int) -> str:
    """Convert integer paise to Indian Rupees in words."""
    neg = int(paise) < 0
    total = abs(int(paise))
    rupees, rem_paise = divmod(total, 100)
    words = f"Rupees {integer_to_indian_words(rupees)}"
    if rem_paise:
        words += f" and {_two_digit_words(rem_paise)} Paise"
    words += " Only"
    return f"Minus {words}" if neg else words


def get_financial_year(date_str: str | None = None) -> str:
    """Return Indian financial year label like '2026-27' (April 1 to March 31)."""
    if date_str:
        dt = datetime.strptime(date_str[:10], "%Y-%m-%d")
    else:
        dt = datetime.now()
    if dt.month >= 4:
        start_year = dt.year
        end_year = dt.year + 1
    else:
        start_year = dt.year - 1
        end_year = dt.year
    return f"{start_year}-{str(end_year)[-2:]}"
