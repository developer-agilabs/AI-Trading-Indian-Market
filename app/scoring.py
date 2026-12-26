from __future__ import annotations

import json
import math
from typing import Any

from app.config import DEFAULT_WEIGHTS, is_financial_sector


def _is_valid(val: Any) -> bool:
    if val is None:
        return False
    try:
        f = float(val)
        return not (math.isnan(f) or math.isinf(f))
    except (TypeError, ValueError):
        return False


def _clamp(val: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, val))


def _piecewise(val: float, points: list[tuple[float, float]]) -> float:
    """Linearly interpolate value along sorted (x, score) control points."""
    if val <= points[0][0]:
        return points[0][1]
    if val >= points[-1][0]:
        return points[-1][1]
    for i in range(len(points) - 1):
        x0, y0 = points[i]
        x1, y1 = points[i + 1]
        if x0 <= val <= x1:
            t = (val - x0) / (x1 - x0) if x1 != x0 else 0.0
            return y0 + t * (y1 - y0)
    return 50.0


def _weighted_avg(items: list[tuple[str, float | None, float, float | None]]) -> tuple[float, float, list[dict[str, Any]]]:
    """
    items: list of (label, raw_value, weight, sub_score_0_100)
    Returns (pillar_score_0_100, coverage_ratio_0_1, details_list)
    """
    total_possible = sum(w for _, _, w, _ in items)
    used_weight = 0.0
    weighted_sum = 0.0
    details = []
    for label, raw, w, s in items:
        if s is not None:
            used_weight += w
            weighted_sum += s * w
            details.append({"metric": label, "value": raw, "score": round(s, 1), "weight": w, "available": True})
        else:
            details.append({"metric": label, "value": None, "score": None, "weight": w, "available": False})
    score = (weighted_sum / used_weight) if used_weight > 0 else 50.0
    coverage = (used_weight / total_possible) if total_possible > 0 else 0.0
    return round(_clamp(score), 1), coverage, details


def grade_from_score(score: float) -> str:
    if score >= 82:
        return "A+"
    if score >= 74:
        return "A"
    if score >= 66:
        return "B+"
    if score >= 58:
        return "B"
    if score >= 45:
        return "C"
    return "D"


def _compute_valuation_zone(val_score: float, pe: float | None, peg: float | None, is_fin: bool) -> str:
    if peg is not None and _is_valid(peg) and 0 < peg <= 1.25 and val_score >= 60:
        return "Attractive (GARP)"
    if val_score >= 72:
        return "Undervalued"
    if val_score >= 52:
        return "Fair Value"
    if val_score >= 35:
        return "Slightly Expensive"
    if pe is not None and _is_valid(pe) and pe > 75 and not is_fin:
        return "Priced for Perfection"
    return "Expensive"


