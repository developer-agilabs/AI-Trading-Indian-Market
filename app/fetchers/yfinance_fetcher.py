from __future__ import annotations

import json
import logging
import math
from datetime import datetime, timezone
from typing import Any

import pandas as pd
import yfinance as yf

from app.config import is_financial_sector
from app.fetchers.corporate_actions import fetch_nse_corporate_actions, merge_corporate_actions

logger = logging.getLogger(__name__)

CRORE = 1e7  # 1 Crore = 10,000,000 INR


def _num(val: Any) -> float | None:
    if val is None:
        return None
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    except (TypeError, ValueError):
        return None


def _round(val: float | None, ndigits: int = 2) -> float | None:
    return round(val, ndigits) if val is not None else None


def _to_pct(val: Any) -> float | None:
    """Convert yfinance decimal ratio (e.g. 0.185) to percentage (18.5)."""
    f = _num(val)
    if f is None:
        return None
    return round(f * 100.0, 2)


def _cagr(end_val: float | None, start_val: float | None, years: float) -> float | None:
    if end_val is None or start_val is None or years <= 0:
        return None
    if start_val <= 0 or end_val <= 0:
        return None
    try:
        return round(((end_val / start_val) ** (1.0 / years) - 1.0) * 100.0, 2)
    except Exception:
        return None


def _pick_row(df: pd.DataFrame | None, candidates: list[str]) -> pd.Series | None:
    if df is None or df.empty:
        return None
    index_map = {str(idx).strip().lower(): idx for idx in df.index}
    for c in candidates:
        key = c.strip().lower()
        if key in index_map:
            return df.loc[index_map[key]]
    for c in candidates:
        key = c.strip().lower()
        for k_lower, orig_idx in index_map.items():
            if key in k_lower:
                return df.loc[orig_idx]
    return None


def _series_points(series: pd.Series | None) -> list[tuple[str, float]]:
    """Return chronologically sorted (FY label, value) pairs."""
    if series is None or series.empty:
        return []
    pts: list[tuple[Any, str, float]] = []
    for col, val in series.items():
        v = _num(val)
        if v is None:
            continue
        if hasattr(col, "year"):
            label = f"FY{str(col.year)[-2:]}" if col.month <= 6 else f"FY{str(col.year + 1)[-2:]}"
            sort_key = col
        else:
            label = str(col)[:10]
            sort_key = label
        pts.append((sort_key, label, v))
    pts.sort(key=lambda x: x[0])
    return [(label, val) for _, label, val in pts]


