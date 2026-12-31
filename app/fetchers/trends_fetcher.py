from __future__ import annotations

import logging
import math
import threading
import time
from datetime import datetime, timezone
from typing import Any

import pandas as pd
import yfinance as yf

from app.db import get_all_stocks, update_trend_snapshots
from app.search_index import invalidate_search_index

logger = logging.getLogger(__name__)

CRORE = 1e7


def _clean_float(val: Any, ndigits: int = 2) -> float | None:
    if val is None:
        return None
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return None
        return round(f, ndigits)
    except (TypeError, ValueError):
        return None


def _pct_ret(closes: pd.Series, bars_back: int) -> float | None:
    if len(closes) <= bars_back:
        return None
    prev = float(closes.iloc[-(bars_back + 1)])
    curr = float(closes.iloc[-1])
    if prev <= 0 or math.isnan(prev) or math.isnan(curr):
        return None
    return round(((curr - prev) / prev) * 100.0, 2)


def _extract_ticker_trend(sym: str, df: pd.DataFrame) -> dict[str, Any] | None:
    if df is None or df.empty or "Close" not in df.columns:
        return None
    closes = df["Close"].dropna()
    if len(closes) < 2:
        return None
    cmp_val = float(closes.iloc[-1])
    prev_close = float(closes.iloc[-2])
    if cmp_val <= 0 or math.isnan(cmp_val):
        return None

    chg_1d = _pct_ret(closes, 1)
    ret_1w = _pct_ret(closes, 5)
    ret_1m = _pct_ret(closes, 21)
    ret_3m = _pct_ret(closes, 63)

    day_vol = avg_vol_20 = vol_ratio = turnover_cr = None
    if "Volume" in df.columns:
        vols = df["Volume"].reindex(closes.index).fillna(0)
        # Use latest non-zero session volume if market just opened/closed with 0 placeholder
        if len(vols) >= 1:
            latest_v = float(vols.iloc[-1])
            if latest_v == 0 and len(vols) >= 2 and float(vols.iloc[-2]) > 0:
                # Keep latest non-zero volume for pre-market clarity
                latest_v = float(vols.iloc[-2])
                hist_vols = vols.iloc[:-2].tail(20)
            else:
                hist_vols = vols.iloc[:-1].tail(20)
            if latest_v > 0:
                day_vol = round(latest_v, 0)
                turnover_cr = round((cmp_val * latest_v) / CRORE, 2)
            if len(hist_vols) >= 5:
                avg_v = float(hist_vols[hist_vols > 0].mean()) if (hist_vols > 0).any() else 0.0
                if avg_v > 0:
                    avg_vol_20 = round(avg_v, 0)
                    if latest_v > 0:
                        vol_ratio = round(latest_v / avg_v, 2)

    return {
        "symbol": sym,
        "cmp": _clean_float(cmp_val, 2),
        "prev_close": _clean_float(prev_close, 2),
        "change_1d_pct": chg_1d,
        "return_1w": ret_1w,
        "return_1m": ret_1m,
        "return_3m": ret_3m,
        "day_volume": day_vol,
        "avg_volume_20d": avg_vol_20,
        "volume_ratio": vol_ratio,
        "turnover_cr": turnover_cr,
    }


def refresh_trends_bulk(symbols: list[str] | None = None, batch_size: int = 80, progress_cb=None) -> dict[str, Any]:
    """
    Fast batch refresh of 1D/1W/1M/3M price changes and daily/20D-avg volume metrics via yfinance.download().
    Processes ~500 NSE stocks in ~10-25 seconds.
    """
    stocks = get_all_stocks(include_history=False)
    if symbols:
        wanted = {s.strip().upper() for s in symbols if s.strip()}
        targets = [s for s in stocks if s["symbol"] in wanted]
    else:
        targets = stocks

    if not targets:
        return {"updated": 0, "total": 0}

    sym_to_ticker = {
        s["symbol"]: f"{s['symbol']}.{('BO' if (s.get('exchange') or 'NSE').upper() == 'BSE' else 'NS')}"
        for s in targets
    }
    sym_list = list(sym_to_ticker.keys())
    total = len(sym_list)
    updated_total = 0

    for start in range(0, total, batch_size):
        chunk_syms = sym_list[start:start + batch_size]
        chunk_tickers = [sym_to_ticker[s] for s in chunk_syms]
        try:
            raw = yf.download(
                tickers=chunk_tickers,
                period="4mo",
                interval="1d",
                group_by="ticker",
                auto_adjust=True,
                progress=False,
                threads=True,
            )
        except Exception as exc:
            logger.warning("Trend batch download failed (%d..%d): %s", start, start + len(chunk_syms), exc)
            continue

        rows_to_save: list[dict[str, Any]] = []
        if raw is not None and not raw.empty:
            single = len(chunk_tickers) == 1
            for sym in chunk_syms:
                tk = sym_to_ticker[sym]
                try:
                    sub = raw if single else raw[tk]
                    extracted = _extract_ticker_trend(sym, sub)
                    if extracted:
                        rows_to_save.append(extracted)
                except Exception:
                    continue

        if rows_to_save:
            updated_total += update_trend_snapshots(rows_to_save)
        if progress_cb:
            progress_cb(min(start + len(chunk_syms), total), total, updated_total)
        time.sleep(0.15)

    invalidate_search_index()
    return {
        "updated": updated_total,
        "total": total,
        "refreshed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


class TrendsRefreshManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.state: dict[str, Any] = {
            "running": False,
            "completed": 0,
            "total": 0,
            "updated": 0,
            "started_at": None,
            "finished_at": None,
            "error": None,
        }

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            s = dict(self.state)
            s["progress_pct"] = round((s["completed"] / s["total"]) * 100.0, 1) if s["total"] > 0 else 0.0
            return s

    def start(self) -> dict[str, Any]:
        with self._lock:
            if self.state["running"]:
                return {"started": False, "reason": "Trend refresh is already running."}
            self.state = {
                "running": True,
                "completed": 0,
                "total": 0,
                "updated": 0,
                "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "finished_at": None,
                "error": None,
            }

        def _worker() -> None:
            def _cb(done: int, tot: int, upd: int) -> None:
                with self._lock:
                    self.state["completed"] = done
                    self.state["total"] = tot
                    self.state["updated"] = upd

            try:
                res = refresh_trends_bulk(progress_cb=_cb)
                with self._lock:
                    self.state["completed"] = res["total"]
                    self.state["total"] = res["total"]
                    self.state["updated"] = res["updated"]
            except Exception as exc:
                logger.exception("Trends refresh failed: %s", exc)
                with self._lock:
                    self.state["error"] = str(exc)[:200]
            finally:
                with self._lock:
                    self.state["running"] = False
                    self.state["finished_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")

        threading.Thread(target=_worker, name="TrendsRefresh", daemon=True).start()
        return {"started": True}


trends_refresh_manager = TrendsRefreshManager()
