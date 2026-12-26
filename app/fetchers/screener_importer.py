from __future__ import annotations

import io
import json
import math
import re
from pathlib import Path
from typing import Any

import openpyxl
import pandas as pd

from app.config import is_financial_sector

# Flexible column aliases mapping Screener.in headers -> internal schema fields
COLUMN_ALIASES: dict[str, list[str]] = {
    "symbol": ["nse code", "symbol", "ticker", "nse symbol", "nse", "code", "scrip"],
    "bse_code": ["bse code", "bse", "bse scrip code"],
    "name": ["name", "company name", "company", "stock name"],
    "sector": ["sector", "industry", "broad industry"],
    "industry": ["sub industry", "sub-industry", "industry group", "industry"],
    "cmp": ["cmp rs.", "cmp", "current price", "price", "ltp", "close price"],
    "market_cap_cr": ["mar cap rs.cr.", "market cap", "mar cap", "mcap", "market capitalization"],
    "pe": ["p/e", "pe", "price to earning", "stock p/e", "pe ratio"],
    "pb": ["price to book value", "p/b", "pb", "price/book"],
    "ev_ebitda": ["ev / ebitda", "ev/ebitda", "evebitda"],
    "peg": ["peg ratio", "peg"],
    "ps": ["price to sales", "p/s", "ps"],
    "dividend_yield": ["div yld %", "dividend yield", "div yield"],
    "roce": ["roce %", "roce", "return on capital employed"],
    "roe": ["roe %", "roe", "return on equity"],
    "roa": ["return on assets", "roa %", "roa"],
    "debt_to_equity": ["debt / eq", "debt/eq", "debt to equity", "d/e"],
    "interest_coverage": ["interest coverage ratio", "interest coverage", "icr"],
    "current_ratio": ["current ratio"],
    "opm": ["opm %", "opm", "operating profit margin", "opm latest quarter %"],
    "npm": ["npm %", "npm", "net profit margin"],
    "revenue_cagr_3y": ["sales growth 3years", "sales growth 3yrs", "sales var 3yrs %", "revenue cagr 3y"],
    "revenue_cagr_5y": ["sales growth 5years", "sales growth 5yrs", "sales var 5yrs %", "revenue cagr 5y"],
    "profit_cagr_3y": ["profit growth 3years", "profit growth 3yrs", "profit var 3yrs %", "profit cagr 3y"],
    "profit_cagr_5y": ["profit growth 5years", "profit growth 5yrs", "profit var 5yrs %", "profit cagr 5y"],
    "revenue_growth_yoy": ["sales growth", "sales growth %", "sales var %"],
    "profit_growth_yoy": ["profit growth", "profit growth %", "profit var %"],
    "qtr_sales_var": ["qtr sales var %", "qtr sales var", "sales growth qtr %"],
    "qtr_profit_var": ["qtr profit var %", "qtr profit var", "profit growth qtr %"],
    "promoter_holding": ["promoter holding %", "promoter holding", "promoters %"],
    "promoter_pledge": ["pledged percentage", "pledged %", "promoter pledge %", "pledge %"],
    "fii_holding": ["fii holding %", "fii %", "fiis %"],
    "dii_holding": ["dii holding %", "dii %", "diis %"],
    "cfo_to_pat": ["cfo/pat", "cfo / pat", "cash flow to net profit"],
    "revenue_ttm_cr": ["sales rs.cr.", "sales 12m rs.cr.", "sales qtr rs.cr.", "revenue rs.cr."],
    "net_profit_ttm_cr": ["np 12m rs.cr.", "net profit rs.cr.", "profit after tax rs.cr.", "np qtr rs.cr."],
    "free_cash_flow_cr": ["free cash flow rs.cr.", "fcf rs.cr.", "free cash flow"],
    "total_debt_cr": ["debt rs.cr.", "total debt rs.cr.", "borrowings rs.cr."],
    "eps_ttm": ["eps rs.", "eps 12m rs.", "eps"],
    "book_value": ["book value rs.", "bv rs.", "book value"],
    "face_value": ["face value rs.", "face value"],
    "week_52_high": ["52w high", "high price", "52 week high"],
    "week_52_low": ["52w low", "low price", "52 week low"],
    "return_1y": ["return over 1year %", "1yr return %", "1y return"],
    "return_3y_cagr": ["return over 3years %", "3yr return %"],
    "dma_50": ["dma 50", "50 dma"],
    "dma_200": ["dma 200", "200 dma"],
}


