"""Configuration: .env values plus overrides stored in the database."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

from .paths import writable_base

# Two different roots, and mixing them up breaks a frozen build:
#   BUNDLE_DIR - read-only files shipped with the program (HTML, taxonomy).
#   BASE_DIR   - writable folder holding data, .env and config.
# In a PyInstaller one-file build the bundle lives in a temp directory that is
# erased on exit, so the database must never be created there.
FROZEN = bool(getattr(sys, "frozen", False))

if FROZEN:
    BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    # On Windows this is the folder next to the .exe; on macOS it is
    # Application Support, because the executable lives inside the .app.
    BASE_DIR = writable_base()
else:
    BUNDLE_DIR = Path(__file__).resolve().parent.parent
    BASE_DIR = BUNDLE_DIR

load_dotenv(BASE_DIR / ".env")


def _bool(v: str | None, default: bool = False) -> bool:
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "yes", "on", "y")


DATA_DIR = Path(os.getenv("DATA_DIR", str(BASE_DIR / "data")))
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "reviews.db"

CONFIG_DIR = BASE_DIR / "config"
# A copy next to the exe wins, so the customer can edit the list without
# touching the bundle; otherwise use the one shipped inside.
_EDITED_COMPETITORS = CONFIG_DIR / "competitors.json"
_BUNDLED_COMPETITORS = BUNDLE_DIR / "config" / "competitors.json"
COMPETITORS_FILE = (_EDITED_COMPETITORS if _EDITED_COMPETITORS.exists()
                    else _BUNDLED_COMPETITORS)

COLLECTOR = os.getenv("COLLECTOR", "yandex").strip().lower()
HEADLESS = _bool(os.getenv("HEADLESS"), True)
PROXY_URL = os.getenv("PROXY_URL", "").strip()
MAX_REVIEWS_PER_ORG = int(os.getenv("MAX_REVIEWS_PER_ORG", "0"))  # 0 = all
PAGE_DELAY_SEC = float(os.getenv("PAGE_DELAY_SEC", "1.5"))
REFRESH_COOLDOWN = int(os.getenv("REFRESH_COOLDOWN", "120"))

LLM_ENABLED = _bool(os.getenv("LLM_ENABLED"), False)
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.groq.com/openai/v1").rstrip("/")
LLM_MODEL = os.getenv("LLM_MODEL", "llama-3.3-70b-versatile")
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_TIMEOUT = float(os.getenv("LLM_TIMEOUT", "90"))
LLM_BATCH_SIZE = int(os.getenv("LLM_BATCH_SIZE", "12"))

HOST = os.getenv("HOST", "127.0.0.1")
PORT = int(os.getenv("PORT", "8000"))


# Settings that may be changed from the UI (stored in the settings table).
def _db_value(key: str) -> str | None:
    try:
        from .db import get_setting
        return get_setting(key)
    except Exception:
        return None


def get_str(key: str, default: str = "") -> str:
    v = _db_value(key)
    if v:
        return v
    return os.getenv(key) or default


def get_bool(key: str, default: bool = False) -> bool:
    v = _db_value(key)
    if v is not None and v != "":
        return _bool(v)
    return default


def get_int(key: str, default: int) -> int:
    v = _db_value(key)
    if v is not None and v != "":
        try:
            return int(v)
        except ValueError:
            pass
    return default


def collector_name() -> str:
    """Demo generation was removed: anything other than yandex falls back to it."""
    return "yandex"


def llm_config() -> dict:
    return {
        "enabled": get_bool("LLM_ENABLED", LLM_ENABLED),
        "base_url": get_str("LLM_BASE_URL", LLM_BASE_URL).rstrip("/"),
        "model": get_str("LLM_MODEL", LLM_MODEL),
        "api_key": get_str("LLM_API_KEY", LLM_API_KEY),
        "timeout": LLM_TIMEOUT,
        "batch_size": LLM_BATCH_SIZE,
    }