def score_stock(stock: dict[str, Any], weights: dict[str, float] | None = None) -> dict[str, Any]:
    """
    Calculate a sector-aware 0-100 long-term fundamental score for an Indian stock.
    Returns dict of scoring columns ready for DB persistence.
    """
    w = weights or DEFAULT_WEIGHTS
    is_fin = bool(stock.get("is_financial")) or is_financial_sector(stock.get("sector"), stock.get("industry"))

    def g(k: str) -> float | None:
        v = stock.get(k)
        return float(v) if _is_valid(v) else None

    # ---------- 1. GROWTH PILLAR ----------
    rev_3y = g("revenue_cagr_3y")
    rev_5y = g("revenue_cagr_5y")
    pat_3y = g("profit_cagr_3y")
    pat_5y = g("profit_cagr_5y")
    rev_yoy = g("revenue_growth_yoy")
    pat_yoy = g("profit_growth_yoy")
    qtr_sales = g("qtr_sales_var")
    qtr_pat = g("qtr_profit_var")
    fcf_g = g("fcf_growth_yoy")

    rev_cagr_pts = [(-15, 0), (0, 22), (8, 45), (15, 70), (25, 90), (35, 100)]
    pat_cagr_pts = [(-20, 0), (0, 20), (10, 46), (18, 72), (28, 92), (40, 100)]
    yoy_pts = [(-25, 0), (0, 25), (10, 50), (20, 75), (35, 92), (50, 100)]

    s_rev_3y = _piecewise(rev_3y, rev_cagr_pts) if rev_3y is not None else None
    s_rev_5y = _piecewise(rev_5y, rev_cagr_pts) if rev_5y is not None else None
    s_pat_3y = _piecewise(pat_3y, pat_cagr_pts) if pat_3y is not None else None
    s_pat_5y = _piecewise(pat_5y, pat_cagr_pts) if pat_5y is not None else None
    s_rev_yoy = _piecewise(rev_yoy, yoy_pts) if rev_yoy is not None else None
    s_pat_yoy = _piecewise(pat_yoy, yoy_pts) if pat_yoy is not None else None
    s_qtr_sales = _piecewise(qtr_sales, yoy_pts) if qtr_sales is not None else None
    s_qtr_pat = _piecewise(qtr_pat, yoy_pts) if qtr_pat is not None else None
    s_fcf_g = _piecewise(fcf_g, [(-30, 10), (0, 40), (15, 75), (35, 100)]) if fcf_g is not None else None

    growth_score, growth_cov, growth_details = _weighted_avg([
        ("Revenue CAGR 3Y %", rev_3y, 20, s_rev_3y),
        ("Revenue CAGR 5Y %", rev_5y, 12, s_rev_5y),
        ("Profit CAGR 3Y %", pat_3y, 24, s_pat_3y),
        ("Profit CAGR 5Y %", pat_5y, 12, s_pat_5y),
        ("Revenue Growth YoY %", rev_yoy, 10, s_rev_yoy),
        ("Profit Growth YoY %", pat_yoy, 10, s_pat_yoy),
        ("Qtr Sales Var %", qtr_sales, 4, s_qtr_sales),
        ("Qtr Profit Var %", qtr_pat, 4, s_qtr_pat),
        ("FCF Growth YoY %", fcf_g, 4, s_fcf_g),
    ])

    # ---------- 2. PROFITABILITY & MOAT PILLAR ----------
    roe = g("roe")
    roce = g("roce")
    roa = g("roa")
    opm = g("opm")
    opm_3y = g("opm_3y_avg")
    npm = g("npm")

    if is_fin:
        s_roe = _piecewise(roe, [(0, 5), (8, 30), (12, 55), (16, 80), (20, 95), (25, 100)]) if roe is not None else None
        s_roa = _piecewise(roa, [(0, 5), (0.8, 35), (1.3, 60), (1.8, 82), (2.5, 96), (3.5, 100)]) if roa is not None else None
        s_npm = _piecewise(npm, [(0, 10), (10, 45), (18, 70), (25, 88), (35, 100)]) if npm is not None else None
        prof_score, prof_cov, prof_details = _weighted_avg([
            ("ROE %", roe, 45, s_roe),
            ("ROA %", roa, 35, s_roa),
            ("Net Margin %", npm, 20, s_npm),
        ])
    else:
        s_roe = _piecewise(roe, [(0, 5), (10, 35), (15, 62), (20, 82), (28, 95), (35, 100)]) if roe is not None else None
        s_roce = _piecewise(roce, [(0, 5), (10, 30), (15, 55), (20, 78), (28, 93), (38, 100)]) if roce is not None else None
        s_opm = _piecewise(opm, [(0, 5), (8, 35), (15, 62), (22, 82), (30, 95), (40, 100)]) if opm is not None else None
        s_npm = _piecewise(npm, [(0, 5), (5, 32), (10, 58), (15, 78), (22, 93), (30, 100)]) if npm is not None else None
        opm_trend = (opm - opm_3y) if (opm is not None and opm_3y is not None) else None
        s_opm_trend = _piecewise(opm_trend, [(-8, 15), (-2, 40), (0, 58), (3, 82), (6, 100)]) if opm_trend is not None else None
        prof_score, prof_cov, prof_details = _weighted_avg([
            ("ROCE %", roce, 30, s_roce),
            ("ROE %", roe, 25, s_roe),
            ("OPM %", opm, 20, s_opm),
            ("Net Margin %", npm, 15, s_npm),
            ("Margin Expansion (pp)", opm_trend, 10, s_opm_trend),
        ])

    # ---------- 3. FINANCIAL HEALTH & QUALITY PILLAR ----------
    de = g("debt_to_equity")
    ic = g("interest_coverage")
    cr = g("current_ratio")
    cfo_pat = g("cfo_to_pat_3y") if g("cfo_to_pat_3y") is not None else g("cfo_to_pat")
    prom = g("promoter_holding")
    pledge = g("promoter_pledge")

    s_prom = _piecewise(prom, [(0, 35), (25, 48), (40, 62), (55, 80), (70, 95), (75, 100)]) if prom is not None else None
    s_pledge = _piecewise(pledge, [(0, 100), (2, 85), (10, 55), (25, 25), (50, 5)]) if pledge is not None else None
    s_cfo = _piecewise(cfo_pat, [(-0.5, 0), (0.3, 25), (0.7, 55), (1.0, 82), (1.3, 95), (1.6, 100)]) if cfo_pat is not None else None

    if is_fin:
        # Banks/NBFCs naturally carry high leverage; focus on ROE/ROA (above), promoter/pledge, and cash quality if available
        s_de_fin = _piecewise(de, [(0, 90), (4, 80), (7, 65), (10, 45), (14, 25)]) if de is not None else None
        health_score, health_cov, health_details = _weighted_avg([
            ("Leverage Ratio (D/E)", de, 30, s_de_fin),
            ("Promoter Holding %", prom, 35, s_prom),
            ("Promoter Pledge %", pledge, 35, s_pledge),
        ])
        if health_cov == 0:
            # Neutral baseline for financials when Screener promoter data isn't uploaded yet
            health_score = round(_clamp((prof_score * 0.55) + 30.0), 1)
    else:
        s_de = _piecewise(de, [(0, 100), (0.15, 95), (0.4, 80), (0.8, 58), (1.5, 30), (2.5, 10), (4.0, 0)]) if de is not None else None
        s_ic = _piecewise(ic, [(0, 0), (1.5, 15), (3, 45), (6, 72), (12, 90), (25, 100)]) if ic is not None else None
        s_cr = _piecewise(cr, [(0.4, 10), (0.9, 40), (1.3, 72), (2.0, 92), (3.5, 95), (6.0, 80)]) if cr is not None else None
        health_score, health_cov, health_details = _weighted_avg([
            ("Debt / Equity", de, 26, s_de),
            ("Interest Coverage (x)", ic, 18, s_ic),
            ("Current Ratio", cr, 12, s_cr),
            ("CFO / PAT Ratio", cfo_pat, 24, s_cfo),
            ("Promoter Holding %", prom, 10, s_prom),
            ("Promoter Pledge %", pledge, 10, s_pledge),
        ])

    # ---------- 4. VALUATION PILLAR ----------
    pe = g("pe")
    pb = g("pb")
    ev_eb = g("ev_ebitda")
    peg = g("peg")
    ps = g("ps")
    fcf_y = g("fcf_yield")

    # Derive PEG if missing and we have PE + positive profit growth
    growth_ref = pat_3y if (pat_3y is not None and pat_3y > 0) else pat_yoy
    derived_peg = peg
    if derived_peg is None and pe is not None and pe > 0 and growth_ref is not None and growth_ref >= 5:
        derived_peg = round(pe / growth_ref, 2)

    if is_fin:
        s_pe = _piecewise(pe, [(0, 20), (8, 95), (14, 82), (20, 65), (28, 42), (40, 20), (60, 5)]) if (pe is not None and pe > 0) else (5.0 if (pe is not None and pe <= 0) else None)
        s_pb = _piecewise(pb, [(0, 20), (1.0, 95), (2.0, 80), (3.2, 60), (4.5, 40), (6.5, 18)]) if (pb is not None and pb > 0) else None
        s_peg = _piecewise(derived_peg, [(0.3, 100), (0.8, 92), (1.2, 76), (1.8, 52), (2.5, 28), (4.0, 8)]) if (derived_peg is not None and derived_peg > 0) else None
        val_score, val_cov, val_details = _weighted_avg([
            ("P/E Ratio", pe, 35, s_pe),
            ("P/B Ratio", pb, 40, s_pb),
            ("PEG Ratio", derived_peg, 25, s_peg),
        ])
    else:
        s_pe = _piecewise(pe, [(5, 92), (15, 90), (25, 74), (35, 55), (50, 35), (70, 15), (100, 3)]) if (pe is not None and pe > 0) else (5.0 if (pe is not None and pe <= 0) else None)
        s_peg = _piecewise(derived_peg, [(0.3, 100), (0.8, 92), (1.2, 78), (1.8, 55), (2.5, 30), (3.5, 12), (5.0, 3)]) if (derived_peg is not None and derived_peg > 0) else None
        s_ev = _piecewise(ev_eb, [(3, 95), (10, 88), (16, 70), (24, 50), (35, 28), (55, 8)]) if (ev_eb is not None and ev_eb > 0) else None
        s_fcf_y = _piecewise(fcf_y, [(-2, 10), (0, 30), (2, 60), (4, 82), (7, 96), (10, 100)]) if fcf_y is not None else None
        s_ps = _piecewise(ps, [(0.5, 92), (2, 80), (4, 60), (8, 38), (15, 15), (25, 5)]) if (ps is not None and ps > 0) else None
        val_score, val_cov, val_details = _weighted_avg([
            ("P/E Ratio", pe, 28, s_pe),
            ("PEG Ratio", derived_peg, 26, s_peg),
            ("EV / EBITDA", ev_eb, 22, s_ev),
            ("FCF Yield %", fcf_y, 14, s_fcf_y),
            ("P/S Ratio", ps, 10, s_ps),
        ])

    # ---------- 5. MOMENTUM / STRUCTURE PILLAR ----------
    pct_52h = g("pct_from_52w_high")
    cmp_val = g("cmp")
    dma50 = g("dma_50")
    dma200 = g("dma_200")
    ret1y = g("return_1y")
    div_y = g("dividend_yield")

    # Sweet spot: near highs or healthy 5-18% pullback; penalize severe broken charts (>45% below peak)
    s_52h = _piecewise(pct_52h, [(-60, 12), (-35, 35), (-20, 62), (-8, 88), (0, 95)]) if pct_52h is not None else None
    s_trend = None
    trend_val = None
    if cmp_val and dma200:
        pct_above_200 = ((cmp_val - dma200) / dma200) * 100.0
        trend_val = round(pct_above_200, 1)
        s_trend = _piecewise(pct_above_200, [(-30, 10), (-10, 38), (0, 58), (10, 82), (25, 92), (45, 78)])
        if dma50 and cmp_val > dma50 and dma50 > dma200:
            s_trend = _clamp(s_trend + 8)
    s_ret1y = _piecewise(ret1y, [(-40, 10), (-10, 32), (5, 52), (20, 76), (40, 90), (80, 96)]) if ret1y is not None else None
    s_div = _piecewise(div_y, [(0, 42), (0.5, 58), (1.5, 76), (3.0, 90), (5.0, 94)]) if div_y is not None else None

    mom_score, mom_cov, mom_details = _weighted_avg([
        ("From 52W High %", pct_52h, 30, s_52h),
        ("Price vs 200-DMA %", trend_val, 30, s_trend),
        ("1Y Return %", ret1y, 25, s_ret1y),
        ("Dividend Yield %", div_y, 15, s_div),
    ])

    # ---------- AGGREGATE SCORE ----------
    w_norm_sum = sum(float(w.get(k, 0)) for k in ("growth", "profitability", "health", "valuation", "momentum"))
    if w_norm_sum <= 0:
        w_norm_sum = 100.0

    total = (
        growth_score * float(w.get("growth", 30))
        + prof_score * float(w.get("profitability", 25))
        + health_score * float(w.get("health", 20))
        + val_score * float(w.get("valuation", 15))
        + mom_score * float(w.get("momentum", 10))
    ) / w_norm_sum
    total = round(_clamp(total), 1)

    overall_cov = round(
        (growth_cov * 0.30 + prof_cov * 0.25 + health_cov * 0.20 + val_cov * 0.15 + mom_cov * 0.10) * 100.0, 1
    )

    # ---------- STRENGTHS, RED FLAGS & THESIS TAGS ----------
    strengths: list[str] = []
    red_flags: list[str] = []
    tags: list[str] = []

    if is_fin:
        tags.append("Financials / Bank")

    if pat_3y is not None and pat_3y >= 20 and rev_3y is not None and rev_3y >= 15:
        tags.append("High Compounder")
        strengths.append(f"Strong 3Y compounding: Revenue {rev_3y:.1f}% / Profit {pat_3y:.1f}% CAGR")
    elif pat_yoy is not None and pat_yoy >= 25 and rev_yoy is not None and rev_yoy >= 15:
        tags.append("Accelerating Growth")
        strengths.append(f"Strong recent growth: Revenue +{rev_yoy:.1f}% / Profit +{pat_yoy:.1f}% YoY")

    if roe is not None and roe >= 18:
        tags.append("High ROE")
        strengths.append(f"Superior Return on Equity ({roe:.1f}%)")
    if not is_fin and roce is not None and roce >= 20:
        tags.append("Capital Efficient")
        strengths.append(f"High ROCE ({roce:.1f}%) signals durable moat")

    if not is_fin and de is not None and de <= 0.15:
        tags.append("Debt-Free")
        strengths.append(f"Virtually debt-free balance sheet (D/E {de:.2f})")
    if not is_fin and cfo_pat is not None and cfo_pat >= 0.95:
        tags.append("Cash Machine")
        strengths.append(f"Strong cash conversion (CFO/PAT {cfo_pat:.2f}x)")

    if opm is not None and opm_3y is not None and (opm - opm_3y) >= 2.0 and not is_fin:
        tags.append("Margin Expander")
        strengths.append(f"Operating margin expanding ({opm_3y:.1f}% → {opm:.1f}%)")

    if derived_peg is not None and 0 < derived_peg <= 1.2 and growth_score >= 60:
        tags.append("GARP Pick")
        strengths.append(f"Attractive growth-adjusted valuation (PEG {derived_peg:.2f})")

    if prom is not None and prom >= 60 and (pledge is None or pledge == 0):
        tags.append("Promoter Backed")
        strengths.append(f"High unpledged promoter skin-in-the-game ({prom:.1f}%)")

    if pct_52h is not None and -28 <= pct_52h <= -10 and total >= 65:
        tags.append("Pullback Opportunity")
        strengths.append(f"Quality stock trading {abs(pct_52h):.1f}% below 52W high")

    if div_y is not None and div_y >= 2.5:
        tags.append("Dividend Payer")

    # Red flags
    if not is_fin and de is not None and de > 1.5:
        red_flags.append(f"High leverage: Debt/Equity at {de:.2f}")
    if not is_fin and ic is not None and ic < 2.5:
        red_flags.append(f"Weak interest coverage ({ic:.2f}x)")
    if not is_fin and cfo_pat is not None and cfo_pat < 0.6:
        red_flags.append(f"Weak cash conversion (CFO/PAT {cfo_pat:.2f}x) — check receivables/accounting")
    if rev_3y is not None and rev_3y < 2:
        red_flags.append(f"Sluggish/negative 3Y revenue CAGR ({rev_3y:.1f}%)")
    if pat_3y is not None and pat_3y < 0:
        red_flags.append(f"Contracting 3Y profit CAGR ({pat_3y:.1f}%)")
    if pe is not None and pe < 0:
        red_flags.append("Loss-making company (negative P/E)")
    elif pe is not None and pe > 80 and (derived_peg is None or derived_peg > 2.5) and not is_fin:
        red_flags.append(f"Stretched valuation (P/E {pe:.1f}, PEG {derived_peg or 'N/A'})")
    if pledge is not None and pledge > 10:
        red_flags.append(f"Elevated promoter pledge ({pledge:.1f}%)")
    if prom is not None and prom < 30:
        red_flags.append(f"Low promoter holding ({prom:.1f}%) — verify governance")
    if roe is not None and roe < 8:
        red_flags.append(f"Below-cost-of-capital ROE ({roe:.1f}%)")
    if overall_cov < 45:
        red_flags.append(f"Limited data coverage ({overall_cov:.0f}%) — upload Screener.in data to enrich")

    if not tags and total >= 72:
        tags.append("Quality Compounder")
    elif not tags and pat_yoy is not None and pat_yoy > 40 and (pat_3y is not None and pat_3y < 5):
        tags.append("Turnaround Watch")

    breakdown = {
        "growth": {"score": growth_score, "coverage": round(growth_cov * 100, 1), "metrics": growth_details},
        "profitability": {"score": prof_score, "coverage": round(prof_cov * 100, 1), "metrics": prof_details},
        "health": {"score": health_score, "coverage": round(health_cov * 100, 1), "metrics": health_details},
        "valuation": {"score": val_score, "coverage": round(val_cov * 100, 1), "metrics": val_details},
        "momentum": {"score": mom_score, "coverage": round(mom_cov * 100, 1), "metrics": mom_details},
    }

    return {
        "is_financial": 1 if is_fin else 0,
        "peg": derived_peg if stock.get("peg") is None else stock.get("peg"),
        "total_score": total,
        "grade": grade_from_score(total),
        "growth_score": growth_score,
        "profitability_score": prof_score,
        "health_score": health_score,
        "valuation_score": val_score,
        "momentum_score": mom_score,
        "data_coverage": overall_cov,
        "valuation_zone": _compute_valuation_zone(val_score, pe, derived_peg, is_fin),
        "thesis_tags_json": json.dumps(tags[:6]),
        "red_flags_json": json.dumps(red_flags[:6]),
        "strengths_json": json.dumps(strengths[:6]),
        "score_breakdown_json": json.dumps(breakdown),
    }