def _norm_header(h: str) -> str:
    return re.sub(r"\s+", " ", str(h or "").strip().lower())


def _clean_float(val: Any) -> float | None:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        if math.isnan(float(val)) or math.isinf(float(val)):
            return None
        return float(val)
    s = str(val).strip()
    if s == "" or s.lower() in ("nan", "none", "-", "n/a", "na", "--"):
        return None
    s = s.replace(",", "").replace("₹", "").replace("Rs.", "").replace("Cr.", "").replace("%", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def _derive_symbol(raw_sym: str | None, bse_code: str | None, name: str | None) -> str | None:
    if raw_sym:
        clean = str(raw_sym).strip().upper().replace(".NS", "").replace(".BO", "")
        if clean and clean.lower() not in ("nan", "none", "-"):
            return re.sub(r"[^A-Z0-9&\-]", "", clean)
    if name:
        # Clean fallback symbol slug from company name if NSE code missing
        slug = re.sub(r"\b(ltd|limited|india|ind|pvt|private|corp|corporation|co|inc|the)\b", "", str(name), flags=re.I)
        slug = re.sub(r"[^A-Za-z0-9]", "", slug).upper()
        if slug:
            return slug[:12]
    if bse_code:
        code = re.sub(r"\.0$", "", str(bse_code).strip())
        if code:
            return f"BSE-{code}"
    return None


def _match_columns(headers: list[str]) -> dict[str, str]:
    """Map actual DataFrame column names -> internal field names."""
    norm_to_orig = {_norm_header(h): h for h in headers}
    mapping: dict[str, str] = {}
    used_cols: set[str] = set()

    # Exact alias match first
    for field, aliases in COLUMN_ALIASES.items():
        for alias in aliases:
            if alias in norm_to_orig and norm_to_orig[alias] not in used_cols:
                mapping[field] = norm_to_orig[alias]
                used_cols.add(norm_to_orig[alias])
                break

    # Substring fallback for fields not matched yet
    for field, aliases in COLUMN_ALIASES.items():
        if field in mapping:
            continue
        for alias in aliases:
            if len(alias) < 4:
                continue
            for nh, orig in norm_to_orig.items():
                if orig in used_cols:
                    continue
                if alias in nh:
                    mapping[field] = orig
                    used_cols.add(orig)
                    break
            if field in mapping:
                break
    return mapping


def _parse_single_company_excel(content: bytes, filename: str) -> list[dict[str, Any]] | None:
    """
    Detect and parse Screener.in single-company 'Export to Excel' workbook (has 'Data Sheet').
    """
    try:
        wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True, read_only=True)
    except Exception:
        return None

    if "Data Sheet" not in wb.sheetnames:
        wb.close()
        return None

    ws = wb["Data Sheet"]
    rows = list(ws.iter_rows(values_only=True))
    wb.close()

    if not rows:
        return None

    company_name = None
    section = None
    data: dict[str, dict[str, list[Any]]] = {}
    dates: dict[str, list[str]] = {}

    for r in rows:
        if not r or all(v is None for v in r):
            continue
        first = str(r[0]).strip() if r[0] is not None else ""
        fl = first.lower()

        if fl == "company name" and len(r) > 1 and r[1]:
            company_name = str(r[1]).strip()
            continue

        if fl in ("profit & loss", "quarters", "balance sheet", "cash flow:", "cash flow", "price:", "derived:"):
            section = fl.rstrip(":")
            data.setdefault(section, {})
            continue

        if section and fl == "report date":
            lbls = []
            for v in r[1:]:
                if hasattr(v, "year"):
                    lbls.append(f"FY{str(v.year)[-2:]}" if v.month <= 6 else f"FY{str(v.year + 1)[-2:]}")
                elif v is not None:
                    lbls.append(str(v)[:10])
                else:
                    lbls.append("")
            dates[section] = lbls
            continue

        if section and first:
            data[section][fl] = list(r[1:])

    if not company_name:
        company_name = Path(filename).stem.replace("_", " ").title()

    sym = _derive_symbol(None, None, company_name)
    if not sym:
        return None

    pnl = data.get("profit & loss", {})
    bs = data.get("balance sheet", {})
    cf = data.get("cash flow", {})
    yr_labels = dates.get("profit & loss", [])

    def latest(sec: dict[str, list[Any]], key_contains: str) -> float | None:
        for k, vals in sec.items():
            if key_contains in k:
                clean = [_clean_float(v) for v in vals]
                clean = [v for v in clean if v is not None]
                return clean[-1] if clean else None
        return None

    def series(sec: dict[str, list[Any]], key_contains: str) -> list[float | None]:
        for k, vals in sec.items():
            if key_contains in k:
                return [_clean_float(v) for v in vals]
        return []

    sales_s = series(pnl, "sales")
    pat_s = series(pnl, "net profit")
    ebitda_s = series(pnl, "operating profit")
    cfo_s = series(cf, "cash from operating")
    debt_s = series(bs, "borrowings")
    eq_cap_s = series(bs, "equity share capital")
    res_s = series(bs, "reserves")

    annual_rows: list[dict[str, Any]] = []
    for i, label in enumerate(yr_labels):
        if not label:
            continue
        rev = sales_s[i] if i < len(sales_s) else None
        pat = pat_s[i] if i < len(pat_s) else None
        ebitda = ebitda_s[i] if i < len(ebitda_s) else None
        cfo = cfo_s[i] if i < len(cfo_s) else None
        debt = debt_s[i] if i < len(debt_s) else None
        eq = None
        ec = eq_cap_s[i] if i < len(eq_cap_s) else None
        rs = res_s[i] if i < len(res_s) else None
        if ec is not None or rs is not None:
            eq = (ec or 0.0) + (rs or 0.0)
        annual_rows.append({
            "year": label,
            "revenue_cr": rev,
            "ebitda_cr": ebitda,
            "net_profit_cr": pat,
            "cfo_cr": cfo,
            "fcf_cr": None,
            "total_debt_cr": debt,
            "cash_cr": None,
            "equity_cr": eq,
            "eps": None,
            "opm": round((ebitda / rev) * 100, 2) if (ebitda is not None and rev and rev > 0) else None,
            "npm": round((pat / rev) * 100, 2) if (pat is not None and rev and rev > 0) else None,
            "roce": None,
            "roe": round((pat / eq) * 100, 2) if (pat is not None and eq and eq > 0) else None,
        })

    def cagr_from_list(vals: list[float | None], yrs: int) -> float | None:
        clean = [v for v in vals if v is not None]
        if len(clean) >= yrs + 1 and clean[-(yrs + 1)] > 0 and clean[-1] > 0:
            return round(((clean[-1] / clean[-(yrs + 1)]) ** (1.0 / yrs) - 1.0) * 100.0, 2)
        return None

    cmp_val = None
    for k, vals in data.get("price", {}).items():
        clean = [_clean_float(v) for v in vals if _clean_float(v) is not None]
        if clean:
            cmp_val = clean[-1]
            break

    latest_cfo = latest(cf, "cash from operating")
    latest_pat = latest(pnl, "net profit")
    cfo_pat = round(latest_cfo / latest_pat, 2) if (latest_cfo is not None and latest_pat and latest_pat > 0) else None

    rec: dict[str, Any] = {
        "symbol": sym,
        "name": company_name,
        "source": "screener_excel",
        "cmp": cmp_val,
        "revenue_ttm_cr": latest(pnl, "sales"),
        "net_profit_ttm_cr": latest_pat,
        "ebitda_ttm_cr": latest(pnl, "operating profit"),
        "revenue_cagr_3y": cagr_from_list(sales_s, 3),
        "revenue_cagr_5y": cagr_from_list(sales_s, 5),
        "profit_cagr_3y": cagr_from_list(pat_s, 3),
        "profit_cagr_5y": cagr_from_list(pat_s, 5),
        "total_debt_cr": latest(bs, "borrowings"),
        "cfo_to_pat": cfo_pat,
        "annual_financials_json": json.dumps(annual_rows[-8:]) if annual_rows else None,
        "is_financial": is_financial_sector(company_name, None),
    }
    return [rec]


