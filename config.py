"""Application configuration for JewelDesk."""

from __future__ import annotations

import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
UPLOADS_DIR = DATA_DIR / "uploads"
BACKUPS_DIR = BASE_DIR / "backups"
LOGS_DIR = BASE_DIR / "logs"

DB_PATH = Path(os.environ.get("JEWELDESK_DB_PATH", str(DATA_DIR / "jeweldesk.db")))
SECRET_KEY_PATH = DATA_DIR / ".secret_key"

HOST = "127.0.0.1"
PORT = int(os.environ.get("JEWELDESK_PORT", "5001"))

SCHEMA_VERSION = 1

DEFAULT_CATEGORIES = [
    "Ring",
    "Necklace",
    "Chain",
    "Mangalsutra",
    "Earrings",
    "Bangles",
    "Bracelet",
    "Pendant",
    "Nose pin",
    "Anklet",
    "Toe ring",
    "Coin",
    "Silver articles",
    "Other",
]

DEFAULT_PURITIES = [
    ("Gold", "24K", 9990),
    ("Gold", "22K", 9160),
    ("Gold", "20K", 8330),
    ("Gold", "18K", 7500),
    ("Gold", "14K", 5850),
    ("Silver", "999", 9990),
    ("Silver", "925", 9250),
]

PAYMENT_METHODS = [
    "Cash",
    "UPI",
    "Credit Card",
    "Debit Card",
    "Bank Transfer",
]

INDIAN_STATES = [
    "Andhra Pradesh",
    "Arunachal Pradesh",
    "Assam",
    "Bihar",
    "Chhattisgarh",
    "Goa",
    "Gujarat",
    "Haryana",
    "Himachal Pradesh",
    "Jharkhand",
    "Karnataka",
    "Kerala",
    "Madhya Pradesh",
    "Maharashtra",
    "Manipur",
    "Meghalaya",
    "Mizoram",
    "Nagaland",
    "Odisha",
    "Punjab",
    "Rajasthan",
    "Sikkim",
    "Tamil Nadu",
    "Telangana",
    "Tripura",
    "Uttar Pradesh",
    "Uttarakhand",
    "West Bengal",
    "Andaman and Nicobar Islands",
    "Chandigarh",
    "Dadra and Nagar Haveli and Daman and Diu",
    "Delhi",
    "Jammu and Kashmir",
    "Ladakh",
    "Lakshadweep",
    "Puducherry",
]

ALLOWED_LOGO_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".svg"}
MAX_UPLOAD_SIZE_BYTES = 2 * 1024 * 1024  # 2 MB
MAX_BACKUP_UPLOAD_BYTES = 100 * 1024 * 1024  # 100 MB


def ensure_directories() -> None:
    """Create required runtime directories if they do not exist."""
    for directory in (DATA_DIR, UPLOADS_DIR, BACKUPS_DIR, LOGS_DIR):
        directory.mkdir(parents=True, exist_ok=True)


def get_or_create_secret_key() -> str:
    """Load or generate a persistent secret key for Flask session signing."""
    env_key = os.environ.get("JEWELDESK_SECRET_KEY")
    if env_key:
        return env_key
    ensure_directories()
    if SECRET_KEY_PATH.exists():
        key = SECRET_KEY_PATH.read_text(encoding="utf-8").strip()
        if len(key) >= 32:
            return key
    key = secrets.token_hex(32)
    SECRET_KEY_PATH.write_text(key, encoding="utf-8")
    try:
        os.chmod(SECRET_KEY_PATH, 0o600)
    except OSError:
        # Windows may ignore POSIX permission bits.
        pass
    return key


class Config:
    SECRET_KEY = get_or_create_secret_key()
    MAX_CONTENT_LENGTH = MAX_BACKUP_UPLOAD_BYTES
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = False  # Localhost HTTP only (127.0.0.1)
    PERMANENT_SESSION_LIFETIME = 60 * 60 * 12  # 12 hours
    TEMPLATES_AUTO_RELOAD = False
    DEBUG = False
    JSON_SORT_KEYS = False
