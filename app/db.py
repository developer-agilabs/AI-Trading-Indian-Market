from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any

from app.config import DB_PATH, DEFAULT_AI_SETTINGS, DEFAULT_SCHEDULER_SETTINGS, DEFAULT_WEIGHTS, UPLOAD_DIR, normalize_sector
from app.security import decrypt_secret, encrypt_secret

_local = threading.local()
_write_lock = threading.Lock()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_conn() -> sqlite3.Connection:
    conn = getattr(_local, "conn", None)
    if conn is None:
        conn = sqlite3.connect(str(DB_PATH), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        _local.conn = conn
    return conn


def init_db() -> None:
    with _write_lock:
        conn = get_conn()
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS stocks (
                symbol TEXT PRIMARY KEY,
                exchange TEXT DEFAULT 'NSE',
                bse_code TEXT,
                name TEXT,
                sector TEXT,
                industry TEXT,
                source TEXT DEFAULT 'yfinance',
                is_financial INTEGER DEFAULT 0,
                universe_tags_json TEXT DEFAULT '[]',

                -- Price & Market Cap
                cmp REAL,
                market_cap_cr REAL,
                week_52_high REAL,
                week_52_low REAL,
                dma_50 REAL,
                dma_200 REAL,
                pct_from_52w_high REAL,
                return_1y REAL,
                return_3y_cagr REAL,
                volume REAL,
                beta REAL,

                -- Valuation
                pe REAL,
                forward_pe REAL,
                pb REAL,
                ps REAL,
                ev_ebitda REAL,
                peg REAL,
                dividend_yield REAL,
                fcf_yield REAL,

                -- Growth
                revenue_cagr_3y REAL,
                revenue_cagr_5y REAL,
                profit_cagr_3y REAL,
                profit_cagr_5y REAL,
                revenue_growth_yoy REAL,
                profit_growth_yoy REAL,
                qtr_sales_var REAL,
                qtr_profit_var REAL,
                fcf_growth_yoy REAL,

                -- Profitability
                roe REAL,
                roce REAL,
                roa REAL,
                opm REAL,
                opm_3y_avg REAL,
                npm REAL,
                gross_margin REAL,

                -- Health & Quality
                debt_to_equity REAL,
                interest_coverage REAL,
                current_ratio REAL,
                cfo_to_pat REAL,
                cfo_to_pat_3y REAL,
                free_cash_flow_cr REAL,
                total_debt_cr REAL,
                total_cash_cr REAL,
                promoter_holding REAL,
                promoter_pledge REAL,
                fii_holding REAL,
                dii_holding REAL,

                -- Latest Absolute Financials (INR Cr)
                revenue_ttm_cr REAL,
                net_profit_ttm_cr REAL,
                ebitda_ttm_cr REAL,
                eps_ttm REAL,
                book_value REAL,
                face_value REAL,

                -- Dividends & Corporate Actions
                dividend_rate REAL,
                dividend_yield_5y_avg REAL,
                payout_ratio REAL,
                ex_dividend_date TEXT,
                last_dividend_value REAL,
                dividend_growth_5y REAL,
                dividend_streak_years INTEGER,
                last_split_factor TEXT,
                last_split_date TEXT,
                bonus_count INTEGER DEFAULT 0,
                split_count INTEGER DEFAULT 0,
                corporate_actions_json TEXT DEFAULT '[]',
                dividend_history_json TEXT DEFAULT '{}',
                custom_products_json TEXT DEFAULT '[]',
                shareholding_json TEXT DEFAULT '{}',
                shareholding_updated_at TEXT,

                -- Market Trends & Volume Analytics
                prev_close REAL,
                change_1d_pct REAL,
                return_1w REAL,
                return_1m REAL,
                return_3m REAL,
                day_volume REAL,
                avg_volume_20d REAL,
                volume_ratio REAL,
                turnover_cr REAL,
                trends_updated_at TEXT,

                -- Scoring output
                total_score REAL,
                grade TEXT,
                growth_score REAL,
                profitability_score REAL,
                health_score REAL,
                valuation_score REAL,
                momentum_score REAL,
                data_coverage REAL,
                valuation_zone TEXT,
                thesis_tags_json TEXT DEFAULT '[]',
                red_flags_json TEXT DEFAULT '[]',
                strengths_json TEXT DEFAULT '[]',
                score_breakdown_json TEXT DEFAULT '{}',

                -- Extra blobs
                annual_financials_json TEXT DEFAULT '[]',
                price_history_json TEXT DEFAULT '[]',
                raw_metrics_json TEXT DEFAULT '{}',
                summary TEXT,

                last_fetched_at TEXT,
                screener_updated_at TEXT,
                updated_at TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_stocks_total_score ON stocks(total_score DESC);
            CREATE INDEX IF NOT EXISTS idx_stocks_sector ON stocks(sector);
            CREATE INDEX IF NOT EXISTS idx_stocks_mcap ON stocks(market_cap_cr DESC);

            CREATE TABLE IF NOT EXISTS watchlists (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                description TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS watchlist_items (
                watchlist_id INTEGER NOT NULL,
                symbol TEXT NOT NULL,
                notes TEXT DEFAULT '',
                target_price REAL,
                added_at TEXT NOT NULL,
                PRIMARY KEY (watchlist_id, symbol),
                FOREIGN KEY (watchlist_id) REFERENCES watchlists(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS ai_research (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                verdict TEXT,
                conviction TEXT,
                moat_rating INTEGER,
                management_rating INTEGER,
                growth_runway_rating INTEGER,
                risk_rating INTEGER,
                content_markdown TEXT NOT NULL,
                prompt_used TEXT,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_ai_research_symbol ON ai_research(symbol, created_at DESC);

            CREATE TABLE IF NOT EXISTS user_notes (
                symbol TEXT PRIMARY KEY,
                thesis TEXT DEFAULT '',
                risks TEXT DEFAULT '',
                checklist_json TEXT DEFAULT '{}',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS import_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                filename TEXT NOT NULL,
                format_detected TEXT,
                rows_processed INTEGER DEFAULT 0,
                rows_matched INTEGER DEFAULT 0,
                summary_json TEXT DEFAULT '{}',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS scan_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                universe TEXT,
                total_symbols INTEGER,
                succeeded INTEGER,
                failed INTEGER,
                started_at TEXT,
                finished_at TEXT,
                status TEXT
            );

            CREATE TABLE IF NOT EXISTS scheduler_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trigger_type TEXT NOT NULL,
                slot_label TEXT,
                target TEXT,
                total_symbols INTEGER DEFAULT 0,
                succeeded INTEGER DEFAULT 0,
                failed INTEGER DEFAULT 0,
                status TEXT NOT NULL,
                message TEXT DEFAULT '',
                started_at TEXT,
                finished_at TEXT
            );
            """
        )

        # Safe migrations for existing databases
        existing_cols = {r["name"] for r in conn.execute("PRAGMA table_info(stocks)").fetchall()}
        migrations = {
            "dividend_rate": "REAL",
            "dividend_yield_5y_avg": "REAL",
            "payout_ratio": "REAL",
            "ex_dividend_date": "TEXT",
            "last_dividend_value": "REAL",
            "dividend_growth_5y": "REAL",
            "dividend_streak_years": "INTEGER",
            "last_split_factor": "TEXT",
            "last_split_date": "TEXT",
            "bonus_count": "INTEGER DEFAULT 0",
            "split_count": "INTEGER DEFAULT 0",
            "corporate_actions_json": "TEXT DEFAULT '[]'",
            "dividend_history_json": "TEXT DEFAULT '{}'",
            "custom_products_json": "TEXT DEFAULT '[]'",
            "shareholding_json": "TEXT DEFAULT '{}'",
            "shareholding_updated_at": "TEXT",
            "prev_close": "REAL",
            "change_1d_pct": "REAL",
            "return_1w": "REAL",
            "return_1m": "REAL",
            "return_3m": "REAL",
            "day_volume": "REAL",
            "avg_volume_20d": "REAL",
            "volume_ratio": "REAL",
            "turnover_cr": "REAL",
            "trends_updated_at": "TEXT",
        }
        for col, col_type in migrations.items():
            if col not in existing_cols:
                conn.execute(f"ALTER TABLE stocks ADD COLUMN {col} {col_type}")

        # Normalize duplicate NSE/yfinance sector labels
        conn.execute("UPDATE stocks SET sector = 'Real Estate' WHERE LOWER(TRIM(sector)) = 'realty'")

        # Ensure default watchlist exists
        conn.execute(
            "INSERT OR IGNORE INTO watchlists (name, description, created_at) VALUES (?, ?, ?)",
            ("High Conviction", "Core long-term compounders to track closely", utc_now_iso()),
        )
        conn.execute(
            "INSERT OR IGNORE INTO watchlists (name, description, created_at) VALUES (?, ?, ?)",
            ("Buy on Dip", "Quality businesses waiting for attractive valuation", utc_now_iso()),
        )
        conn.execute(
            "INSERT OR IGNORE INTO settings (key, value_json, updated_at) VALUES (?, ?, ?)",
            ("weights", json.dumps(DEFAULT_WEIGHTS), utc_now_iso()),
        )
        conn.execute(
            "INSERT OR IGNORE INTO settings (key, value_json, updated_at) VALUES (?, ?, ?)",
            ("ai", json.dumps(DEFAULT_AI_SETTINGS), utc_now_iso()),
        )
        conn.execute(
            "INSERT OR IGNORE INTO settings (key, value_json, updated_at) VALUES (?, ?, ?)",
            ("scheduler", json.dumps(DEFAULT_SCHEDULER_SETTINGS), utc_now_iso()),
        )
        conn.commit()


def get_setting(key: str, default: Any = None) -> Any:
    row = get_conn().execute("SELECT value_json FROM settings WHERE key = ?", (key,)).fetchone()
    if not row:
        return default
    try:
        return json.loads(row["value_json"])
    except Exception:
        return default


def set_setting(key: str, value: Any) -> None:
    with _write_lock:
        conn = get_conn()
        conn.execute(
            """
            INSERT INTO settings (key, value_json, updated_at) VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at
            """,
            (key, json.dumps(value), utc_now_iso()),
        )
        conn.commit()


def get_weights() -> dict[str, float]:
    w = get_setting("weights", DEFAULT_WEIGHTS)
    merged = dict(DEFAULT_WEIGHTS)
    if isinstance(w, dict):
        for k in merged:
            try:
                val = float(w.get(k, merged[k]))
                if val >= 0:
                    merged[k] = val
            except Exception:
                pass
    total = sum(merged.values())
    if total <= 0:
        return dict(DEFAULT_WEIGHTS)
    return {k: round(v / total * 100.0, 2) for k, v in merged.items()}


def get_ai_settings() -> dict[str, Any]:
    s = get_setting("ai", DEFAULT_AI_SETTINGS)
    merged = dict(DEFAULT_AI_SETTINGS)
    if isinstance(s, dict):
        merged.update({k: v for k, v in s.items() if k in merged})
    for k in ("gemini_api_key", "openai_api_key", "anthropic_api_key"):
        merged[k] = decrypt_secret(merged.get(k))
    return merged


def save_ai_settings(settings_dict: dict[str, Any]) -> None:
    to_save = dict(settings_dict)
    for k in ("gemini_api_key", "openai_api_key", "anthropic_api_key"):
        to_save[k] = encrypt_secret(to_save.get(k))
    set_setting("ai", to_save)


def get_scheduler_settings() -> dict[str, Any]:
    s = get_setting("scheduler", DEFAULT_SCHEDULER_SETTINGS)
    merged = dict(DEFAULT_SCHEDULER_SETTINGS)
    if isinstance(s, dict):
        merged.update({k: v for k, v in s.items() if k in merged})
    merged["hook_token"] = decrypt_secret(merged.get("hook_token"))
    return merged


def save_scheduler_settings(settings_dict: dict[str, Any]) -> None:
    to_save = dict(settings_dict)
    to_save["hook_token"] = encrypt_secret(to_save.get("hook_token"))
    set_setting("scheduler", to_save)


def delete_all_user_data() -> dict[str, Any]:
    """Delete user-created personal data (watchlists, notes, AI memos, uploaded files, stored API keys)."""
    with _write_lock:
        conn = get_conn()
        counts = {
            "watchlist_items": conn.execute("SELECT COUNT(*) FROM watchlist_items").fetchone()[0],
            "watchlists": conn.execute("SELECT COUNT(*) FROM watchlists").fetchone()[0],
            "user_notes": conn.execute("SELECT COUNT(*) FROM user_notes").fetchone()[0],
            "ai_research": conn.execute("SELECT COUNT(*) FROM ai_research").fetchone()[0],
            "import_logs": conn.execute("SELECT COUNT(*) FROM import_logs").fetchone()[0],
        }
        conn.executescript(
            """
            DELETE FROM watchlist_items;
            DELETE FROM watchlists;
            DELETE FROM user_notes;
            DELETE FROM ai_research;
            DELETE FROM import_logs;
            """
        )
        conn.commit()

    # Clear stored API keys & hook token
    clean_ai = dict(DEFAULT_AI_SETTINGS)
    for k in ("gemini_api_key", "openai_api_key", "anthropic_api_key"):
        clean_ai[k] = ""
    set_setting("ai", clean_ai)

    clean_sched = get_scheduler_settings()
    clean_sched["hook_token"] = ""
    save_scheduler_settings(clean_sched)

    # Remove uploaded Screener files
    files_removed = 0
    if UPLOAD_DIR.exists():
        for p in UPLOAD_DIR.iterdir():
            if p.is_file():
                try:
                    p.unlink()
                    files_removed += 1
                except Exception:
                    pass
    counts["uploaded_files"] = files_removed
    return counts


def create_scheduler_log(trigger_type: str, slot_label: str, target: str, total_symbols: int = 0, status: str = "running", message: str = "") -> int:
    with _write_lock:
        conn = get_conn()
        cur = conn.execute(
            """
            INSERT INTO scheduler_logs (trigger_type, slot_label, target, total_symbols, status, message, started_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (trigger_type, slot_label, target, total_symbols, status, message, utc_now_iso()),
        )
        conn.commit()
        return int(cur.lastrowid)


def finish_scheduler_log(log_id: int, succeeded: int, failed: int, status: str, message: str = "", total_symbols: int | None = None) -> None:
    with _write_lock:
        conn = get_conn()
        if total_symbols is not None:
            conn.execute(
                """
                UPDATE scheduler_logs
                SET total_symbols = ?, succeeded = ?, failed = ?, status = ?, message = ?, finished_at = ?
                WHERE id = ?
                """,
                (total_symbols, succeeded, failed, status, message, utc_now_iso(), log_id),
            )
        else:
            conn.execute(
                """
                UPDATE scheduler_logs
                SET succeeded = ?, failed = ?, status = ?, message = ?, finished_at = ?
                WHERE id = ?
                """,
                (succeeded, failed, status, message, utc_now_iso(), log_id),
            )
        conn.commit()


def get_scheduler_logs(limit: int = 25) -> list[dict[str, Any]]:
    rows = get_conn().execute("SELECT * FROM scheduler_logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def _safe_json_loads(val: Any, fallback: Any) -> Any:
    if val is None:
        return fallback
    if not isinstance(val, str):
        return val
    try:
        return json.loads(val)
    except Exception:
        return fallback


def deserialize_stock(row: sqlite3.Row | dict[str, Any], include_history: bool = False) -> dict[str, Any]:
    d = dict(row)
    d["is_financial"] = bool(d.get("is_financial"))
    d["universe_tags"] = _safe_json_loads(d.pop("universe_tags_json", "[]"), [])
    d["thesis_tags"] = _safe_json_loads(d.pop("thesis_tags_json", "[]"), [])
    d["red_flags"] = _safe_json_loads(d.pop("red_flags_json", "[]"), [])
    d["strengths"] = _safe_json_loads(d.pop("strengths_json", "[]"), [])
    d["score_breakdown"] = _safe_json_loads(d.pop("score_breakdown_json", "{}"), {})
    if include_history:
        d["annual_financials"] = _safe_json_loads(d.pop("annual_financials_json", "[]"), [])
        d["price_history"] = _safe_json_loads(d.pop("price_history_json", "[]"), [])
        d["corporate_actions"] = _safe_json_loads(d.pop("corporate_actions_json", "[]"), [])
        d["dividend_history"] = _safe_json_loads(d.pop("dividend_history_json", "{}"), {})
        d["custom_products"] = _safe_json_loads(d.pop("custom_products_json", "[]"), [])
        d["shareholding"] = _safe_json_loads(d.pop("shareholding_json", "{}"), {})
        d["raw_metrics"] = _safe_json_loads(d.pop("raw_metrics_json", "{}"), {})
    else:
        d["corporate_actions_count"] = len(_safe_json_loads(d.pop("corporate_actions_json", "[]"), []))
        d.pop("annual_financials_json", None)
        d.pop("price_history_json", None)
        d.pop("dividend_history_json", None)
        d.pop("custom_products_json", None)
        d.pop("shareholding_json", None)
        d.pop("raw_metrics_json", None)
    return d


STOCK_COLUMNS = {
    "symbol", "exchange", "bse_code", "name", "sector", "industry", "source",
    "is_financial", "universe_tags_json",
    "cmp", "market_cap_cr", "week_52_high", "week_52_low", "dma_50", "dma_200",
    "pct_from_52w_high", "return_1y", "return_3y_cagr", "volume", "beta",
    "pe", "forward_pe", "pb", "ps", "ev_ebitda", "peg", "dividend_yield", "fcf_yield",
    "revenue_cagr_3y", "revenue_cagr_5y", "profit_cagr_3y", "profit_cagr_5y",
    "revenue_growth_yoy", "profit_growth_yoy", "qtr_sales_var", "qtr_profit_var", "fcf_growth_yoy",
    "roe", "roce", "roa", "opm", "opm_3y_avg", "npm", "gross_margin",
    "debt_to_equity", "interest_coverage", "current_ratio", "cfo_to_pat", "cfo_to_pat_3y",
    "free_cash_flow_cr", "total_debt_cr", "total_cash_cr",
    "promoter_holding", "promoter_pledge", "fii_holding", "dii_holding",
    "revenue_ttm_cr", "net_profit_ttm_cr", "ebitda_ttm_cr", "eps_ttm", "book_value", "face_value",
    "dividend_rate", "dividend_yield_5y_avg", "payout_ratio", "ex_dividend_date",
    "last_dividend_value", "dividend_growth_5y", "dividend_streak_years",
    "last_split_factor", "last_split_date", "bonus_count", "split_count",
    "corporate_actions_json", "dividend_history_json", "custom_products_json",
    "shareholding_json", "shareholding_updated_at",
    "prev_close", "change_1d_pct", "return_1w", "return_1m", "return_3m",
    "day_volume", "avg_volume_20d", "volume_ratio", "turnover_cr", "trends_updated_at",
    "total_score", "grade", "growth_score", "profitability_score", "health_score",
    "valuation_score", "momentum_score", "data_coverage", "valuation_zone",
    "thesis_tags_json", "red_flags_json", "strengths_json", "score_breakdown_json",
    "annual_financials_json", "price_history_json", "raw_metrics_json", "summary",
    "last_fetched_at", "screener_updated_at", "updated_at",
}


def upsert_stock(data: dict[str, Any], preserve_existing_non_null: bool = True) -> None:
    symbol = (data.get("symbol") or "").strip().upper()
    if not symbol:
        return

    payload: dict[str, Any] = {}
    for k, v in data.items():
        if k in STOCK_COLUMNS:
            payload[k] = v
    payload["symbol"] = symbol
    if "sector" in payload and payload["sector"] is not None:
        payload["sector"] = normalize_sector(payload["sector"])
    payload["updated_at"] = utc_now_iso()

    if "is_financial" in payload:
        payload["is_financial"] = 1 if payload["is_financial"] else 0

    with _write_lock:
        conn = get_conn()
        existing = conn.execute("SELECT * FROM stocks WHERE symbol = ?", (symbol,)).fetchone()
        if existing and preserve_existing_non_null:
            merged = dict(existing)
            for k, v in payload.items():
                if v is not None:
                    merged[k] = v
            payload = merged

        cols = [k for k in payload.keys() if k in STOCK_COLUMNS]
        placeholders = ", ".join("?" for _ in cols)
        col_list = ", ".join(cols)
        updates = ", ".join(f"{c} = excluded.{c}" for c in cols if c != "symbol")
        sql = f"""
            INSERT INTO stocks ({col_list}) VALUES ({placeholders})
            ON CONFLICT(symbol) DO UPDATE SET {updates}
        """
        conn.execute(sql, [payload[c] for c in cols])
        conn.commit()


def get_stock(symbol: str, include_history: bool = True) -> dict[str, Any] | None:
    row = get_conn().execute("SELECT * FROM stocks WHERE symbol = ?", (symbol.strip().upper(),)).fetchone()
    if not row:
        return None
    return deserialize_stock(row, include_history=include_history)


def get_all_stocks(include_history: bool = False) -> list[dict[str, Any]]:
    rows = get_conn().execute("SELECT * FROM stocks ORDER BY COALESCE(total_score, -1) DESC, COALESCE(market_cap_cr, 0) DESC").fetchall()
    return [deserialize_stock(r, include_history=include_history) for r in rows]


def update_trend_snapshots(rows: list[dict[str, Any]]) -> int:
    """Fast batch update of 1D/1W/1M/3M price trends and volume/turnover metrics."""
    if not rows:
        return 0
    now = utc_now_iso()
    with _write_lock:
        conn = get_conn()
        cur = conn.executemany(
            """
            UPDATE stocks SET
                cmp = COALESCE(?, cmp),
                prev_close = COALESCE(?, prev_close),
                change_1d_pct = COALESCE(?, change_1d_pct),
                return_1w = COALESCE(?, return_1w),
                return_1m = COALESCE(?, return_1m),
                return_3m = COALESCE(?, return_3m),
                day_volume = COALESCE(?, day_volume),
                avg_volume_20d = COALESCE(?, avg_volume_20d),
                volume_ratio = COALESCE(?, volume_ratio),
                turnover_cr = COALESCE(?, turnover_cr),
                trends_updated_at = ?
            WHERE symbol = ?
            """,
            [
                (
                    r.get("cmp"),
                    r.get("prev_close"),
                    r.get("change_1d_pct"),
                    r.get("return_1w"),
                    r.get("return_1m"),
                    r.get("return_3m"),
                    r.get("day_volume"),
                    r.get("avg_volume_20d"),
                    r.get("volume_ratio"),
                    r.get("turnover_cr"),
                    now,
                    r["symbol"],
                )
                for r in rows
            ],
        )
        conn.commit()
        return cur.rowcount


def get_search_rows() -> list[dict[str, Any]]:
    """Lightweight projection for autocomplete search — skips heavy JSON blobs."""
    rows = get_conn().execute(
        """
        SELECT symbol, name, sector, industry, cmp, total_score, grade, custom_products_json
        FROM stocks
        ORDER BY COALESCE(total_score, -1) DESC
        """
    ).fetchall()
    return [dict(r) for r in rows]


def get_sectors() -> list[str]:
    rows = get_conn().execute(
        "SELECT DISTINCT sector FROM stocks WHERE sector IS NOT NULL AND TRIM(sector) != '' ORDER BY sector"
    ).fetchall()
    return [r["sector"] for r in rows]


def log_import(filename: str, format_detected: str, rows_processed: int, rows_matched: int, summary: dict[str, Any]) -> int:
    with _write_lock:
        conn = get_conn()
        cur = conn.execute(
            """
            INSERT INTO import_logs (filename, format_detected, rows_processed, rows_matched, summary_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (filename, format_detected, rows_processed, rows_matched, json.dumps(summary), utc_now_iso()),
        )
        conn.commit()
        return int(cur.lastrowid)


def get_import_logs(limit: int = 20) -> list[dict[str, Any]]:
    rows = get_conn().execute("SELECT * FROM import_logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    result = []
    for r in rows:
        d = dict(r)
        d["summary"] = _safe_json_loads(d.pop("summary_json", "{}"), {})
        result.append(d)
    return result


def get_watchlists() -> list[dict[str, Any]]:
    conn = get_conn()
    wls = [dict(r) for r in conn.execute("SELECT * FROM watchlists ORDER BY id ASC").fetchall()]
    for wl in wls:
        items = conn.execute(
            """
            SELECT wi.symbol, wi.notes, wi.target_price, wi.added_at,
                   s.name, s.sector, s.cmp, s.total_score, s.grade, s.pe, s.roe, s.roce, s.market_cap_cr, s.valuation_zone
            FROM watchlist_items wi
            LEFT JOIN stocks s ON s.symbol = wi.symbol
            WHERE wi.watchlist_id = ?
            ORDER BY COALESCE(s.total_score, -1) DESC, wi.added_at DESC
            """,
            (wl["id"],),
        ).fetchall()
        wl["items"] = [dict(i) for i in items]
        wl["count"] = len(items)
    return wls


def create_watchlist(name: str, description: str = "") -> dict[str, Any]:
    with _write_lock:
        conn = get_conn()
        cur = conn.execute(
            "INSERT INTO watchlists (name, description, created_at) VALUES (?, ?, ?)",
            (name.strip(), description.strip(), utc_now_iso()),
        )
        conn.commit()
        return {"id": int(cur.lastrowid), "name": name.strip(), "description": description.strip(), "items": [], "count": 0}


def delete_watchlist(watchlist_id: int) -> bool:
    with _write_lock:
        conn = get_conn()
        cur = conn.execute("DELETE FROM watchlists WHERE id = ?", (watchlist_id,))
        conn.commit()
        return cur.rowcount > 0


def add_to_watchlist(watchlist_id: int, symbol: str, notes: str = "", target_price: float | None = None) -> None:
    with _write_lock:
        conn = get_conn()
        conn.execute(
            """
            INSERT INTO watchlist_items (watchlist_id, symbol, notes, target_price, added_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(watchlist_id, symbol) DO UPDATE SET
                notes = excluded.notes,
                target_price = excluded.target_price
            """,
            (watchlist_id, symbol.strip().upper(), notes, target_price, utc_now_iso()),
        )
        conn.commit()


def remove_from_watchlist(watchlist_id: int, symbol: str) -> None:
    with _write_lock:
        conn = get_conn()
        conn.execute(
            "DELETE FROM watchlist_items WHERE watchlist_id = ? AND symbol = ?",
            (watchlist_id, symbol.strip().upper()),
        )
        conn.commit()


def get_symbol_watchlist_ids(symbol: str) -> list[int]:
    rows = get_conn().execute(
        "SELECT watchlist_id FROM watchlist_items WHERE symbol = ?", (symbol.strip().upper(),)
    ).fetchall()
    return [int(r["watchlist_id"]) for r in rows]


def save_ai_research(record: dict[str, Any]) -> int:
    with _write_lock:
        conn = get_conn()
        cur = conn.execute(
            """
            INSERT INTO ai_research (
                symbol, provider, model, verdict, conviction,
                moat_rating, management_rating, growth_runway_rating, risk_rating,
                content_markdown, prompt_used, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record["symbol"].strip().upper(),
                record["provider"],
                record["model"],
                record.get("verdict"),
                record.get("conviction"),
                record.get("moat_rating"),
                record.get("management_rating"),
                record.get("growth_runway_rating"),
                record.get("risk_rating"),
                record["content_markdown"],
                record.get("prompt_used"),
                utc_now_iso(),
            ),
        )
        conn.commit()
        return int(cur.lastrowid)


def get_ai_research_for_symbol(symbol: str) -> list[dict[str, Any]]:
    rows = get_conn().execute(
        "SELECT * FROM ai_research WHERE symbol = ? ORDER BY id DESC LIMIT 10",
        (symbol.strip().upper(),),
    ).fetchall()
    return [dict(r) for r in rows]


def get_recent_ai_research(limit: int = 30) -> list[dict[str, Any]]:
    rows = get_conn().execute(
        """
        SELECT ar.*, s.name, s.sector, s.total_score, s.grade, s.cmp
        FROM ai_research ar
        LEFT JOIN stocks s ON s.symbol = ar.symbol
        ORDER BY ar.id DESC LIMIT ?
        """,
        (limit,),
    ).fetchall()
    return [dict(r) for r in rows]


def get_user_note(symbol: str) -> dict[str, Any]:
    row = get_conn().execute("SELECT * FROM user_notes WHERE symbol = ?", (symbol.strip().upper(),)).fetchone()
    if not row:
        return {"symbol": symbol.strip().upper(), "thesis": "", "risks": "", "checklist": {}, "updated_at": None}
    d = dict(row)
    d["checklist"] = _safe_json_loads(d.pop("checklist_json", "{}"), {})
    return d


def save_user_note(symbol: str, thesis: str, risks: str, checklist: dict[str, Any]) -> None:
    with _write_lock:
        conn = get_conn()
        conn.execute(
            """
            INSERT INTO user_notes (symbol, thesis, risks, checklist_json, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(symbol) DO UPDATE SET
                thesis = excluded.thesis,
                risks = excluded.risks,
                checklist_json = excluded.checklist_json,
                updated_at = excluded.updated_at
            """,
            (symbol.strip().upper(), thesis, risks, json.dumps(checklist), utc_now_iso()),
        )
        conn.commit()


def create_scan_history(universe: str, total_symbols: int) -> int:
    with _write_lock:
        conn = get_conn()
        cur = conn.execute(
            "INSERT INTO scan_history (universe, total_symbols, succeeded, failed, started_at, status) VALUES (?, ?, 0, 0, ?, 'running')",
            (universe, total_symbols, utc_now_iso()),
        )
        conn.commit()
        return int(cur.lastrowid)


def finish_scan_history(scan_id: int, succeeded: int, failed: int, status: str = "completed") -> None:
    with _write_lock:
        conn = get_conn()
        conn.execute(
            "UPDATE scan_history SET succeeded = ?, failed = ?, finished_at = ?, status = ? WHERE id = ?",
            (succeeded, failed, utc_now_iso(), status, scan_id),
        )
        conn.commit()


def get_scan_history(limit: int = 10) -> list[dict[str, Any]]:
    rows = get_conn().execute("SELECT * FROM scan_history ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def delete_stock(symbol: str) -> bool:
    with _write_lock:
        conn = get_conn()
        cur = conn.execute("DELETE FROM stocks WHERE symbol = ?", (symbol.strip().upper(),))
        conn.commit()
        return cur.rowcount > 0
