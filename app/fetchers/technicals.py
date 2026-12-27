from __future__ import annotations

import logging
import math
import threading
import time
from datetime import datetime, timezone
from typing import Any

import numpy as np
import pandas as pd
import yfinance as yf

logger = logging.getLogger(__name__)

# In-memory cache: (symbol, timeframe) -> (epoch_ts, payload)
_cache_lock = threading.Lock()
_chart_cache: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}
_CACHE_TTL_SEC = 300.0  # 5 minutes


def clear_chart_cache(symbol: str | None = None) -> int:
    """Clear cached technical chart payloads (for one symbol or all). Returns entries removed."""
    with _cache_lock:
        if symbol is None:
            cnt = len(_chart_cache)
            _chart_cache.clear()
            return cnt
        sym = symbol.strip().upper().replace(".NS", "").replace(".BO", "")
        keys = [k for k in _chart_cache if k[0] == sym]
        for k in keys:
            _chart_cache.pop(k, None)
        return len(keys)

TIMEFRAME_CONFIG: dict[str, dict[str, str]] = {
    "daily": {"period": "6mo", "interval": "1d", "label": "Daily (6M)"},
    "1y": {"period": "1y", "interval": "1d", "label": "1Y Daily"},
    "monthly": {"period": "3y", "interval": "1mo", "label": "Monthly (3Y)"},
    "yearly": {"period": "max", "interval": "3mo", "label": "Yearly (All)"},
    "5y": {"period": "5y", "interval": "1wk", "label": "5Y Weekly"},
}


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


def _compute_rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = gain.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    rsi = 100.0 - (100.0 / (1.0 + rs))
    return rsi.fillna(50.0)


def _compute_macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9) -> tuple[pd.Series, pd.Series, pd.Series]:
    ema_fast = close.ewm(span=fast, adjust=False).mean()
    ema_slow = close.ewm(span=slow, adjust=False).mean()
    macd_line = ema_fast - ema_slow
    signal_line = macd_line.ewm(span=signal, adjust=False).mean()
    hist = macd_line - signal_line
    return macd_line, signal_line, hist


def _pct_return(close: pd.Series, bars_back: int) -> float | None:
    if len(close) <= bars_back:
        return None
    past = float(close.iloc[-(bars_back + 1)])
    curr = float(close.iloc[-1])
    if past <= 0 or math.isnan(past) or math.isnan(curr):
        return None
    return round(((curr - past) / past) * 100.0, 2)


def _trend_from_series(close: pd.Series, short_w: int, long_w: int) -> dict[str, Any]:
    if len(close) < 2:
        return {"bias": "Neutral", "pct_change": None, "detail": "Insufficient history"}
    curr = float(close.iloc[-1])
    prev = float(close.iloc[-2])
    pct_1 = round(((curr - prev) / prev) * 100.0, 2) if prev > 0 else None

    score = 0
    if len(close) >= short_w:
        s_ma = float(close.tail(short_w).mean())
        score += 1 if curr > s_ma else -1
    if len(close) >= long_w:
        l_ma = float(close.tail(long_w).mean())
        score += 1 if curr > l_ma else -1
        if len(close) >= short_w:
            s_ma = float(close.tail(short_w).mean())
            score += 1 if s_ma > l_ma else -1
    if pct_1 is not None:
        score += 1 if pct_1 > 0.3 else (-1 if pct_1 < -0.3 else 0)

    if score >= 2:
        bias = "Bullish"
    elif score <= -2:
        bias = "Bearish"
    else:
        bias = "Neutral"
    return {"bias": bias, "score": score, "pct_change": pct_1}


