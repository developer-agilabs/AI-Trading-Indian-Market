from __future__ import annotations

import csv
import io
import json
import logging
from datetime import datetime, timedelta
from typing import Any

import requests

from app.config import CACHE_DIR

logger = logging.getLogger(__name__)

NSE_URLS = {
    "nifty50": "https://archives.nseindia.com/content/indices/ind_nifty50list.csv",
    "nifty100": "https://archives.nseindia.com/content/indices/ind_nifty100list.csv",
    "nifty200": "https://archives.nseindia.com/content/indices/ind_nifty200list.csv",
    "nifty500": "https://archives.nseindia.com/content/indices/ind_nifty500list.csv",
    "midcap150": "https://archives.nseindia.com/content/indices/ind_niftymidcap150list.csv",
    "smallcap250": "https://archives.nseindia.com/content/indices/ind_niftysmallcap250list.csv",
}

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept": "text/csv,text/plain,*/*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/",
}

# Curated fallback list of liquid Nifty 50 + Nifty Next 50 + quality Midcap symbols
FALLBACK_STOCKS: list[dict[str, str]] = [
    {"symbol": "RELIANCE", "name": "Reliance Industries Ltd", "sector": "Energy"},
    {"symbol": "TCS", "name": "Tata Consultancy Services Ltd", "sector": "Information Technology"},
    {"symbol": "HDFCBANK", "name": "HDFC Bank Ltd", "sector": "Financial Services"},
    {"symbol": "INFY", "name": "Infosys Ltd", "sector": "Information Technology"},
    {"symbol": "ICICIBANK", "name": "ICICI Bank Ltd", "sector": "Financial Services"},
    {"symbol": "BHARTIARTL", "name": "Bharti Airtel Ltd", "sector": "Telecommunication"},
    {"symbol": "ITC", "name": "ITC Ltd", "sector": "Consumer Staples"},
    {"symbol": "SBIN", "name": "State Bank of India", "sector": "Financial Services"},
    {"symbol": "LT", "name": "Larsen & Toubro Ltd", "sector": "Industrials"},
    {"symbol": "HINDUNILVR", "name": "Hindustan Unilever Ltd", "sector": "Consumer Staples"},
    {"symbol": "BAJFINANCE", "name": "Bajaj Finance Ltd", "sector": "Financial Services"},
    {"symbol": "KOTAKBANK", "name": "Kotak Mahindra Bank Ltd", "sector": "Financial Services"},
    {"symbol": "MARUTI", "name": "Maruti Suzuki India Ltd", "sector": "Automobile"},
    {"symbol": "SUNPHARMA", "name": "Sun Pharmaceutical Industries Ltd", "sector": "Healthcare"},
    {"symbol": "TITAN", "name": "Titan Company Ltd", "sector": "Consumer Discretionary"},
    {"symbol": "AXISBANK", "name": "Axis Bank Ltd", "sector": "Financial Services"},
    {"symbol": "ASIANPAINT", "name": "Asian Paints Ltd", "sector": "Consumer Discretionary"},
    {"symbol": "HCLTECH", "name": "HCL Technologies Ltd", "sector": "Information Technology"},
    {"symbol": "M&M", "name": "Mahindra & Mahindra Ltd", "sector": "Automobile"},
    {"symbol": "ULTRACEMCO", "name": "UltraTech Cement Ltd", "sector": "Materials"},
    {"symbol": "NTPC", "name": "NTPC Ltd", "sector": "Utilities"},
    {"symbol": "POWERGRID", "name": "Power Grid Corporation of India Ltd", "sector": "Utilities"},
    {"symbol": "TATASTEEL", "name": "Tata Steel Ltd", "sector": "Materials"},
    {"symbol": "NESTLEIND", "name": "Nestle India Ltd", "sector": "Consumer Staples"},
    {"symbol": "BAJAJFINSV", "name": "Bajaj Finserv Ltd", "sector": "Financial Services"},
    {"symbol": "ADANIPORTS", "name": "Adani Ports and SEZ Ltd", "sector": "Industrials"},
    {"symbol": "TRENT", "name": "Trent Ltd", "sector": "Consumer Discretionary"},
    {"symbol": "BEL", "name": "Bharat Electronics Ltd", "sector": "Industrials"},
    {"symbol": "HAL", "name": "Hindustan Aeronautics Ltd", "sector": "Industrials"},
    {"symbol": "DIVISLAB", "name": "Divi's Laboratories Ltd", "sector": "Healthcare"},
    {"symbol": "DRREDDY", "name": "Dr. Reddy's Laboratories Ltd", "sector": "Healthcare"},
    {"symbol": "CIPLA", "name": "Cipla Ltd", "sector": "Healthcare"},
    {"symbol": "APOLLOHOSP", "name": "Apollo Hospitals Enterprise Ltd", "sector": "Healthcare"},
    {"symbol": "PIDILITIND", "name": "Pidilite Industries Ltd", "sector": "Materials"},
    {"symbol": "DMART", "name": "Avenue Supermarts Ltd", "sector": "Consumer Discretionary"},
    {"symbol": "SIEMENS", "name": "Siemens Ltd", "sector": "Industrials"},
    {"symbol": "ABB", "name": "ABB India Ltd", "sector": "Industrials"},
    {"symbol": "CGPOWER", "name": "CG Power and Industrial Solutions Ltd", "sector": "Industrials"},
    {"symbol": "POLYCAB", "name": "Polycab India Ltd", "sector": "Industrials"},
    {"symbol": "DIXON", "name": "Dixon Technologies India Ltd", "sector": "Consumer Discretionary"},
    {"symbol": "PERSISTENT", "name": "Persistent Systems Ltd", "sector": "Information Technology"},
    {"symbol": "COFORGE", "name": "Coforge Ltd", "sector": "Information Technology"},
    {"symbol": "LTIM", "name": "LTIMindtree Ltd", "sector": "Information Technology"},
    {"symbol": "NAUKRI", "name": "Info Edge India Ltd", "sector": "Communication Services"},
    {"symbol": "CHOLAFIN", "name": "Cholamandalam Investment & Finance", "sector": "Financial Services"},
    {"symbol": "BAJAJ-AUTO", "name": "Bajaj Auto Ltd", "sector": "Automobile"},
    {"symbol": "EICHERMOT", "name": "Eicher Motors Ltd", "sector": "Automobile"},
    {"symbol": "TVSMOTOR", "name": "TVS Motor Company Ltd", "sector": "Automobile"},
    {"symbol": "VARUN", "name": "Varun Beverages Ltd", "sector": "Consumer Staples"},
    {"symbol": "VBL", "name": "Varun Beverages Ltd", "sector": "Consumer Staples"},
    {"symbol": "HAVELLS", "name": "Havells India Ltd", "sector": "Industrials"},
    {"symbol": "CUMMINSIND", "name": "Cummins India Ltd", "sector": "Industrials"},
    {"symbol": "SRF", "name": "SRF Ltd", "sector": "Materials"},
    {"symbol": "TORNTPHARM", "name": "Torrent Pharmaceuticals Ltd", "sector": "Healthcare"},
    {"symbol": "MAXHEALTH", "name": "Max Healthcare Institute Ltd", "sector": "Healthcare"},
    {"symbol": "INDIGO", "name": "InterGlobe Aviation Ltd", "sector": "Industrials"},
    {"symbol": "ZOMATO", "name": "Eternal Ltd", "sector": "Consumer Discretionary"},
    {"symbol": "ETERNAL", "name": "Eternal Ltd", "sector": "Consumer Discretionary"},
    {"symbol": "ICICIGI", "name": "ICICI Lombard General Insurance", "sector": "Financial Services"},
    {"symbol": "HDFCLIFE", "name": "HDFC Life Insurance Company Ltd", "sector": "Financial Services"},
    {"symbol": "SBILIFE", "name": "SBI Life Insurance Company Ltd", "sector": "Financial Services"},
    {"symbol": "JIOFIN", "name": "Jio Financial Services Ltd", "sector": "Financial Services"},
    {"symbol": "RECLTD", "name": "REC Ltd", "sector": "Financial Services"},
    {"symbol": "PFC", "name": "Power Finance Corporation Ltd", "sector": "Financial Services"},
    {"symbol": "JSWSTEEL", "name": "JSW Steel Ltd", "sector": "Materials"},
    {"symbol": "HINDALCO", "name": "Hindalco Industries Ltd", "sector": "Materials"},
    {"symbol": "GRASIM", "name": "Grasim Industries Ltd", "sector": "Materials"},
    {"symbol": "TECHM", "name": "Tech Mahindra Ltd", "sector": "Information Technology"},
    {"symbol": "WIPRO", "name": "Wipro Ltd", "sector": "Information Technology"},
    {"symbol": "BRITANNIA", "name": "Britannia Industries Ltd", "sector": "Consumer Staples"},
    {"symbol": "COLPAL", "name": "Colgate-Palmolive (India) Ltd", "sector": "Consumer Staples"},
    {"symbol": "TATACONSUM", "name": "Tata Consumer Products Ltd", "sector": "Consumer Staples"},
    {"symbol": "MARICO", "name": "Marico Ltd", "sector": "Consumer Staples"},
    {"symbol": "SOLARINDS", "name": "Solar Industries India Ltd", "sector": "Materials"},
    {"symbol": "ASTRAL", "name": "Astral Ltd", "sector": "Industrials"},
    {"symbol": "SUPREMEIND", "name": "Supreme Industries Ltd", "sector": "Industrials"},
    {"symbol": "KEI", "name": "KEI Industries Ltd", "sector": "Industrials"},
    {"symbol": "KPITTECH", "name": "KPIT Technologies Ltd", "sector": "Information Technology"},
    {"symbol": "TATAELXSI", "name": "Tata Elxsi Ltd", "sector": "Information Technology"},
    {"symbol": "PIIND", "name": "PI Industries Ltd", "sector": "Materials"},
    {"symbol": "ALKEM", "name": "Alkem Laboratories Ltd", "sector": "Healthcare"},
    {"symbol": "LUPIN", "name": "Lupin Ltd", "sector": "Healthcare"},
    {"symbol": "AUROPHARMA", "name": "Aurobindo Pharma Ltd", "sector": "Healthcare"},
    {"symbol": "INDHOTEL", "name": "Indian Hotels Company Ltd", "sector": "Consumer Discretionary"},
    {"symbol": "DLF", "name": "DLF Ltd", "sector": "Real Estate"},
    {"symbol": "LODHA", "name": "Macrotech Developers Ltd", "sector": "Real Estate"},
    {"symbol": "OBEROIRLTY", "name": "Oberoi Realty Ltd", "sector": "Real Estate"},
    {"symbol": "GODREJPROP", "name": "Godrej Properties Ltd", "sector": "Real Estate"},
    {"symbol": "SHRIRAMFIN", "name": "Shriram Finance Ltd", "sector": "Financial Services"},
    {"symbol": "MUTHOOTFIN", "name": "Muthoot Finance Ltd", "sector": "Financial Services"},
    {"symbol": "BSE", "name": "BSE Ltd", "sector": "Financial Services"},
    {"symbol": "CDSL", "name": "Central Depository Services (India) Ltd", "sector": "Financial Services"},
    {"symbol": "HDFCAMC", "name": "HDFC Asset Management Company Ltd", "sector": "Financial Services"},
    {"symbol": "ICICIPRULI", "name": "ICICI Prudential Life Insurance", "sector": "Financial Services"},
    {"symbol": "MANKIND", "name": "Mankind Pharma Ltd", "sector": "Healthcare"},
    {"symbol": "APARINDS", "name": "Apar Industries Ltd", "sector": "Industrials"},
    {"symbol": "KAYNES", "name": "Kaynes Technology India Ltd", "sector": "Information Technology"},
    {"symbol": "BHEL", "name": "Bharat Heavy Electricals Ltd", "sector": "Industrials"},
    {"symbol": "COALINDIA", "name": "Coal India Ltd", "sector": "Energy"},
    {"symbol": "ONGC", "name": "Oil and Natural Gas Corporation Ltd", "sector": "Energy"},
    {"symbol": "GAIL", "name": "GAIL (India) Ltd", "sector": "Utilities"},
]

# Deduplicate fallback (remove old alias duplicates)
_seen = set()
DEDUP_FALLBACK: list[dict[str, str]] = []
for _item in FALLBACK_STOCKS:
    if _item["symbol"] in ("VARUN", "ZOMATO"):
        continue
    if _item["symbol"] not in _seen:
        _seen.add(_item["symbol"])
        DEDUP_FALLBACK.append(_item)


def fetch_universe(universe: str = "nifty500", force_refresh: bool = False) -> list[dict[str, str]]:
    """
    Fetch constituent list for an NSE index. Uses local 24h cache, fetches live NSE CSV,
    and falls back cleanly to a curated liquid Indian stock list if offline/blocked.
    """
    key = universe.lower().strip()
    if key == "starter":
        return list(DEDUP_FALLBACK[:30])
    if key not in NSE_URLS:
        key = "nifty500"

    cache_file = CACHE_DIR / f"{key}.json"
    if not force_refresh and cache_file.exists():
        age = datetime.now() - datetime.fromtimestamp(cache_file.stat().st_mtime)
        if age < timedelta(days=3):
            try:
                data = json.loads(cache_file.read_text(encoding="utf-8"))
                if isinstance(data, list) and len(data) >= 10:
                    return data
            except Exception:
                pass

    url = NSE_URLS[key]
    try:
        session = requests.Session()
        session.headers.update(HEADERS)
        # Warm-up request is optional for archives subdomain, try direct first
        resp = session.get(url, timeout=15)
        if resp.status_code == 200 and "Symbol" in resp.text:
            reader = csv.DictReader(io.StringIO(resp.text))
            items: list[dict[str, str]] = []
            seen_sym: set[str] = set()
            for row in reader:
                sym = (row.get("Symbol") or "").strip().upper()
                if not sym or sym.startswith("DUMMY") or sym in seen_sym:
                    continue
                seen_sym.add(sym)
                items.append({
                    "symbol": sym,
                    "name": (row.get("Company Name") or sym).strip(),
                    "sector": (row.get("Industry") or "").strip(),
                })
            if len(items) >= 20:
                cache_file.write_text(json.dumps(items, indent=2), encoding="utf-8")
                logger.info("Fetched %d constituents for %s from NSE", len(items), key)
                return items
    except Exception as exc:
        logger.warning("Failed to fetch live NSE list for %s: %s", key, exc)

    # Try stale cache if available
    if cache_file.exists():
        try:
            data = json.loads(cache_file.read_text(encoding="utf-8"))
            if isinstance(data, list) and len(data) >= 10:
                return data
        except Exception:
            pass

    logger.info("Using bundled fallback list (%d stocks) for %s", len(DEDUP_FALLBACK), key)
    return list(DEDUP_FALLBACK)
