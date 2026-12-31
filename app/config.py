from __future__ import annotations

import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
UPLOAD_DIR = DATA_DIR / "uploads"
CACHE_DIR = DATA_DIR / "cache"
DB_PATH = DATA_DIR / "equity_lab.db"
STATIC_DIR = Path(__file__).resolve().parent / "static"

load_dotenv(BASE_DIR / ".env")

for _d in (DATA_DIR, UPLOAD_DIR, CACHE_DIR):
    _d.mkdir(parents=True, exist_ok=True)

APP_NAME = "India Equity Compounder"
APP_VERSION = "1.0.0"

APP_ENV = os.getenv("APP_ENV", "development").strip().lower()
APP_HOST = os.getenv("APP_HOST", "127.0.0.1")
APP_PORT = int(os.getenv("APP_PORT", "8000"))

# Optional security / auth (set APP_AUTH_PASS before exposing publicly or hosting for mobile)
APP_AUTH_USER = os.getenv("APP_AUTH_USER", "admin")
APP_AUTH_PASS = os.getenv("APP_AUTH_PASS", "")
APP_SESSION_SECRET = os.getenv("APP_SESSION_SECRET", "")
APP_ENCRYPTION_KEY = os.getenv("APP_ENCRYPTION_KEY", "")
CORS_ORIGINS = [
    o.strip()
    for o in os.getenv("CORS_ORIGINS", "http://127.0.0.1:8000,http://localhost:8000,https://localhost,capacitor://localhost").split(",")
    if o.strip()
]

SCAN_MAX_WORKERS = int(os.getenv("SCAN_MAX_WORKERS", "4"))
SCAN_REQUEST_DELAY_SEC = float(os.getenv("SCAN_REQUEST_DELAY_SEC", "0.25"))

DEFAULT_WEIGHTS = {
    "growth": 30.0,
    "profitability": 25.0,
    "health": 20.0,
    "valuation": 15.0,
    "momentum": 10.0,
}

DEFAULT_AI_SETTINGS = {
    "provider": os.getenv("AI_PROVIDER", "none"),
    "gemini_api_key": os.getenv("GEMINI_API_KEY", ""),
    "gemini_model": os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
    "openai_api_key": os.getenv("OPENAI_API_KEY", ""),
    "openai_model": os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
    "openai_base_url": os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"),
    "anthropic_api_key": os.getenv("ANTHROPIC_API_KEY", ""),
    "anthropic_model": os.getenv("ANTHROPIC_MODEL", "claude-3-5-sonnet-20241022"),
    "ollama_base_url": os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
    "ollama_model": os.getenv("OLLAMA_MODEL", "llama3.1"),
}

# Standard fixed Indian national market holidays (editable per year in UI/Settings)
DEFAULT_NSE_HOLIDAYS = [
    "2026-01-26",  # Republic Day
    "2026-05-01",  # Maharashtra Day
    "2026-08-15",  # Independence Day
    "2026-10-02",  # Mahatma Gandhi Jayanti
    "2026-12-25",  # Christmas
    "2027-01-26",  # Republic Day
    "2027-05-01",  # Maharashtra Day
    "2027-08-15",  # Independence Day
    "2027-10-02",  # Mahatma Gandhi Jayanti
    "2027-12-25",  # Christmas
]

DEFAULT_SCHEDULER_SETTINGS = {
    "enabled": True,
    "timezone": "Asia/Kolkata",
    "intraday_enabled": True,
    "intraday_times": ["10:00", "12:00", "15:00"],  # 10 AM, 12 PM, 3 PM IST on market open days
    "daily_enabled": True,
    "daily_time": "16:00",  # Once daily (4:00 PM IST post-close)
    "daily_market_days_only": False,
    "target": "tracked",  # 'tracked' or universe id ('nifty500', 'nifty100', 'nifty50', etc.)
    "clear_chart_cache": True,
    "hook_token": os.getenv("REFRESH_HOOK_TOKEN", ""),
    "holidays": DEFAULT_NSE_HOLIDAYS,
}

FINANCIAL_SECTORS = {
    "financial services",
    "financials",
    "banks",
    "banking",
    "nbfc",
    "insurance",
    "capital markets",
    "asset management",
    "finance",
}

def is_financial_sector(sector: str | None, industry: str | None = None) -> bool:
    text = f"{sector or ''} {industry or ''}".lower()
    if any(k in text for k in ("bank", "nbfc", "insurance", "financial service", "housing finance", "asset management", "broking", "capital market", "credit", "leasing", "microfinance", "holding company")):
        return True
    if (sector or "").strip().lower() in FINANCIAL_SECTORS:
        return True
    return False


SECTOR_ALIASES = {
    "realty": "Real Estate",
    "it": "Technology",
    "information technology": "Technology",
    "fmcg": "Consumer Defensive",
    "consumer staples": "Consumer Defensive",
    "consumer discretionary": "Consumer Cyclical",
    "telecom": "Communication Services",
    "telecommunication": "Communication Services",
    "materials": "Basic Materials",
    "auto": "Consumer Cyclical",
    "automobile": "Consumer Cyclical",
    "pharma": "Healthcare",
}


def normalize_sector(sector: str | None) -> str | None:
    if sector is None:
        return None
    s = str(sector).strip()
    if not s:
        return None
    return SECTOR_ALIASES.get(s.lower(), s)