def _compute_signals(daily_df: pd.DataFrame, monthly_df: pd.DataFrame | None) -> dict[str, Any]:
    """Compute crisp multi-timeframe technical signals (Daily, Monthly, Yearly) + indicator readings."""
    if daily_df is None or daily_df.empty or len(daily_df) < 5:
        return {
            "overall_bias": "Neutral",
            "bullish_count": 0,
            "neutral_count": 0,
            "bearish_count": 0,
            "signals": [],
            "timeframes": {},
            "returns": {},
            "support_resistance": {},
        }

    close = daily_df["Close"].dropna()
    high = daily_df["High"].reindex(close.index).dropna()
    low = daily_df["Low"].reindex(close.index).dropna()
    vol = daily_df["Volume"].reindex(close.index).fillna(0)
    curr = float(close.iloc[-1])

    sma20 = close.rolling(20).mean()
    sma50 = close.rolling(50).mean()
    sma200 = close.rolling(200).mean()
    ema20 = close.ewm(span=20, adjust=False).mean()
    rsi_s = _compute_rsi(close, 14)
    macd_l, macd_sig, macd_h = _compute_macd(close)
    bb_mid = close.rolling(20).mean()
    bb_std = close.rolling(20).std()
    bb_up = bb_mid + 2.0 * bb_std
    bb_lo = bb_mid - 2.0 * bb_std

    signals: list[dict[str, Any]] = []

    def add_sig(name: str, value: str, state: str, note: str) -> None:
        signals.append({"indicator": name, "value": value, "signal": state, "note": note})

    # EMA 20 / SMA 20
    if len(close) >= 20:
        e20 = float(ema20.iloc[-1])
        diff_e = ((curr - e20) / e20) * 100.0
        st = "Bullish" if curr > e20 * 1.005 else ("Bearish" if curr < e20 * 0.995 else "Neutral")
        add_sig("EMA 20", f"₹{e20:,.1f} ({diff_e:+.1f}%)", st, "Short-term momentum")

    # SMA 50
    if len(close) >= 50:
        s50 = float(sma50.iloc[-1])
        diff_50 = ((curr - s50) / s50) * 100.0
        st = "Bullish" if curr > s50 * 1.01 else ("Bearish" if curr < s50 * 0.99 else "Neutral")
        add_sig("SMA 50", f"₹{s50:,.1f} ({diff_50:+.1f}%)", st, "Medium-term swing trend")

    # SMA 200
    if len(close) >= 200:
        s200 = float(sma200.iloc[-1])
        diff_200 = ((curr - s200) / s200) * 100.0
        st = "Bullish" if curr > s200 * 1.01 else ("Bearish" if curr < s200 * 0.99 else "Neutral")
        add_sig("SMA 200", f"₹{s200:,.1f} ({diff_200:+.1f}%)", st, "Long-term structural trend")

        # Golden / Death Cross
        if len(close) >= 205:
            s50_now, s200_now = float(sma50.iloc[-1]), float(sma200.iloc[-1])
            cross_st = "Bullish" if s50_now > s200_now else "Bearish"
            cross_lbl = "Golden Cross (50 > 200)" if s50_now > s200_now else "Death Cross (50 < 200)"
            add_sig("50 / 200 DMA Cross", cross_lbl, cross_st, "Major regime indicator")

    # RSI 14
    if len(close) >= 15:
        r_val = float(rsi_s.iloc[-1])
        if r_val >= 70:
            st, note = "Neutral", "Overbought zone (>70) — watch for pullback"
        elif r_val >= 55:
            st, note = "Bullish", "Healthy upward momentum"
        elif r_val <= 30:
            st, note = "Bullish", "Oversold (<30) — potential bounce zone"
        elif r_val <= 45:
            st, note = "Bearish", "Weak momentum (<45)"
        else:
            st, note = "Neutral", "Balanced range (45–55)"
        add_sig("RSI (14)", f"{r_val:.1f}", st, note)

    # MACD
    if len(close) >= 35:
        m_v, s_v, h_v = float(macd_l.iloc[-1]), float(macd_sig.iloc[-1]), float(macd_h.iloc[-1])
        h_prev = float(macd_h.iloc[-2])
        if m_v > s_v and h_v >= h_prev:
            st, note = "Bullish", "Above signal line & strengthening"
        elif m_v < s_v and h_v <= h_prev:
            st, note = "Bearish", "Below signal line & weakening"
        else:
            st, note = "Neutral", "Momentum flattening / near crossover"
        add_sig("MACD (12,26,9)", f"{m_v:+.2f} vs {s_v:+.2f}", st, note)

    # Bollinger Bands
    if len(close) >= 20 and not math.isnan(float(bb_up.iloc[-1])) and not math.isnan(float(bb_lo.iloc[-1])):
        up_v, lo_v = float(bb_up.iloc[-1]), float(bb_lo.iloc[-1])
        bw = ((up_v - lo_v) / float(bb_mid.iloc[-1])) * 100.0 if bb_mid.iloc[-1] > 0 else 0.0
        pos = ((curr - lo_v) / (up_v - lo_v)) * 100.0 if (up_v - lo_v) > 0 else 50.0
        if pos >= 85:
            st, note = "Neutral", f"Near upper band (BW {bw:.1f}%)"
        elif pos <= 15:
            st, note = "Neutral", f"Near lower band (BW {bw:.1f}%)"
        elif pos >= 55:
            st, note = "Bullish", f"Upper half of channel (BW {bw:.1f}%)"
        else:
            st, note = "Bearish", f"Lower half of channel (BW {bw:.1f}%)"
        add_sig("Bollinger (20,2)", f"{pos:.0f}% pos", st, note)

    # Volume vs 20D avg
    if len(vol) >= 21:
        v_now = float(vol.iloc[-1])
        v_avg = float(vol.iloc[-21:-1].mean())
        if v_avg > 0:
            v_ratio = v_now / v_avg
            day_up = curr >= float(close.iloc[-2])
            if v_ratio >= 1.5:
                st = "Bullish" if day_up else "Bearish"
                note = f"Heavy volume ({v_ratio:.1f}x 20D avg)"
            else:
                st, note = "Neutral", f"Normal volume ({v_ratio:.1f}x 20D avg)"
            add_sig("Volume Ratio", f"{v_ratio:.2f}x", st, note)

    bull = sum(1 for x in signals if x["signal"] == "Bullish")
    bear = sum(1 for x in signals if x["signal"] == "Bearish")
    neut = sum(1 for x in signals if x["signal"] == "Neutral")

    diff = bull - bear
    if diff >= 4:
        overall = "Strong Bullish"
    elif diff >= 2:
        overall = "Bullish"
    elif diff <= -4:
        overall = "Strong Bearish"
    elif diff <= -2:
        overall = "Bearish"
    else:
        overall = "Neutral"

    # Multi-timeframe trend matrix
    daily_trend = _trend_from_series(close, 20, 50)
    monthly_close = monthly_df["Close"].dropna() if (monthly_df is not None and not monthly_df.empty) else close.resample("ME").last().dropna()
    monthly_trend = _trend_from_series(monthly_close, 6, 12)
    yearly_close = monthly_close.resample("YE").last().dropna() if len(monthly_close) >= 24 else close.resample("YE").last().dropna()
    yearly_trend = _trend_from_series(yearly_close, 2, 4)

    # Support / Resistance (60D & 52W swing ranges)
    recent_low_60 = _clean_float(low.tail(60).min()) if len(low) >= 10 else None
    recent_high_60 = _clean_float(high.tail(60).max()) if len(high) >= 10 else None
    low_52w = _clean_float(low.tail(252).min()) if len(low) >= 20 else None
    high_52w = _clean_float(high.tail(252).max()) if len(high) >= 20 else None

    # Returns summary
    returns = {
        "1D": _pct_return(close, 1),
        "1W": _pct_return(close, 5),
        "1M": _pct_return(close, 21),
        "3M": _pct_return(close, 63),
        "6M": _pct_return(close, 126),
        "1Y": _pct_return(close, 250) if len(close) >= 251 else (_pct_return(monthly_close, 12) if len(monthly_close) > 12 else None),
        "3Y": _pct_return(monthly_close, 36) if len(monthly_close) > 36 else None,
        "5Y": _pct_return(monthly_close, 60) if len(monthly_close) > 60 else None,
    }

    return {
        "overall_bias": overall,
        "bullish_count": bull,
        "neutral_count": neut,
        "bearish_count": bear,
        "signals": signals,
        "timeframes": {
            "daily": daily_trend,
            "monthly": monthly_trend,
            "yearly": yearly_trend,
        },
        "returns": returns,
        "support_resistance": {
            "support_60d": recent_low_60,
            "resistance_60d": recent_high_60,
            "low_52w": low_52w,
            "high_52w": high_52w,
        },
    }