def parse_screener_file(content: bytes, filename: str) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
    """
    Parse an uploaded Screener.in CSV or Excel file.
    Returns (format_detected, normalized_records, metadata).
    """
    ext = Path(filename).suffix.lower()
    if ext in (".xlsx", ".xlsm"):
        single = _parse_single_company_excel(content, filename)
        if single is not None:
            return "screener_single_company_xlsx", single, {"note": "Parsed Screener.in Data Sheet workbook"}

    # Parse tabular CSV / Excel export
    if ext == ".csv":
        df = None
        for enc in ("utf-8-sig", "utf-8", "latin-1", "cp1252"):
            try:
                df = pd.read_csv(io.BytesIO(content), encoding=enc)
                break
            except Exception:
                continue
        if df is None:
            raise ValueError("Unable to decode CSV file. Please export as UTF-8 CSV from Screener.in.")
        fmt = "screener_table_csv"
    elif ext in (".xlsx", ".xls", ".xlsm"):
        df = pd.read_excel(io.BytesIO(content))
        fmt = "screener_table_xlsx"
    else:
        raise ValueError(f"Unsupported file type '{ext}'. Upload .csv or .xlsx files.")

    if df.empty:
        raise ValueError("Uploaded file has no rows.")

    col_map = _match_columns(list(df.columns))
    if not any(k in col_map for k in ("symbol", "name", "bse_code")):
        raise ValueError(
            "Could not detect stock identifier column. Expected columns like 'NSE Code', 'Name', or 'Symbol'."
        )

    numeric_fields = {
        "cmp", "market_cap_cr", "pe", "pb", "ev_ebitda", "peg", "ps", "dividend_yield",
        "roce", "roe", "roa", "debt_to_equity", "interest_coverage", "current_ratio",
        "opm", "npm", "revenue_cagr_3y", "revenue_cagr_5y", "profit_cagr_3y", "profit_cagr_5y",
        "revenue_growth_yoy", "profit_growth_yoy", "qtr_sales_var", "qtr_profit_var",
        "promoter_holding", "promoter_pledge", "fii_holding", "dii_holding",
        "cfo_to_pat", "revenue_ttm_cr", "net_profit_ttm_cr", "free_cash_flow_cr",
        "total_debt_cr", "eps_ttm", "book_value", "face_value",
        "week_52_high", "week_52_low", "return_1y", "return_3y_cagr", "dma_50", "dma_200",
    }

    records: list[dict[str, Any]] = []
    for _, row in df.iterrows():
        raw_sym = row.get(col_map["symbol"]) if "symbol" in col_map else None
        raw_bse = row.get(col_map["bse_code"]) if "bse_code" in col_map else None
        raw_name = row.get(col_map["name"]) if "name" in col_map else None

        sym = _derive_symbol(
            str(raw_sym) if raw_sym is not None and not pd.isna(raw_sym) else None,
            str(raw_bse) if raw_bse is not None and not pd.isna(raw_bse) else None,
            str(raw_name) if raw_name is not None and not pd.isna(raw_name) else None,
        )
        if not sym:
            continue

        rec: dict[str, Any] = {
            "symbol": sym,
            "exchange": "NSE" if raw_sym is not None and not pd.isna(raw_sym) else "BSE",
            "source": "screener_import",
        }
        if raw_name is not None and not pd.isna(raw_name):
            rec["name"] = str(raw_name).strip()
        if raw_bse is not None and not pd.isna(raw_bse):
            rec["bse_code"] = re.sub(r"\.0$", "", str(raw_bse).strip())
        if "sector" in col_map and not pd.isna(row.get(col_map["sector"])):
            rec["sector"] = str(row.get(col_map["sector"])).strip()
        if "industry" in col_map and not pd.isna(row.get(col_map["industry"])):
            rec["industry"] = str(row.get(col_map["industry"])).strip()

        rec["is_financial"] = is_financial_sector(rec.get("sector") or rec.get("name"), rec.get("industry"))

        for field in numeric_fields:
            if field in col_map:
                val = _clean_float(row.get(col_map[field]))
                if val is not None:
                    rec[field] = round(val, 2)

        # Compute derived pct_from_52w_high if available
        if rec.get("cmp") and rec.get("week_52_high") and rec["week_52_high"] > 0:
            rec["pct_from_52w_high"] = round(((rec["cmp"] - rec["week_52_high"]) / rec["week_52_high"]) * 100.0, 2)

        records.append(rec)

    meta = {
        "columns_total": len(df.columns),
        "columns_mapped": col_map,
        "rows_parsed": len(records),
    }
    return fmt, records, meta
