from __future__ import annotations

import logging
import math
import re
import threading
import time
from datetime import datetime, timezone
from fractions import Fraction
from typing import Any

import requests

logger = logging.getLogger(__name__)

_NSE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/",
}

_session_lock = threading.Lock()
_nse_session: requests.Session | None = None
_nse_session_ts: float = 0.0
_SESSION_TTL = 600.0  # refresh NSE cookies every 10 minutes


def _get_nse_session() -> requests.Session:
    global _nse_session, _nse_session_ts
    with _session_lock:
        now = time.time()
        if _nse_session is None or (now - _nse_session_ts) > _SESSION_TTL:
            s = requests.Session()
            s.headers.update(_NSE_HEADERS)
            try:
                s.get("https://www.nseindia.com", timeout=10)
            except Exception as exc:
                logger.debug("NSE cookie warm-up failed: %s", exc)
            _nse_session = s
            _nse_session_ts = now
        return _nse_session


def _parse_nse_date(raw: str | None) -> str | None:
    if not raw or raw.strip() in ("-", ""):
        return None
    for fmt in ("%d-%b-%Y", "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(raw.strip(), fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return raw.strip()


def _classify_subject(subject: str) -> tuple[str, str | None, float | None]:
    """
    Classify an NSE corporate action subject line.
    Returns (category, ratio_or_label, dividend_amount_inr).
    """
    s = (subject or "").strip()
    sl = s.lower()

    if "bonus" in sl:
        m = re.search(r"(\d+\s*:\s*\d+)", s)
        return "Bonus", (m.group(1).replace(" ", "") if m else None), None
    if "split" in sl or "sub-division" in sl or "sub division" in sl:
        m = re.search(r"from\s+rs\.?\s*([\d\.]+).*?to\s+rs\.?\s*([\d\.]+)", sl)
        if m:
            fv_from, fv_to = m.group(1), m.group(2)
            return "Stock Split", f"₹{fv_from} → ₹{fv_to}", None
        return "Stock Split", None, None
    if "demerger" in sl or "spin" in sl:
        return "Demerger", None, None
    if "buyback" in sl or "buy back" in sl or "buy-back" in sl:
        return "Buyback", None, None
    if "rights" in sl or "right issue" in sl:
        m = re.search(r"(\d+\s*:\s*\d+)", s)
        return "Rights Issue", (m.group(1).replace(" ", "") if m else None), None
    if "dividend" in sl or "div " in sl:
        amt = None
        m = re.search(r"(?:rs\.?|inr|₹)\s*([\d]+(?:\.\d+)?)", sl)
        if m:
            try:
                amt = float(m.group(1))
            except ValueError:
                pass
        subtype = "Dividend"
        if "special" in sl:
            subtype = "Special Dividend"
        elif "interim" in sl:
            subtype = "Interim Dividend"
        elif "final" in sl:
            subtype = "Final Dividend"
        return "Dividend", subtype, amt
    if "agm" in sl or "annual general meeting" in sl:
        return "AGM", None, None
    return "Other", None, None


def fetch_nse_corporate_actions(symbol: str) -> list[dict[str, Any]]:
    """Fetch official corporate actions list for an NSE symbol (Bonus, Split, Dividend, Demerger, Rights, Buyback)."""
    clean = symbol.strip().upper().replace(".NS", "").replace(".BO", "")
    url = f"https://www.nseindia.com/api/corporates-corporateActions?index=equities&symbol={requests.utils.quote(clean)}"
    try:
        sess = _get_nse_session()
        resp = sess.get(url, timeout=12)
        if resp.status_code in (401, 403):
            # Retry once with fresh cookies
            global _nse_session_ts
            _nse_session_ts = 0.0
            sess = _get_nse_session()
            resp = sess.get(url, timeout=12)
        if resp.status_code != 200:
            logger.debug("NSE corporate actions HTTP %s for %s", resp.status_code, clean)
            return []
        payload = resp.json()
        if not isinstance(payload, list):
            return []

        results: list[dict[str, Any]] = []
        for item in payload:
            subject = str(item.get("subject") or "").strip()
            if not subject:
                continue
            category, detail, div_amt = _classify_subject(subject)
            fv_raw = item.get("faceVal")
            face_val = None
            if fv_raw is not None:
                try:
                    face_val = float(str(fv_raw).strip())
                except ValueError:
                    face_val = None
            results.append({
                "date": _parse_nse_date(item.get("exDate")),
                "record_date": _parse_nse_date(item.get("recDate")),
                "category": category,
                "detail": detail,
                "subject": subject,
                "amount": div_amt,
                "face_value": face_val,
                "source": "NSE",
            })
        return results
    except Exception as exc:
        logger.debug("NSE corporate actions failed for %s: %s", clean, exc)
        return []


def _format_yf_split_ratio(ratio: float) -> tuple[str, str]:
    """
    Convert a yfinance split multiplier into (category_guess, human_ratio).
    In Indian equities, Yahoo Finance mixes stock splits and bonus issues in ticker.splits:
    - 1.5 -> 3:2 total shares = 1:2 Bonus
    - 1.25 -> 5:4 total shares = 1:4 Bonus
    - 2.0 -> 2:1 (could be 1:1 Bonus or 2:1 Split)
    - 5.0 / 10.0 -> typically Face Value Split (5:1 / 10:1)
    """
    if ratio <= 0:
        return "Split / Bonus", str(ratio)
    frac = Fraction(ratio).limit_denominator(20)
    num, den = frac.numerator, frac.denominator
    if den > 1 and num > den:
        # e.g., 3/2 -> 1 free share for every 2 held (1:2 Bonus)
        return "Bonus (yf)", f"{num - den}:{den} Bonus ({num}:{den})"
    if ratio in (5.0, 10.0):
        return "Stock Split (yf)", f"{int(ratio)}:1"
    if abs(ratio - round(ratio)) < 1e-4 and ratio >= 2:
        return "Split / Bonus (yf)", f"{int(round(ratio))}:1"
    return "Split / Bonus (yf)", f"{num}:{den}"


def _days_apart(d1: str | None, d2: str | None) -> int:
    if not d1 or not d2:
        return 9999
    try:
        dt1 = datetime.strptime(d1[:10], "%Y-%m-%d")
        dt2 = datetime.strptime(d2[:10], "%Y-%m-%d")
        return abs((dt1 - dt2).days)
    except ValueError:
        return 9999


def merge_corporate_actions(
    nse_actions: list[dict[str, Any]],
    yf_splits: list[tuple[str, float]],
    yf_dividends: list[tuple[str, float]],
) -> dict[str, Any]:
    """
    Combine official NSE corporate actions with full multi-decade yfinance splits & dividends.
    Returns structured corporate_actions list, dividend_history dict, and summary KPIs.
    """
    merged_actions: list[dict[str, Any]] = []
    nse_non_div = [a for a in nse_actions if a["category"] not in ("Dividend", "AGM")]
    nse_divs = [a for a in nse_actions if a["category"] == "Dividend"]

    # Add official NSE non-dividend actions (Bonus, Stock Split, Demerger, Rights, Buyback, Other)
    for a in nse_non_div:
        merged_actions.append(dict(a))

    # Add older yfinance splits/bonuses not already covered by NSE (within +-7 days)
    for dt_str, ratio in yf_splits:
        already = any(
            a["category"] in ("Bonus", "Stock Split") and _days_apart(a.get("date"), dt_str) <= 7
            for a in nse_non_div
        )
        if not already:
            cat_guess, label = _format_yf_split_ratio(ratio)
            merged_actions.append({
                "date": dt_str,
                "record_date": None,
                "category": cat_guess,
                "detail": label,
                "subject": f"{label} (multiplier {ratio:g}x)",
                "amount": None,
                "multiplier": round(ratio, 4),
                "face_value": None,
                "source": "yfinance",
            })

    # Attach multiplier to NSE Bonus / Split records if matched to yf_splits
    for a in merged_actions:
        if a.get("multiplier") is None and a["category"] in ("Bonus", "Stock Split"):
            for dt_str, ratio in yf_splits:
                if _days_apart(a.get("date"), dt_str) <= 7:
                    a["multiplier"] = round(ratio, 4)
                    break

    merged_actions.sort(key=lambda x: x.get("date") or "", reverse=True)

    # Counts & cumulative share multiplier from splits/bonuses
    bonus_count = sum(1 for a in merged_actions if "bonus" in a["category"].lower() and "split / bonus" not in a["category"].lower())
    split_count = sum(1 for a in merged_actions if "stock split" in a["category"].lower())
    split_or_bonus_count = sum(1 for a in merged_actions if a["category"] == "Split / Bonus (yf)")

    cumulative_mult = 1.0
    for _, ratio in yf_splits:
        if ratio and ratio > 0 and not math.isnan(ratio):
            cumulative_mult *= ratio

    # Latest face value reported by NSE
    face_value = None
    for a in nse_actions:
        if a.get("face_value") is not None:
            face_value = a["face_value"]
            break

    # ---------- Dividend History & Metrics ----------
    # Build annual totals (₹/share) from yfinance dividends (adjusted for splits)
    annual_totals: dict[int, float] = {}
    payouts: list[dict[str, Any]] = []

    for dt_str, amt in yf_dividends:
        if amt is None or amt <= 0 or math.isnan(amt):
            continue
        yr = int(dt_str[:4])
        annual_totals[yr] = round(annual_totals.get(yr, 0.0) + float(amt), 2)
        # Try matching NSE dividend subject line for subtype (Interim/Final/Special)
        subtype = "Dividend"
        subject = f"Dividend - ₹{amt:g} Per Share"
        src = "yfinance"
        for na in nse_divs:
            if _days_apart(na.get("date"), dt_str) <= 6:
                subtype = na.get("detail") or "Dividend"
                subject = na.get("subject") or subject
                src = "NSE + yf"
                break
        payouts.append({
            "date": dt_str,
            "amount": round(float(amt), 2),
            "subtype": subtype,
            "subject": subject,
            "source": src,
        })

    # If yfinance had zero dividends but NSE has some, include NSE ones
    if not payouts and nse_divs:
        for na in nse_divs:
            if na.get("date") and na.get("amount"):
                yr = int(na["date"][:4])
                annual_totals[yr] = round(annual_totals.get(yr, 0.0) + float(na["amount"]), 2)
                payouts.append({
                    "date": na["date"],
                    "amount": round(float(na["amount"]), 2),
                    "subtype": na.get("detail") or "Dividend",
                    "subject": na.get("subject") or "",
                    "source": "NSE",
                })

    payouts.sort(key=lambda x: x["date"], reverse=True)

    annual_list = [
        {"year": str(yr), "dividend": round(val, 2)}
        for yr, val in sorted(annual_totals.items())
    ][-10:]

    # Consecutive years streak (counting backwards from latest year present or current year - 1)
    streak = 0
    if annual_totals:
        max_yr = max(annual_totals.keys())
        cur_yr = datetime.now(timezone.utc).year
        start_yr = max_yr if max_yr >= cur_yr - 1 else 0
        if start_yr:
            y = start_yr
            while annual_totals.get(y, 0.0) > 0:
                streak += 1
                y -= 1

    # 5Y Dividend Growth CAGR (use last complete full year vs 5 years earlier if possible)
    div_growth_5y = None
    cur_yr = datetime.now(timezone.utc).year
    full_years = {y: v for y, v in annual_totals.items() if y <= cur_yr and v > 0}
    sorted_yrs = sorted(full_years.keys())
    if len(sorted_yrs) >= 6:
        end_y = sorted_yrs[-1]
        if (end_y - 5) in full_years and full_years[end_y - 5] > 0:
            div_growth_5y = round(((full_years[end_y] / full_years[end_y - 5]) ** (1.0 / 5.0) - 1.0) * 100.0, 2)
    elif len(sorted_yrs) >= 4:
        end_y = sorted_yrs[-1]
        start_y = sorted_yrs[0]
        span = end_y - start_y
        if span >= 3 and full_years[start_y] > 0:
            div_growth_5y = round(((full_years[end_y] / full_years[start_y]) ** (1.0 / span) - 1.0) * 100.0, 2)

    return {
        "corporate_actions": merged_actions[:40],
        "dividend_history": {
            "annual": annual_list,
            "payouts": payouts[:25],
            "total_payouts_recorded": len(payouts),
            "cumulative_split_bonus_multiplier": round(cumulative_mult, 2),
        },
        "bonus_count": bonus_count,
        "split_count": split_count,
        "split_or_bonus_count": split_or_bonus_count,
        "dividend_streak_years": streak,
        "dividend_growth_5y": div_growth_5y,
        "face_value": face_value,
    }
