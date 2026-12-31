from __future__ import annotations

import math
from typing import Any

from app.db import get_all_stocks


def get_stock_peers(target: dict[str, Any], limit: int = 5) -> list[dict[str, Any]]:
    """
    Find the closest 5 listed peers for a stock from the local SQLite database.
    Priority: exact same industry -> same sector -> closest market-cap proximity (log ratio).
    """
    target_sym = (target.get("symbol") or "").strip().upper()
    target_ind = (target.get("industry") or "").strip().lower()
    target_sec = (target.get("sector") or "").strip().lower()
    target_mcap = float(target["market_cap_cr"]) if target.get("market_cap_cr") else None

    all_stocks = get_all_stocks(include_history=False)
    candidates: list[tuple[int, float, float, dict[str, Any]]] = []

    for s in all_stocks:
        sym = (s.get("symbol") or "").strip().upper()
        if not sym or sym == target_sym:
            continue
        ind = (s.get("industry") or "").strip().lower()
        sec = (s.get("sector") or "").strip().lower()

        if target_ind and ind == target_ind:
            tier = 0
        elif target_sec and sec == target_sec:
            tier = 1
        else:
            continue

        # Closest market-cap proximity (log scale handles ₹5k vs ₹50k vs ₹5L nicely)
        mcap = float(s["market_cap_cr"]) if s.get("market_cap_cr") else None
        if target_mcap and mcap and target_mcap > 0 and mcap > 0:
            dist = abs(math.log10(mcap / target_mcap))
        else:
            dist = 9.0

        score_tie = -(float(s["total_score"]) if s.get("total_score") is not None else -1.0)
        candidates.append((tier, dist, score_tie, s))

    candidates.sort(key=lambda t: (t[0], t[1], t[2]))

    def pack(row: dict[str, Any], is_current: bool = False) -> dict[str, Any]:
        return {
            "symbol": row.get("symbol"),
            "name": row.get("name"),
            "sector": row.get("sector"),
            "industry": row.get("industry"),
            "is_financial": bool(row.get("is_financial")),
            "is_current": is_current,
            "cmp": row.get("cmp"),
            "market_cap_cr": row.get("market_cap_cr"),
            "pe": row.get("pe"),
            "peg": row.get("peg"),
            "pb": row.get("pb"),
            "roe": row.get("roe"),
            "roce": row.get("roce"),
            "roa": row.get("roa"),
            "opm": row.get("opm"),
            "revenue_cagr_3y": row.get("revenue_cagr_3y"),
            "profit_cagr_3y": row.get("profit_cagr_3y"),
            "debt_to_equity": row.get("debt_to_equity"),
            "dividend_yield": row.get("dividend_yield"),
            "total_score": row.get("total_score"),
            "grade": row.get("grade"),
        }

    peers = [pack(t[3], is_current=False) for t in candidates[:limit]]
    return peers