def _extract_annual_financials(
    income_df: pd.DataFrame | None,
    balance_df: pd.DataFrame | None,
    cashflow_df: pd.DataFrame | None,
) -> tuple[list[dict[str, Any]], dict[str, float | None]]:
    """Build multi-year financial table (INR Cr) and derive 3Y/5Y CAGRs, ROCE, OPM trend, CFO/PAT, IC."""
    rev_s = _pick_row(income_df, ["Total Revenue", "Operating Revenue"])
    pat_s = _pick_row(income_df, ["Net Income", "Net Income Common Stockholders", "Net Income Continuous Operations"])
    ebit_s = _pick_row(income_df, ["EBIT", "Operating Income"])
    ebitda_s = _pick_row(income_df, ["EBITDA", "Normalized EBITDA"])
    interest_s = _pick_row(income_df, ["Interest Expense", "Interest Expense Non Operating"])
    eps_s = _pick_row(income_df, ["Diluted EPS", "Basic EPS"])

    eq_s = _pick_row(balance_df, ["Stockholders Equity", "Total Equity Gross Minority Interest", "Common Stock Equity"])
    debt_s = _pick_row(balance_df, ["Total Debt", "Long Term Debt"])
    cash_s = _pick_row(balance_df, ["Cash And Cash Equivalents", "Cash Cash Equivalents And Short Term Investments"])
    assets_s = _pick_row(balance_df, ["Total Assets"])
    curr_liab_s = _pick_row(balance_df, ["Current Liabilities"])

    cfo_s = _pick_row(cashflow_df, ["Operating Cash Flow", "Cash Flow From Continuing Operating Activities"])
    fcf_s = _pick_row(cashflow_df, ["Free Cash Flow"])
    capex_s = _pick_row(cashflow_df, ["Capital Expenditure"])

    rev_pts = _series_points(rev_s)
    pat_pts = _series_points(pat_s)
    ebit_pts = _series_points(ebit_s)
    ebitda_pts = _series_points(ebitda_s)
    int_pts = _series_points(interest_s)
    eps_pts = _series_points(eps_s)
    eq_pts = _series_points(eq_s)
    debt_pts = _series_points(debt_s)
    cash_pts = _series_points(cash_s)
    assets_pts = _series_points(assets_s)
    cl_pts = _series_points(curr_liab_s)
    cfo_pts = _series_points(cfo_s)
    fcf_pts = _series_points(fcf_s)
    capex_pts = _series_points(capex_s)

    def to_map(pts: list[tuple[str, float]]) -> dict[str, float]:
        return {k: v for k, v in pts}

    all_years = sorted(set(to_map(rev_pts)) | set(to_map(pat_pts)) | set(to_map(cfo_pts)))
    m_rev, m_pat, m_ebit, m_ebitda = to_map(rev_pts), to_map(pat_pts), to_map(ebit_pts), to_map(ebitda_pts)
    m_int, m_eps, m_eq, m_debt = to_map(int_pts), to_map(eps_pts), to_map(eq_pts), to_map(debt_pts)
    m_cash, m_assets, m_cl = to_map(cash_pts), to_map(assets_pts), to_map(cl_pts)
    m_cfo, m_fcf, m_capex = to_map(cfo_pts), to_map(fcf_pts), to_map(capex_pts)

    rows: list[dict[str, Any]] = []
    opm_list: list[float] = []
    cfo_sum_3y = 0.0
    pat_sum_3y = 0.0

    for yr in all_years[-6:]:
        rev = m_rev.get(yr)
        pat = m_pat.get(yr)
        ebit = m_ebit.get(yr)
        ebitda = m_ebitda.get(yr)
        cfo = m_cfo.get(yr)
        fcf = m_fcf.get(yr)
        if fcf is None and cfo is not None and yr in m_capex:
            fcf = cfo + m_capex[yr] if m_capex[yr] < 0 else cfo - m_capex[yr]
        eq = m_eq.get(yr)
        debt = m_debt.get(yr)
        cash = m_cash.get(yr)
        assets = m_assets.get(yr)
        cl = m_cl.get(yr)

        opm_yr = round((ebitda / rev) * 100.0, 2) if (ebitda is not None and rev and rev > 0) else (
            round((ebit / rev) * 100.0, 2) if (ebit is not None and rev and rev > 0) else None
        )
        if opm_yr is not None:
            opm_list.append(opm_yr)
        npm_yr = round((pat / rev) * 100.0, 2) if (pat is not None and rev and rev > 0) else None

        cap_emp = None
        if assets is not None and cl is not None and (assets - cl) > 0:
            cap_emp = assets - cl
        elif eq is not None and debt is not None and (eq + debt) > 0:
            cap_emp = eq + debt
        roce_yr = round((ebit / cap_emp) * 100.0, 2) if (ebit is not None and cap_emp and cap_emp > 0) else None
        roe_yr = round((pat / eq) * 100.0, 2) if (pat is not None and eq and eq > 0) else None

        rows.append({
            "year": yr,
            "revenue_cr": _round(rev / CRORE, 1) if rev is not None else None,
            "ebitda_cr": _round(ebitda / CRORE, 1) if ebitda is not None else None,
            "net_profit_cr": _round(pat / CRORE, 1) if pat is not None else None,
            "cfo_cr": _round(cfo / CRORE, 1) if cfo is not None else None,
            "fcf_cr": _round(fcf / CRORE, 1) if fcf is not None else None,
            "total_debt_cr": _round(debt / CRORE, 1) if debt is not None else None,
            "cash_cr": _round(cash / CRORE, 1) if cash is not None else None,
            "equity_cr": _round(eq / CRORE, 1) if eq is not None else None,
            "eps": _round(m_eps.get(yr), 2),
            "opm": opm_yr,
            "npm": npm_yr,
            "roce": roce_yr,
            "roe": roe_yr,
        })

    # Compute derived metrics
    derived: dict[str, float | None] = {
        "revenue_cagr_3y": None,
        "revenue_cagr_5y": None,
        "profit_cagr_3y": None,
        "profit_cagr_5y": None,
        "revenue_growth_yoy": None,
        "profit_growth_yoy": None,
        "fcf_growth_yoy": None,
        "roce": None,
        "opm": None,
        "opm_3y_avg": None,
        "cfo_to_pat": None,
        "cfo_to_pat_3y": None,
        "interest_coverage": None,
        "free_cash_flow_cr": None,
        "total_debt_cr": None,
        "total_cash_cr": None,
        "revenue_ttm_cr": None,
        "net_profit_ttm_cr": None,
        "ebitda_ttm_cr": None,
    }

    if len(rev_pts) >= 2:
        derived["revenue_growth_yoy"] = _cagr(rev_pts[-1][1], rev_pts[-2][1], 1)
    if len(rev_pts) >= 4:
        derived["revenue_cagr_3y"] = _cagr(rev_pts[-1][1], rev_pts[-4][1], 3)
    elif len(rev_pts) == 3:
        derived["revenue_cagr_3y"] = _cagr(rev_pts[-1][1], rev_pts[0][1], 2)
    if len(rev_pts) >= 6:
        derived["revenue_cagr_5y"] = _cagr(rev_pts[-1][1], rev_pts[-6][1], 5)

    if len(pat_pts) >= 2 and pat_pts[-2][1] > 0 and pat_pts[-1][1] > 0:
        derived["profit_growth_yoy"] = _cagr(pat_pts[-1][1], pat_pts[-2][1], 1)
    if len(pat_pts) >= 4:
        derived["profit_cagr_3y"] = _cagr(pat_pts[-1][1], pat_pts[-4][1], 3)
    elif len(pat_pts) == 3:
        derived["profit_cagr_3y"] = _cagr(pat_pts[-1][1], pat_pts[0][1], 2)
    if len(pat_pts) >= 6:
        derived["profit_cagr_5y"] = _cagr(pat_pts[-1][1], pat_pts[-6][1], 5)

    if len(fcf_pts) >= 2 and fcf_pts[-2][1] > 0 and fcf_pts[-1][1] > 0:
        derived["fcf_growth_yoy"] = _cagr(fcf_pts[-1][1], fcf_pts[-2][1], 1)

    if rows:
        latest = rows[-1]
        derived["roce"] = latest.get("roce")
        derived["opm"] = latest.get("opm")
        derived["free_cash_flow_cr"] = latest.get("fcf_cr")
        derived["total_debt_cr"] = latest.get("total_debt_cr")
        derived["total_cash_cr"] = latest.get("cash_cr")
        derived["revenue_ttm_cr"] = latest.get("revenue_cr")
        derived["net_profit_ttm_cr"] = latest.get("net_profit_cr")
        derived["ebitda_ttm_cr"] = latest.get("ebitda_cr")

        recent_opms = [r["opm"] for r in rows[-3:] if r.get("opm") is not None]
        if recent_opms:
            derived["opm_3y_avg"] = round(sum(recent_opms) / len(recent_opms), 2)

        if latest.get("cfo_cr") is not None and latest.get("net_profit_cr") and latest["net_profit_cr"] > 0:
            derived["cfo_to_pat"] = round(latest["cfo_cr"] / latest["net_profit_cr"], 2)

        for r in rows[-3:]:
            if r.get("cfo_cr") is not None and r.get("net_profit_cr") is not None:
                cfo_sum_3y += r["cfo_cr"]
                pat_sum_3y += r["net_profit_cr"]
        if pat_sum_3y > 0:
            derived["cfo_to_pat_3y"] = round(cfo_sum_3y / pat_sum_3y, 2)

    if ebit_pts and int_pts:
        ebit_latest = ebit_pts[-1][1]
        int_latest = abs(int_pts[-1][1])
        if int_latest > 0:
            derived["interest_coverage"] = round(ebit_latest / int_latest, 2)

    return rows, derived


