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

APP_HOST = os.getenv("APP_HOST", "127.0.0.1")
APP_PORT = int(os.getenv("APP_PORT", "8000"))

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
