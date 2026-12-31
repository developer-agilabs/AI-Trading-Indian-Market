from __future__ import annotations

import json
import threading
import time
from typing import Any

from app.brands import get_curated_brand_names_map
from app.db import get_search_rows
from app.universe import fetch_universe

_INDEX_TTL_SEC = 60.0
_UNIVERSE_TTL_SEC = 600.0
_QUERY_CACHE_MAX = 256

_lock = threading.Lock()
_db_entries: list[tuple[str, str, tuple[str, ...], str, str, tuple[str, ...], int, float, dict[str, Any]]] = []
_all_entries: list[tuple[str, str, tuple[str, ...], str, str, tuple[str, ...], int, float, dict[str, Any]]] = []
_universe_cache: dict[str, dict[str, str]] = {}
_index_built_at: float = 0.0
_universe_built_at: float = 0.0
_query_cache: dict[tuple[str, str, int], list[dict[str, Any]]] = {}


def invalidate_search_index() -> None:
    """Force index rebuild and clear cached query results on the next search call."""
    global _index_built_at
    with _lock:
        _index_built_at = 0.0
        _query_cache.clear()


def _make_entry(
    item: dict[str, Any], brand_names: list[str] | None = None
) -> tuple[str, str, tuple[str, ...], str, str, tuple[str, ...], int, float, dict[str, Any]]:
    sym_l = (item["symbol"] or "").lower()
    name_l = (item["name"] or "").lower()
    sec_l = (item["sector"] or "").lower()
    ind_l = (item["industry"] or "").lower()
    words = tuple(w for w in name_l.split() if w)
    brands = tuple(b for b in (brand_names or []) if b)
    db_boost = 0 if item["in_db"] else 1
    score_tie = -(float(item["total_score"]) if item.get("total_score") is not None else -1.0)
    return (sym_l, name_l, words, sec_l, ind_l, brands, db_boost, score_tie, item)


def _ensure_index_locked(now: float) -> None:
    global _db_entries, _all_entries, _universe_cache, _index_built_at, _universe_built_at

    # Refresh cached NSE universe list infrequently (10 min TTL)
    if not _universe_cache or (now - _universe_built_at) >= _UNIVERSE_TTL_SEC:
        univ: dict[str, dict[str, str]] = {}
        for univ_id in ("nifty500", "midcap150", "smallcap250"):
            try:
                for u in fetch_universe(univ_id):
                    sym = (u.get("symbol") or "").upper()
                    if sym and sym not in univ:
                        univ[sym] = {
                            "symbol": sym,
                            "name": u.get("name") or sym,
                            "sector": u.get("sector") or "",
                        }
            except Exception:
                pass
        _universe_cache = univ
        _universe_built_at = now

    if _index_built_at and (now - _index_built_at) < _INDEX_TTL_SEC:
        return

    curated_map = get_curated_brand_names_map()
    db_rows = get_search_rows()
    db_map: dict[str, dict[str, Any]] = {}
    db_entries = []
    for s in db_rows:
        sym = (s.get("symbol") or "").upper()
        if not sym:
            continue
        item = {
            "symbol": sym,
            "name": s.get("name") or sym,
            "sector": s.get("sector") or "",
            "industry": s.get("industry") or "",
            "cmp": s.get("cmp"),
            "total_score": s.get("total_score"),
            "grade": s.get("grade"),
            "in_db": True,
        }
        bnames = list(curated_map.get(sym, []))
        try:
            cp = json.loads(s.get("custom_products_json") or "[]")
            if isinstance(cp, list):
                for c in cp:
                    if isinstance(c, dict) and c.get("name"):
                        bnames.append(str(c["name"]))
        except Exception:
            pass
        db_map[sym] = item
        db_entries.append(_make_entry(item, bnames))

    all_entries = list(db_entries)
    seen_all = set(db_map.keys())
    for sym, u in _universe_cache.items():
        if sym in seen_all:
            continue
        seen_all.add(sym)
        all_entries.append(
            _make_entry(
                {
                    "symbol": sym,
                    "name": u["name"],
                    "sector": u["sector"],
                    "industry": "",
                    "cmp": None,
                    "total_score": None,
                    "grade": None,
                    "in_db": False,
                },
                curated_map.get(sym, []),
            )
        )
    # Also ensure every curated-brand NSE company (e.g. WESTLIFE) is searchable even outside Nifty 500
    for sym, bnames in curated_map.items():
        if sym in seen_all:
            continue
        seen_all.add(sym)
        all_entries.append(
            _make_entry(
                {
                    "symbol": sym,
                    "name": sym,
                    "sector": "",
                    "industry": "",
                    "cmp": None,
                    "total_score": None,
                    "grade": None,
                    "in_db": False,
                },
                bnames,
            )
        )

    _db_entries = db_entries
    _all_entries = all_entries
    _index_built_at = now
    _query_cache.clear()


def search_symbols(query: str, scope: str = "all", limit: int = 10) -> list[dict[str, Any]]:
    q = (query or "").strip().lower()
    if not q:
        return []
    sc = "db" if scope == "db" else "all"
    lim = max(1, min(30, int(limit)))

    now = time.monotonic()
    with _lock:
        _ensure_index_locked(now)
        ck = (sc, q, lim)
        cached = _query_cache.get(ck)
        if cached is not None:
            return cached
        entries = _db_entries if sc == "db" else _all_entries

        scored_hits: list[tuple[int, float, str, dict[str, Any]]] = []
        for sym_l, name_l, words, sec_l, ind_l, brands, db_boost, score_tie, item in entries:
            matched_brand = None
            if sym_l == q:
                rank = 0
            elif sym_l.startswith(q):
                rank = 1
            elif any(w.startswith(q) for w in words):
                rank = 2
            elif q in sym_l:
                rank = 3
            elif q in name_l:
                rank = 4
            elif q in sec_l or q in ind_l:
                rank = 5
            else:
                for b in brands:
                    if q in b.lower():
                        matched_brand = b
                        break
                if matched_brand is not None:
                    rank = 2  # surface iconic brand hits prominently!
                else:
                    continue
            out = {**item, "matched_brand": matched_brand} if matched_brand else item
            scored_hits.append((rank * 10 + db_boost, score_tie, item["symbol"], out))

        scored_hits.sort(key=lambda t: (t[0], t[1], t[2]))
        result = [t[3] for t in scored_hits[:lim]]

        if len(_query_cache) >= _QUERY_CACHE_MAX:
            _query_cache.clear()
        _query_cache[ck] = result
        return result