def fetch_stock_yfinance(symbol: str, exchange: str = "NSE", universe_name: str | None = None) -> dict[str, Any] | None:
    """
    Fetch rich fundamental + multi-year statement + 1Y price history data for an Indian stock via yfinance.
    Tries .NS first (or .BO if exchange == 'BSE'), falls back to the alternate suffix.
    """
    clean_sym = symbol.strip().upper().replace(".NS", "").replace(".BO", "")
    suffixes = [".NS", ".BO"] if exchange.upper() != "BSE" else [".BO", ".NS"]

    info: dict[str, Any] = {}
    ticker_obj = None
    used_exchange = "NSE"

    for suffix in suffixes:
        try:
            t = yf.Ticker(f"{clean_sym}{suffix}")
            candidate_info = t.info or {}
            if candidate_info and (
                candidate_info.get("currentPrice")
                or candidate_info.get("regularMarketPrice")
                or candidate_info.get("previousClose")
                or candidate_info.get("marketCap")
            ):
                info = candidate_info
                ticker_obj = t
                used_exchange = "NSE" if suffix == ".NS" else "BSE"
                break
        except Exception as exc:
            logger.debug("yfinance info failed for %s%s: %s", clean_sym, suffix, exc)

    if ticker_obj is None or not info:
        return None

    # Fetch 1Y daily price history (compact points for chart + 1Y return + moving averages)
    price_history: list[dict[str, Any]] = []
    ret_1y = None
    dma_50 = _round(_num(info.get("fiftyDayAverage")), 2)
    dma_200 = _round(_num(info.get("twoHundredDayAverage")), 2)
    week_52_high = _round(_num(info.get("fiftyTwoWeekHigh")), 2)
    week_52_low = _round(_num(info.get("fiftyTwoWeekLow")), 2)
    cmp_val = _round(
        _num(info.get("currentPrice"))
        or _num(info.get("regularMarketPrice"))
        or _num(info.get("previousClose")),
        2,
    )

    try:
        hist = ticker_obj.history(period="1y", auto_adjust=True)
        if hist is not None and not hist.empty and "Close" in hist.columns:
            closes = hist["Close"].dropna()
            if len(closes) >= 2:
                first_c = float(closes.iloc[0])
                last_c = float(closes.iloc[-1])
                if cmp_val is None:
                    cmp_val = round(last_c, 2)
                if first_c > 0:
                    ret_1y = round(((last_c - first_c) / first_c) * 100.0, 2)
                if dma_50 is None and len(closes) >= 50:
                    dma_50 = round(float(closes.tail(50).mean()), 2)
                if dma_200 is None and len(closes) >= 180:
                    dma_200 = round(float(closes.tail(200).mean()), 2)
                if week_52_high is None:
                    week_52_high = round(float(closes.max()), 2)
                if week_52_low is None:
                    week_52_low = round(float(closes.min()), 2)
            # Sample ~52 points (weekly) for sleek frontend chart
            step = max(1, len(closes) // 60)
            sampled = closes.iloc[::step]
            for dt, price in sampled.items():
                price_history.append({"date": dt.strftime("%Y-%m-%d"), "close": round(float(price), 2)})
            if len(closes) > 0 and (not price_history or price_history[-1]["date"] != closes.index[-1].strftime("%Y-%m-%d")):
                price_history.append({"date": closes.index[-1].strftime("%Y-%m-%d"), "close": round(float(closes.iloc[-1]), 2)})
    except Exception as exc:
        logger.debug("Price history failed for %s: %s", clean_sym, exc)

    # Fetch annual financial statements (with graceful fallback)
    income_df = balance_df = cashflow_df = None
    try:
        income_df = ticker_obj.financials
    except Exception:
        pass
    try:
        balance_df = ticker_obj.balance_sheet
    except Exception:
        pass
    try:
        cashflow_df = ticker_obj.cashflow
    except Exception:
        pass

    annual_rows, derived = _extract_annual_financials(income_df, balance_df, cashflow_df)

    # Normalize core metrics
    sector = info.get("sector") or ""
    industry = info.get("industry") or ""
    is_fin = is_financial_sector(sector, industry)

    mcap_raw = _num(info.get("marketCap"))
    market_cap_cr = _round(mcap_raw / CRORE, 1) if mcap_raw is not None else None

    # Debt/Equity in yfinance is a percentage (e.g., 45.2 means 0.452)
    de_raw = _num(info.get("debtToEquity"))
    debt_to_equity = _round(de_raw / 100.0, 2) if de_raw is not None else None

    div_rate = _round(_num(info.get("dividendRate")), 2)
    div_yield_raw = _num(info.get("dividendYield"))
    dividend_yield = None
    if div_rate is not None and div_rate > 0 and cmp_val and cmp_val > 0:
        # Mathematically exact annual dividend yield (avoids yfinance decimal vs percent ambiguity)
        dividend_yield = round((div_rate / cmp_val) * 100.0, 2)
    elif div_yield_raw is not None:
        # yfinance >= 0.2.50 reports dividendYield directly as percentage (e.g. 0.49 = 0.49%, 4.8 = 4.8%)
        dividend_yield = round(div_yield_raw, 2)

    pct_from_52w = None
    if cmp_val and week_52_high and week_52_high > 0:
        pct_from_52w = round(((cmp_val - week_52_high) / week_52_high) * 100.0, 2)

    fcf_raw = _num(info.get("freeCashflow"))
    fcf_cr = _round(fcf_raw / CRORE, 1) if fcf_raw is not None else derived.get("free_cash_flow_cr")
    fcf_yield = None
    if fcf_cr is not None and market_cap_cr and market_cap_cr > 0:
        fcf_yield = round((fcf_cr / market_cap_cr) * 100.0, 2)

    tot_debt_raw = _num(info.get("totalDebt"))
    tot_cash_raw = _num(info.get("totalCash"))
    rev_ttm_raw = _num(info.get("totalRevenue"))
    ebitda_ttm_raw = _num(info.get("ebitda"))
    ni_ttm_raw = _num(info.get("netIncomeToCommon"))

    # Note: insiders held is approximate promoter+insider holding
    insiders = _to_pct(info.get("heldPercentInsiders"))
    institutions = _to_pct(info.get("heldPercentInstitutions"))

    # Margin precedence: info or derived from statements
    opm = _to_pct(info.get("operatingMargins"))
    if opm is None:
        opm = derived.get("opm")
    npm = _to_pct(info.get("profitMargins"))
    gross_m = _to_pct(info.get("grossMargins"))

    rev_yoy = _to_pct(info.get("revenueGrowth"))
    if rev_yoy is None:
        rev_yoy = derived.get("revenue_growth_yoy")
    pat_yoy = _to_pct(info.get("earningsGrowth"))
    if pat_yoy is None:
        pat_yoy = derived.get("profit_growth_yoy")

    peg = _round(_num(info.get("pegRatio")) or _num(info.get("trailingPegRatio")), 2)

    # Dividends, Stock Splits, Bonus Shares & Official NSE Corporate Actions
    ex_div_ts = _num(info.get("exDividendDate"))
    ex_div_date = (
        datetime.fromtimestamp(ex_div_ts, tz=timezone.utc).strftime("%Y-%m-%d")
        if ex_div_ts and ex_div_ts > 0
        else None
    )
    last_split_ts = _num(info.get("lastSplitDate"))
    last_split_date = (
        datetime.fromtimestamp(last_split_ts, tz=timezone.utc).strftime("%Y-%m-%d")
        if last_split_ts and last_split_ts > 0
        else None
    )
    last_split_factor = info.get("lastSplitFactor") or None
    payout_ratio = _to_pct(info.get("payoutRatio"))
    div_y_5y = _round(_num(info.get("fiveYearAvgDividendYield")), 2)
    last_div_val = _round(_num(info.get("lastDividendValue")), 2)

    yf_divs: list[tuple[str, float]] = []
    yf_splits: list[tuple[str, float]] = []
    try:
        divs_s = ticker_obj.dividends
        if divs_s is not None and not divs_s.empty:
            for dt, val in divs_s.items():
                v = _num(val)
                if v is not None and v > 0:
                    yf_divs.append((dt.strftime("%Y-%m-%d"), v))
    except Exception as exc:
        logger.debug("dividends fetch failed for %s: %s", clean_sym, exc)
    try:
        splits_s = ticker_obj.splits
        if splits_s is not None and not splits_s.empty:
            for dt, val in splits_s.items():
                v = _num(val)
                if v is not None and v > 0:
                    yf_splits.append((dt.strftime("%Y-%m-%d"), v))
    except Exception as exc:
        logger.debug("splits fetch failed for %s: %s", clean_sym, exc)

    nse_actions = fetch_nse_corporate_actions(clean_sym) if used_exchange == "NSE" else []
    ca_bundle = merge_corporate_actions(nse_actions, yf_splits, yf_divs)

    if not dividend_yield and div_rate and cmp_val and cmp_val > 0:
        dividend_yield = round((div_rate / cmp_val) * 100.0, 2)

    record: dict[str, Any] = {
        "symbol": clean_sym,
        "exchange": used_exchange,
        "name": info.get("longName") or info.get("shortName") or clean_sym,
        "sector": sector or None,
        "industry": industry or None,
        "source": "yfinance",
        "is_financial": is_fin,
        "universe_tags_json": json.dumps([universe_name]) if universe_name else None,

        "cmp": cmp_val,
        "market_cap_cr": market_cap_cr,
        "week_52_high": week_52_high,
        "week_52_low": week_52_low,
        "dma_50": dma_50,
        "dma_200": dma_200,
        "pct_from_52w_high": pct_from_52w,
        "return_1y": ret_1y,
        "volume": _num(info.get("averageVolume")),
        "beta": _round(_num(info.get("beta")), 2),

        "pe": _round(_num(info.get("trailingPE")), 2),
        "forward_pe": _round(_num(info.get("forwardPE")), 2),
        "pb": _round(_num(info.get("priceToBook")), 2),
        "ps": _round(_num(info.get("priceToSalesTrailing12Months")), 2),
        "ev_ebitda": _round(_num(info.get("enterpriseToEbitda")), 2),
        "peg": peg,
        "dividend_yield": dividend_yield,
        "fcf_yield": fcf_yield,

        "revenue_cagr_3y": derived.get("revenue_cagr_3y"),
        "revenue_cagr_5y": derived.get("revenue_cagr_5y"),
        "profit_cagr_3y": derived.get("profit_cagr_3y"),
        "profit_cagr_5y": derived.get("profit_cagr_5y"),
        "revenue_growth_yoy": rev_yoy,
        "profit_growth_yoy": pat_yoy,
        "qtr_sales_var": _to_pct(info.get("revenueGrowth")),
        "qtr_profit_var": _to_pct(info.get("earningsQuarterlyGrowth")),
        "fcf_growth_yoy": derived.get("fcf_growth_yoy"),

        "roe": _to_pct(info.get("returnOnEquity")),
        "roce": None if is_fin else derived.get("roce"),
        "roa": _to_pct(info.get("returnOnAssets")),
        "opm": None if is_fin else opm,
        "opm_3y_avg": None if is_fin else derived.get("opm_3y_avg"),
        "npm": npm,
        "gross_margin": gross_m,

        "debt_to_equity": debt_to_equity,
        "interest_coverage": derived.get("interest_coverage"),
        "current_ratio": _round(_num(info.get("currentRatio")), 2),
        "cfo_to_pat": derived.get("cfo_to_pat"),
        "cfo_to_pat_3y": derived.get("cfo_to_pat_3y"),
        "free_cash_flow_cr": fcf_cr,
        "total_debt_cr": _round(tot_debt_raw / CRORE, 1) if tot_debt_raw is not None else derived.get("total_debt_cr"),
        "total_cash_cr": _round(tot_cash_raw / CRORE, 1) if tot_cash_raw is not None else derived.get("total_cash_cr"),
        "promoter_holding": insiders,
        "fii_holding": institutions,

        "revenue_ttm_cr": _round(rev_ttm_raw / CRORE, 1) if rev_ttm_raw is not None else derived.get("revenue_ttm_cr"),
        "net_profit_ttm_cr": _round(ni_ttm_raw / CRORE, 1) if ni_ttm_raw is not None else derived.get("net_profit_ttm_cr"),
        "ebitda_ttm_cr": _round(ebitda_ttm_raw / CRORE, 1) if ebitda_ttm_raw is not None else derived.get("ebitda_ttm_cr"),
        "eps_ttm": _round(_num(info.get("trailingEps")), 2),
        "book_value": _round(_num(info.get("bookValue")), 2),
        "face_value": ca_bundle.get("face_value"),

        "dividend_rate": div_rate,
        "dividend_yield_5y_avg": div_y_5y,
        "payout_ratio": payout_ratio,
        "ex_dividend_date": ex_div_date,
        "last_dividend_value": last_div_val,
        "dividend_growth_5y": ca_bundle.get("dividend_growth_5y"),
        "dividend_streak_years": ca_bundle.get("dividend_streak_years"),
        "last_split_factor": last_split_factor,
        "last_split_date": last_split_date,
        "bonus_count": ca_bundle.get("bonus_count", 0),
        "split_count": ca_bundle.get("split_count", 0),
        "corporate_actions_json": json.dumps(ca_bundle.get("corporate_actions", [])),
        "dividend_history_json": json.dumps(ca_bundle.get("dividend_history", {})),

        "annual_financials_json": json.dumps(annual_rows),
        "price_history_json": json.dumps(price_history),
        "summary": (info.get("longBusinessSummary") or "")[:1200] or None,
    }

    return record