def fetch_stock_chart_and_technicals(symbol: str, timeframe: str = "daily", exchange: str = "NSE", force_refresh: bool = False) -> dict[str, Any]:
    """
    Fetch multi-timeframe OHLCV candles, indicator overlays (SMA20/50/200, EMA20, Bollinger, RSI, MACD),
    and Daily/Monthly/Yearly technical signals for an Indian stock.
    """
    clean_sym = symbol.strip().upper().replace(".NS", "").replace(".BO", "")
    tf_key = timeframe.lower().strip()
    if tf_key not in TIMEFRAME_CONFIG:
        tf_key = "daily"

    cache_key = (clean_sym, tf_key)
    now = time.time()
    if not force_refresh:
        with _cache_lock:
            hit = _chart_cache.get(cache_key)
            if hit and (now - hit[0]) < _CACHE_TTL_SEC:
                return hit[1]

    cfg = TIMEFRAME_CONFIG[tf_key]
    suffixes = [".NS", ".BO"] if exchange.upper() != "BSE" else [".BO", ".NS"]

    ticker_obj = None
    used_exch = "NSE"
    hist_df = None

    for suffix in suffixes:
        try:
            t = yf.Ticker(f"{clean_sym}{suffix}")
            # Fetch extra warm-up bars for daily 1d so SMA200/MACD are always populated
            fetch_period = "2y" if tf_key in ("daily", "1y") else cfg["period"]
            df = t.history(period=fetch_period, interval=cfg["interval"], auto_adjust=True)
            if df is not None and not df.empty and len(df) >= 2:
                ticker_obj = t
                used_exch = "NSE" if suffix == ".NS" else "BSE"
                hist_df = df
                break
        except Exception as exc:
            logger.debug("chart fetch failed for %s%s (%s): %s", clean_sym, suffix, tf_key, exc)

    if ticker_obj is None or hist_df is None or hist_df.empty:
        raise ValueError(f"Could not fetch chart data for '{clean_sym}'.")

    # Compute indicators on the full fetched dataframe BEFORE slicing display window
    close = hist_df["Close"]
    sma20 = close.rolling(20).mean()
    sma50 = close.rolling(50).mean()
    sma200 = close.rolling(200).mean()
    ema20 = close.ewm(span=20, adjust=False).mean()
    bb_mid = close.rolling(20).mean()
    bb_std = close.rolling(20).std()
    bb_up = bb_mid + 2.0 * bb_std
    bb_lo = bb_mid - 2.0 * bb_std
    rsi = _compute_rsi(close, 14)
    macd_l, macd_sig, macd_h = _compute_macd(close)

    # Slice display window so indicators start warm from bar 0
    if tf_key == "daily":
        start_idx = max(0, len(hist_df) - 130)  # ~6 months daily trading sessions
    elif tf_key == "1y":
        start_idx = max(0, len(hist_df) - 252)
    elif tf_key == "monthly":
        start_idx = max(0, len(hist_df) - 36)
    elif tf_key == "5y":
        start_idx = max(0, len(hist_df) - 260)
    else:
        start_idx = max(0, len(hist_df) - 100)

    candles: list[dict[str, Any]] = []
    date_fmt = "%Y-%m-%d" if cfg["interval"] in ("1d", "1wk") else "%Y-%m"
    for idx in range(start_idx, len(hist_df)):
        dt = hist_df.index[idx]
        c_val = _clean_float(hist_df["Close"].iloc[idx])
        if c_val is None:
            continue
        candles.append({
            "date": dt.strftime(date_fmt),
            "open": _clean_float(hist_df["Open"].iloc[idx]) or c_val,
            "high": _clean_float(hist_df["High"].iloc[idx]) or c_val,
            "low": _clean_float(hist_df["Low"].iloc[idx]) or c_val,
            "close": c_val,
            "volume": int(hist_df["Volume"].iloc[idx]) if not math.isnan(float(hist_df["Volume"].iloc[idx] or 0)) else 0,
            "sma20": _clean_float(sma20.iloc[idx]),
            "sma50": _clean_float(sma50.iloc[idx]),
            "sma200": _clean_float(sma200.iloc[idx]),
            "ema20": _clean_float(ema20.iloc[idx]),
            "bb_upper": _clean_float(bb_up.iloc[idx]),
            "bb_lower": _clean_float(bb_lo.iloc[idx]),
            "rsi": _clean_float(rsi.iloc[idx], 1),
            "macd": _clean_float(macd_l.iloc[idx], 2),
            "macd_signal": _clean_float(macd_sig.iloc[idx], 2),
            "macd_hist": _clean_float(macd_h.iloc[idx], 2),
        })

    # Always compute Daily / Monthly / Yearly technical summary from 2Y daily + 10Y monthly
    daily_for_sig = hist_df if cfg["interval"] == "1d" else None
    monthly_for_sig = hist_df if (cfg["interval"] == "1mo" and len(hist_df) >= 65) else None
    if daily_for_sig is None:
        try:
            daily_for_sig = ticker_obj.history(period="2y", interval="1d", auto_adjust=True)
        except Exception:
            daily_for_sig = None
    if monthly_for_sig is None:
        try:
            monthly_for_sig = ticker_obj.history(period="10y", interval="1mo", auto_adjust=True)
        except Exception:
            monthly_for_sig = None

    technicals = _compute_signals(daily_for_sig, monthly_for_sig)

    payload = {
        "symbol": clean_sym,
        "exchange": used_exch,
        "timeframe": tf_key,
        "timeframe_label": cfg["label"],
        "interval": cfg["interval"],
        "candle_count": len(candles),
        "candles": candles,
        "technicals": technicals,
        "analyzed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }

    with _cache_lock:
        _chart_cache[cache_key] = (now, payload)

    return payload
