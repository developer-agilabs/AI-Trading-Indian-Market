from __future__ import annotations

import csv
import io
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, File, Header, HTTPException, Query, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.ai_research import build_research_prompt, run_ai_research
from app.config import APP_ENV, APP_NAME, APP_VERSION, CORS_ORIGINS, DEFAULT_WEIGHTS, STATIC_DIR, UPLOAD_DIR
from app.db import (
    add_to_watchlist,
    create_watchlist,
    delete_all_user_data,
    delete_stock,
    delete_watchlist,
    get_ai_research_for_symbol,
    get_ai_settings,
    get_all_stocks,
    get_import_logs,
    get_recent_ai_research,
    get_scan_history,
    get_sectors,
    get_stock,
    get_symbol_watchlist_ids,
    get_user_note,
    get_watchlists,
    get_weights,
    init_db,
    log_import,
    remove_from_watchlist,
    save_ai_settings,
    save_scheduler_settings,
    save_user_note,
    set_setting,
    upsert_stock,
    utc_now_iso,
)
from app.security import (
    MAX_UPLOAD_BYTES,
    SESSION_COOKIE_NAME,
    SESSION_TTL_SEC,
    check_login_rate_limit,
    create_session_token,
    is_auth_enabled,
    mask_secret,
    reset_login_rate_limit,
    sanitize_upload_filename,
    verify_credentials,
    verify_session_token,
)
from app.fetchers.screener_importer import parse_screener_file
from app.fetchers.technicals import fetch_stock_chart_and_technicals
from app.fetchers.yfinance_fetcher import fetch_stock_yfinance
from app.scanner import rescore_all_stocks, scan_manager
from app.scheduler import normalize_scheduler_config, refresh_scheduler
from app.scoring import score_stock
from app.search_index import invalidate_search_index, search_symbols
from app.universe import fetch_universe


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    refresh_scheduler.start()
    yield
    refresh_scheduler.stop()


_IS_PROD = APP_ENV == "production"
app = FastAPI(
    title=APP_NAME,
    version=APP_VERSION,
    lifespan=lifespan,
    docs_url=None if _IS_PROD else "/docs",
    redoc_url=None if _IS_PROD else "/redoc",
    openapi_url=None if _IS_PROD else "/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-Hook-Token"],
)

_PUBLIC_PATHS = {
    "/",
    "/privacy",
    "/offline.html",
    "/manifest.json",
    "/sw.js",
    "/api/health",
    "/api/auth/status",
    "/api/auth/login",
    "/api/auth/logout",
}


@app.middleware("http")
async def security_and_auth_middleware(request: Request, call_next):
    path = request.url.path

    # Optional authentication enforcement for remote/mobile hosting
    if is_auth_enabled() and path.startswith("/api/") and path not in _PUBLIC_PATHS and path != "/api/scheduler/run":
        if request.method != "OPTIONS":
            token = request.cookies.get(SESSION_COOKIE_NAME)
            auth_hdr = request.headers.get("Authorization", "")
            if not token and auth_hdr.lower().startswith("bearer "):
                token = auth_hdr[7:].strip()
            user = verify_session_token(token)
            if not user:
                return JSONResponse(status_code=401, content={"detail": "Authentication required."})

    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if _IS_PROD:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


# ---------- Pydantic Models ----------

class ScanRequest(BaseModel):
    universe: str = "nifty500"
    symbols: list[str] | None = None
    limit: int | None = None


class WatchlistCreate(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    description: str = ""


class WatchlistItemAdd(BaseModel):
    symbol: str
    notes: str = ""
    target_price: float | None = None


class WeightsUpdate(BaseModel):
    growth: float = Field(ge=0, le=100)
    profitability: float = Field(ge=0, le=100)
    health: float = Field(ge=0, le=100)
    valuation: float = Field(ge=0, le=100)
    momentum: float = Field(ge=0, le=100)


class AISettingsUpdate(BaseModel):
    provider: str = "none"
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-2.5-flash"
    openai_api_key: str | None = None
    openai_model: str = "gpt-4o-mini"
    openai_base_url: str = "https://api.openai.com/v1"
    anthropic_api_key: str | None = None
    anthropic_model: str = "claude-3-5-sonnet-20241022"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.1"


class UserNoteUpdate(BaseModel):
    thesis: str = ""
    risks: str = ""
    checklist: dict[str, Any] = Field(default_factory=dict)


class AIResearchRequest(BaseModel):
    provider: str | None = None


class SchedulerConfigUpdate(BaseModel):
    enabled: bool = True
    intraday_enabled: bool = True
    intraday_times: list[str] = Field(default_factory=lambda: ["10:00", "12:00", "15:00"])
    daily_enabled: bool = True
    daily_time: str = "16:00"
    daily_market_days_only: bool = False
    target: str = "tracked"
    clear_chart_cache: bool = True
    hook_token: str | None = None
    holidays: list[str] | None = None


class SchedulerRunRequest(BaseModel):
    target: str | None = None
    label: str | None = None


class LoginRequest(BaseModel):
    username: str = "admin"
    password: str


class DeleteDataRequest(BaseModel):
    confirm: str


# ---------- Auth & Privacy Compliance ----------

@app.get("/api/auth/status")
def api_auth_status(request: Request) -> dict[str, Any]:
    if not is_auth_enabled():
        return {"auth_enabled": False, "authenticated": True, "user": "local"}
    token = request.cookies.get(SESSION_COOKIE_NAME)
    auth_hdr = request.headers.get("Authorization", "")
    if not token and auth_hdr.lower().startswith("bearer "):
        token = auth_hdr[7:].strip()
    user = verify_session_token(token)
    return {"auth_enabled": True, "authenticated": bool(user), "user": user}


@app.post("/api/auth/login")
def api_auth_login(payload: LoginRequest, request: Request, response: Response) -> dict[str, Any]:
    client_ip = request.client.host if request.client else "unknown"
    if not check_login_rate_limit(client_ip):
        raise HTTPException(status_code=429, detail="Too many login attempts. Please wait 5 minutes.")
    if not verify_credentials(payload.username, payload.password):
        raise HTTPException(status_code=401, detail="Invalid username or password.")
    reset_login_rate_limit(client_ip)
    token = create_session_token(payload.username.strip() or "admin")
    is_https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=SESSION_TTL_SEC,
        httponly=True,
        samesite="lax",
        secure=is_https,
    )
    return {"authenticated": True, "user": payload.username.strip() or "admin", "token": token}


@app.post("/api/auth/logout")
def api_auth_logout(response: Response) -> dict[str, Any]:
    response.delete_cookie(SESSION_COOKIE_NAME)
    return {"authenticated": False}


@app.post("/api/privacy/delete-data")
def api_delete_user_data(payload: DeleteDataRequest) -> dict[str, Any]:
    if payload.confirm.strip().upper() != "DELETE":
        raise HTTPException(status_code=400, detail="Please confirm by sending {\"confirm\": \"DELETE\"}.")
    removed = delete_all_user_data()
    return {"deleted": True, "removed": removed}


# ---------- Health & Overview ----------

@app.get("/api/health")
def api_health() -> dict[str, Any]:
    return {"status": "ok", "app": APP_NAME, "version": APP_VERSION}


@app.get("/api/overview")
def api_overview() -> dict[str, Any]:
    stocks = get_all_stocks(include_history=False)
    scored = [s for s in stocks if s.get("total_score") is not None]
    grade_counts: dict[str, int] = {"A+": 0, "A": 0, "B+": 0, "B": 0, "C": 0, "D": 0}
    sector_stats: dict[str, list[float]] = {}
    val_zones: dict[str, int] = {}

    for s in scored:
        g = s.get("grade") or "D"
        grade_counts[g] = grade_counts.get(g, 0) + 1
        sec = s.get("sector") or "Other"
        sector_stats.setdefault(sec, []).append(float(s["total_score"]))
        vz = s.get("valuation_zone") or "Unknown"
        val_zones[vz] = val_zones.get(vz, 0) + 1

    avg_score = round(sum(float(s["total_score"]) for s in scored) / len(scored), 1) if scored else 0.0
    top_picks = scored[:8]
    sector_ranking = sorted(
        [
            {"sector": sec, "count": len(vals), "avg_score": round(sum(vals) / len(vals), 1)}
            for sec, vals in sector_stats.items()
        ],
        key=lambda x: x["avg_score"],
        reverse=True,
    )

    from datetime import datetime, timezone
    now_dt = datetime.now(timezone.utc)
    fresh_24h = aging_7d = stale_7d = 0
    timestamps: list[str] = []
    for s in stocks:
        ts = s.get("last_fetched_at") or s.get("screener_updated_at") or s.get("updated_at")
        if ts:
            timestamps.append(ts)
            try:
                dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                age_h = (now_dt - dt).total_seconds() / 3600.0
                if age_h <= 24:
                    fresh_24h += 1
                elif age_h <= 168:
                    aging_7d += 1
                else:
                    stale_7d += 1
            except Exception:
                stale_7d += 1
        else:
            stale_7d += 1
    timestamps.sort()

    ai_cfg = get_ai_settings()
    return {
        "total_stocks": len(stocks),
        "scored_stocks": len(scored),
        "strong_picks": sum(1 for s in scored if float(s["total_score"]) >= 74),
        "garp_picks": sum(1 for s in scored if "GARP Pick" in (s.get("thesis_tags") or []) or s.get("valuation_zone") == "Attractive (GARP)"),
        "debt_free_count": sum(1 for s in stocks if not s.get("is_financial") and s.get("debt_to_equity") is not None and s["debt_to_equity"] <= 0.15),
        "avg_score": avg_score,
        "freshness": {
            "newest_at": timestamps[-1] if timestamps else None,
            "oldest_at": timestamps[0] if timestamps else None,
            "fresh_24h": fresh_24h,
            "aging_7d": aging_7d,
            "stale_7d": stale_7d,
        },
        "grade_counts": grade_counts,
        "valuation_zones": val_zones,
        "sector_ranking": sector_ranking[:10],
        "top_picks": top_picks,
        "sectors": get_sectors(),
        "ai_provider": ai_cfg.get("provider", "none"),
        "ai_configured": ai_cfg.get("provider", "none") != "none",
        "scheduler": {
            "enabled": refresh_scheduler.get_status()["config"].get("enabled", True),
            "market_status_label": refresh_scheduler.get_status()["market_status_label"],
            "is_market_open_now": refresh_scheduler.get_status()["is_market_open_now"],
            "next_run": refresh_scheduler.get_status()["next_run"],
        },
        "scan_status": scan_manager.get_status(),
        "scan_history": get_scan_history(5),
        "watchlists_count": len(get_watchlists()),
    }


# ---------- Stocks & Screener ----------

@app.get("/api/search")
def api_search(
    q: str = Query(default=""),
    scope: str = Query(default="all"),
    limit: int = Query(default=10, ge=1, le=30),
) -> dict[str, Any]:
    """Fast typeahead search backed by an in-memory pre-normalized index."""
    return {
        "query": q,
        "scope": scope,
        "items": search_symbols(q, scope=scope, limit=limit),
    }


@app.get("/api/stocks")
def api_stocks(
    q: str = "",
    sector: str = "",
    grade: str = "",
    tag: str = "",
    valuation_zone: str = "",
    cap_tier: str = "",
    min_score: float | None = None,
    min_roe: float | None = None,
    min_roce: float | None = None,
    min_rev_cagr: float | None = None,
    min_pat_cagr: float | None = None,
    min_div_yield: float | None = None,
    max_pe: float | None = None,
    max_peg: float | None = None,
    max_de: float | None = None,
    exclude_financials: bool = False,
    no_red_flags: bool = False,
    sort_by: str = "total_score",
    sort_dir: str = "desc",
    limit: int = Query(default=250, ge=1, le=1000),
) -> dict[str, Any]:
    rows = get_all_stocks(include_history=False)
    q_low = q.strip().lower()
    sec_low = sector.strip().lower()
    tag_low = tag.strip().lower()

    def passes(s: dict[str, Any]) -> bool:
        if q_low and q_low not in (s.get("symbol") or "").lower() and q_low not in (s.get("name") or "").lower() and q_low not in (s.get("industry") or "").lower():
            return False
        if sec_low and (s.get("sector") or "").lower() != sec_low:
            return False
        if grade and (s.get("grade") or "") != grade:
            return False
        if valuation_zone and (s.get("valuation_zone") or "") != valuation_zone:
            return False
        if tag_low and not any(tag_low in t.lower() for t in (s.get("thesis_tags") or [])):
            return False
        if exclude_financials and s.get("is_financial"):
            return False
        if no_red_flags and (s.get("red_flags") or []):
            return False

        mcap = s.get("market_cap_cr")
        if cap_tier == "large" and (mcap is None or mcap < 50000):
            return False
        if cap_tier == "mid" and (mcap is None or not (15000 <= mcap < 50000)):
            return False
        if cap_tier == "small" and (mcap is None or mcap >= 15000):
            return False

        if min_score is not None and (s.get("total_score") is None or s["total_score"] < min_score):
            return False
        if min_roe is not None and (s.get("roe") is None or s["roe"] < min_roe):
            return False
        if min_roce is not None and (s.get("roce") is None or s["roce"] < min_roce):
            return False
        if min_rev_cagr is not None and (s.get("revenue_cagr_3y") is None or s["revenue_cagr_3y"] < min_rev_cagr):
            return False
        if min_pat_cagr is not None and (s.get("profit_cagr_3y") is None or s["profit_cagr_3y"] < min_pat_cagr):
            return False
        if min_div_yield is not None and (s.get("dividend_yield") is None or s["dividend_yield"] < min_div_yield):
            return False
        if max_pe is not None and (s.get("pe") is None or s["pe"] <= 0 or s["pe"] > max_pe):
            return False
        if max_peg is not None and (s.get("peg") is None or s["peg"] <= 0 or s["peg"] > max_peg):
            return False
        if max_de is not None and not s.get("is_financial") and (s.get("debt_to_equity") is None or s["debt_to_equity"] > max_de):
            return False
        return True

    filtered = [s for s in rows if passes(s)]

    allowed_sort = {
        "total_score", "growth_score", "profitability_score", "health_score",
        "valuation_score", "momentum_score", "market_cap_cr", "cmp", "pe", "peg",
        "pb", "roe", "roce", "opm", "revenue_cagr_3y", "profit_cagr_3y",
        "debt_to_equity", "dividend_yield", "dividend_rate", "payout_ratio",
        "dividend_streak_years", "dividend_growth_5y", "return_1y", "pct_from_52w_high", "symbol",
    }
    key_col = sort_by if sort_by in allowed_sort else "total_score"
    reverse = sort_dir.lower() != "asc"

    if key_col == "symbol":
        filtered.sort(key=lambda x: (x.get("symbol") or ""), reverse=reverse)
    else:
        non_null = [x for x in filtered if x.get(key_col) is not None]
        nulls = [x for x in filtered if x.get(key_col) is None]
        non_null.sort(key=lambda x: float(x[key_col]), reverse=reverse)
        filtered = non_null + nulls

    return {
        "total": len(filtered),
        "items": filtered[:limit],
        "sectors": get_sectors(),
    }


@app.get("/api/stocks/export")
def api_export_stocks_csv() -> StreamingResponse:
    stocks = get_all_stocks(include_history=False)
    cols = [
        "symbol", "name", "sector", "industry", "total_score", "grade",
        "growth_score", "profitability_score", "health_score", "valuation_score", "momentum_score",
        "valuation_zone", "cmp", "market_cap_cr", "pe", "peg", "pb", "ev_ebitda",
        "roe", "roce", "opm", "npm", "revenue_cagr_3y", "profit_cagr_3y",
        "revenue_growth_yoy", "profit_growth_yoy", "debt_to_equity", "interest_coverage",
        "cfo_to_pat_3y", "promoter_holding", "promoter_pledge",
        "dividend_yield", "dividend_yield_5y_avg", "dividend_rate", "payout_ratio",
        "dividend_growth_5y", "dividend_streak_years", "ex_dividend_date",
        "last_split_factor", "last_split_date", "bonus_count", "split_count", "face_value",
        "return_1y", "pct_from_52w_high", "data_coverage",
    ]
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=cols + ["thesis_tags", "red_flags"])
    writer.writeheader()
    for s in stocks:
        row = {c: s.get(c) for c in cols}
        row["thesis_tags"] = "; ".join(s.get("thesis_tags") or [])
        row["red_flags"] = "; ".join(s.get("red_flags") or [])
        writer.writerow(row)
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=india_equity_compounders.csv"},
    )


@app.get("/api/stocks/{symbol}")
def api_stock_detail(symbol: str) -> dict[str, Any]:
    s = get_stock(symbol, include_history=True)
    if not s:
        raise HTTPException(status_code=404, detail=f"Stock '{symbol}' not found in database.")
    s["watchlist_ids"] = get_symbol_watchlist_ids(symbol)
    s["ai_research"] = get_ai_research_for_symbol(symbol)
    s["user_note"] = get_user_note(symbol)
    s["research_prompt"] = build_research_prompt(s)
    return s


@app.get("/api/stocks/{symbol}/chart")
def api_stock_chart(
    symbol: str,
    tf: str = Query(default="daily"),
    refresh: bool = Query(default=False),
) -> dict[str, Any]:
    s = get_stock(symbol, include_history=False)
    exch = (s.get("exchange") if s else None) or "NSE"
    try:
        return fetch_stock_chart_and_technicals(symbol, timeframe=tf, exchange=exch, force_refresh=refresh)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to compute chart/technicals: {exc}")


@app.post("/api/stocks/{symbol}/refresh")
def api_refresh_stock(symbol: str) -> dict[str, Any]:
    clean = symbol.strip().upper().replace(".NS", "").replace(".BO", "")
    data = fetch_stock_yfinance(clean)
    if not data:
        raise HTTPException(status_code=404, detail=f"Could not fetch live data for '{clean}' from Yahoo Finance (.NS/.BO).")
    data["last_fetched_at"] = utc_now_iso()
    upsert_stock(data, preserve_existing_non_null=True)
    merged = get_stock(clean, include_history=False)
    if merged:
        scores = score_stock(merged, weights=get_weights())
        scores["symbol"] = clean
        upsert_stock(scores, preserve_existing_non_null=True)
    invalidate_search_index()
    return api_stock_detail(clean)


@app.delete("/api/stocks/{symbol}")
def api_delete_stock(symbol: str) -> dict[str, Any]:
    ok = delete_stock(symbol)
    if not ok:
        raise HTTPException(status_code=404, detail="Stock not found.")
    invalidate_search_index()
    return {"deleted": True, "symbol": symbol.upper()}


@app.put("/api/stocks/{symbol}/note")
def api_save_note(symbol: str, payload: UserNoteUpdate) -> dict[str, Any]:
    save_user_note(symbol, payload.thesis, payload.risks, payload.checklist)
    return get_user_note(symbol)


# ---------- AI Qualitative Research ----------

@app.post("/api/stocks/{symbol}/ai-research")
async def api_ai_research(symbol: str, payload: AIResearchRequest | None = None) -> dict[str, Any]:
    stock = get_stock(symbol, include_history=True)
    if not stock:
        raise HTTPException(status_code=404, detail=f"Stock '{symbol}' not found.")
    try:
        res = await run_ai_research(stock, custom_provider=payload.provider if payload else None)
        return res
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get("/api/corporate-actions")
def api_corporate_actions(category: str = "", limit: int = Query(default=120, ge=1, le=500)) -> dict[str, Any]:
    stocks = get_all_stocks(include_history=True)
    cat_low = category.strip().lower()
    events: list[dict[str, Any]] = []
    div_leaders: list[dict[str, Any]] = []

    counts = {
        "bonus": 0,
        "split": 0,
        "demerger": 0,
        "buyback": 0,
        "rights": 0,
        "other": 0,
    }

    for s in stocks:
        sym = s["symbol"]
        name = s.get("name") or sym
        sector = s.get("sector") or ""
        if (s.get("dividend_yield") or 0) > 0 or (s.get("dividend_rate") or 0) > 0:
            div_leaders.append({
                "symbol": sym,
                "name": name,
                "sector": sector,
                "cmp": s.get("cmp"),
                "dividend_yield": s.get("dividend_yield"),
                "dividend_yield_5y_avg": s.get("dividend_yield_5y_avg"),
                "dividend_rate": s.get("dividend_rate"),
                "payout_ratio": s.get("payout_ratio"),
                "dividend_growth_5y": s.get("dividend_growth_5y"),
                "dividend_streak_years": s.get("dividend_streak_years"),
                "ex_dividend_date": s.get("ex_dividend_date"),
                "last_dividend_value": s.get("last_dividend_value"),
                "last_split_factor": s.get("last_split_factor"),
                "last_split_date": s.get("last_split_date"),
                "face_value": s.get("face_value"),
                "total_score": s.get("total_score"),
                "grade": s.get("grade"),
            })

        for ev in (s.get("corporate_actions") or []):
            cat = ev.get("category") or "Other"
            cl = cat.lower()
            if "bonus" in cl and "split / bonus" not in cl:
                counts["bonus"] += 1
            elif "split" in cl:
                counts["split"] += 1
            elif "demerger" in cl:
                counts["demerger"] += 1
            elif "buyback" in cl:
                counts["buyback"] += 1
            elif "right" in cl:
                counts["rights"] += 1
            else:
                counts["other"] += 1

            if cat_low and cat_low not in cl:
                continue
            events.append({
                "symbol": sym,
                "name": name,
                "sector": sector,
                "total_score": s.get("total_score"),
                "grade": s.get("grade"),
                **ev,
            })

    events.sort(key=lambda x: x.get("date") or "", reverse=True)
    div_leaders.sort(key=lambda x: float(x.get("dividend_yield") or 0), reverse=True)

    return {
        "total_events": len(events),
        "counts": counts,
        "events": events[:limit],
        "dividend_leaders": div_leaders,
    }


@app.post("/api/corporate-actions/refresh-all")
def api_refresh_all_corporate_actions() -> dict[str, Any]:
    stocks = get_all_stocks(include_history=False)
    symbols = [s["symbol"] for s in stocks]
    if not symbols:
        return {"started": False, "reason": "No tracked stocks yet."}
    return scan_manager.start_universe_scan(symbols=symbols)


@app.get("/api/ai-research")
def api_recent_ai_research() -> dict[str, Any]:
    return {"items": get_recent_ai_research(30)}


# ---------- Scanner ----------

@app.post("/api/scan/start")
def api_scan_start(req: ScanRequest) -> dict[str, Any]:
    return scan_manager.start_universe_scan(universe=req.universe, symbols=req.symbols, limit=req.limit)


@app.post("/api/scan/stop")
def api_scan_stop() -> dict[str, Any]:
    stopped = scan_manager.stop()
    return {"stopped": stopped, "status": scan_manager.get_status()}


@app.get("/api/scan/status")
def api_scan_status() -> dict[str, Any]:
    return scan_manager.get_status()


# ---------- Scheduler & On-Demand Refresh Hook ----------

@app.get("/api/scheduler/status")
def api_scheduler_status() -> dict[str, Any]:
    return refresh_scheduler.get_status()


@app.put("/api/scheduler/config")
def api_scheduler_config(payload: SchedulerConfigUpdate) -> dict[str, Any]:
    cfg = normalize_scheduler_config(payload.model_dump(exclude_none=False))
    save_scheduler_settings(cfg)
    return refresh_scheduler.get_status()


@app.post("/api/scheduler/run")
def api_scheduler_run(
    payload: SchedulerRunRequest | None = None,
    x_hook_token: str | None = Header(default=None, alias="X-Hook-Token"),
) -> dict[str, Any]:
    cfg = refresh_scheduler.get_status()["config"]
    if cfg.get("hook_token_set"):
        from app.db import get_scheduler_settings
        expected = (get_scheduler_settings().get("hook_token") or "").strip()
        if expected and (x_hook_token or "").strip() != expected:
            raise HTTPException(status_code=401, detail="Invalid or missing X-Hook-Token header.")
    return refresh_scheduler.trigger_refresh(
        trigger_type="on_demand",
        slot_label=payload.label if payload and payload.label else None,
        target_override=payload.target if payload and payload.target else None,
    )


@app.get("/api/universes")
def api_universes() -> dict[str, Any]:
    return {
        "items": [
            {"id": "starter", "name": "Starter 30", "description": "Fast smoke scan of 30 blue-chip Indian leaders (~30s)"},
            {"id": "nifty50", "name": "Nifty 50", "description": "India's top 50 large-cap companies (~1 min)"},
            {"id": "nifty100", "name": "Nifty 100", "description": "Large-cap Nifty 50 + Nifty Next 50 (~2 min)"},
            {"id": "nifty200", "name": "Nifty 200", "description": "Broad large & mid-cap leaders (~4 min)"},
            {"id": "midcap150", "name": "Midcap 150", "description": "High-growth mid-cap universe (~3 min)"},
            {"id": "nifty500", "name": "Nifty 500 (Default)", "description": "Complete Nifty 500 large, mid & small-cap universe (~8-12 min)"},
            {"id": "smallcap250", "name": "Smallcap 250", "description": "Emerging small-cap compounders (~5 min)"},
        ]
    }


@app.get("/api/universes/{universe}/preview")
def api_universe_preview(universe: str) -> dict[str, Any]:
    items = fetch_universe(universe)
    return {"universe": universe, "count": len(items), "sample": items[:15]}


# ---------- Screener.in Upload ----------

@app.post("/api/upload/screener")
async def api_upload_screener(
    file: UploadFile = File(...),
    enrich: bool = Query(default=False),
) -> dict[str, Any]:
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File too large. Maximum allowed upload size is 10 MB.")

    try:
        filename, safe_disk_name = sanitize_upload_filename(file.filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    # Save copy safely inside UPLOAD_DIR (immune to path traversal)
    target_path = (UPLOAD_DIR / safe_disk_name).resolve()
    if UPLOAD_DIR.resolve() not in target_path.parents:
        raise HTTPException(status_code=400, detail="Invalid upload filename.")
    target_path.write_bytes(content)

    try:
        fmt, records, meta = parse_screener_file(content, filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    weights = get_weights()
    matched = 0
    symbols_imported: list[str] = []
    for rec in records:
        sym = rec["symbol"]
        rec["screener_updated_at"] = utc_now_iso()
        upsert_stock(rec, preserve_existing_non_null=True)
        merged = get_stock(sym, include_history=False)
        if merged:
            scores = score_stock(merged, weights=weights)
            scores["symbol"] = sym
            upsert_stock(scores, preserve_existing_non_null=True)
            matched += 1
            symbols_imported.append(sym)

    log_id = log_import(filename, fmt, len(records), matched, meta)
    invalidate_search_index()

    enrich_started = False
    if enrich and symbols_imported:
        res = scan_manager.start_universe_scan(symbols=symbols_imported[:150])
        enrich_started = bool(res.get("started"))

    return {
        "import_id": log_id,
        "filename": filename,
        "format_detected": fmt,
        "rows_parsed": len(records),
        "rows_saved": matched,
        "columns_mapped": meta.get("columns_mapped", {}),
        "enrich_started": enrich_started,
        "symbols_preview": symbols_imported[:20],
    }


@app.get("/api/upload/logs")
def api_upload_logs() -> dict[str, Any]:
    return {"items": get_import_logs(20)}


@app.get("/api/upload/template")
def api_upload_template() -> StreamingResponse:
    headers = [
        "Name", "NSE Code", "BSE Code", "Sector", "CMP Rs.", "Mar Cap Rs.Cr.",
        "P/E", "Price to book value", "PEG Ratio", "EV / EBITDA", "Div Yld %",
        "ROCE %", "ROE %", "OPM %", "Debt / Eq", "Interest Coverage Ratio",
        "Sales growth 3Years", "Profit growth 3Years", "Sales growth 5Years",
        "Profit growth 5Years", "Qtr Sales Var %", "Qtr Profit Var %",
        "Promoter holding %", "Pledged percentage", "CFO/PAT",
    ]
    sample_rows = [
        ["Persistent Systems", "PERSISTENT", "533179", "Information Technology", 5600, 86000, 62, 14.2, 1.9, 41, 0.5, 31.4, 24.8, 17.5, 0.05, 45, 28.5, 34.2, 23.0, 29.5, 20.1, 24.3, 30.8, 0.0, 1.05],
        ["Polycab India", "POLYCAB", "542652", "Industrials", 6800, 102000, 54, 11.4, 1.7, 36, 0.45, 27.6, 21.9, 13.8, 0.03, 38, 25.1, 28.8, 18.4, 24.1, 16.5, 19.2, 65.2, 0.0, 0.92],
    ]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(headers)
    w.writerows(sample_rows)
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=screener_template.csv"},
    )


# ---------- Watchlists ----------

@app.get("/api/watchlists")
def api_get_watchlists() -> dict[str, Any]:
    return {"items": get_watchlists()}


@app.post("/api/watchlists")
def api_create_watchlist(payload: WatchlistCreate) -> dict[str, Any]:
    try:
        return create_watchlist(payload.name, payload.description)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Watchlist name already exists or invalid: {exc}")


@app.delete("/api/watchlists/{watchlist_id}")
def api_delete_watchlist(watchlist_id: int) -> dict[str, Any]:
    ok = delete_watchlist(watchlist_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Watchlist not found.")
    return {"deleted": True}


@app.post("/api/watchlists/{watchlist_id}/items")
def api_add_watchlist_item(watchlist_id: int, payload: WatchlistItemAdd) -> dict[str, Any]:
    add_to_watchlist(watchlist_id, payload.symbol, payload.notes, payload.target_price)
    return {"added": True, "symbol": payload.symbol.upper()}


@app.delete("/api/watchlists/{watchlist_id}/items/{symbol}")
def api_remove_watchlist_item(watchlist_id: int, symbol: str) -> dict[str, Any]:
    remove_from_watchlist(watchlist_id, symbol)
    return {"removed": True}


# ---------- Settings ----------

@app.get("/api/settings")
def api_get_settings() -> dict[str, Any]:
    ai = get_ai_settings()
    # Mask API keys when returning to UI
    masked_ai = dict(ai)
    for k in ("gemini_api_key", "openai_api_key", "anthropic_api_key"):
        v = ai.get(k) or ""
        masked_ai[f"{k}_set"] = bool(v)
        masked_ai[k] = mask_secret(v)
    return {
        "weights": get_weights(),
        "default_weights": DEFAULT_WEIGHTS,
        "ai": masked_ai,
    }


@app.put("/api/settings/weights")
def api_update_weights(payload: WeightsUpdate) -> dict[str, Any]:
    raw = payload.model_dump()
    if sum(raw.values()) <= 0:
        raise HTTPException(status_code=400, detail="Weights must sum to a positive number.")
    set_setting("weights", raw)
    rescored = rescore_all_stocks()
    return {"weights": get_weights(), "rescored": rescored}


@app.put("/api/settings/ai")
def api_update_ai(payload: AISettingsUpdate) -> dict[str, Any]:
    current = get_ai_settings()
    data = payload.model_dump()
    current["provider"] = data["provider"].lower().strip()
    current["gemini_model"] = data["gemini_model"]
    current["openai_model"] = data["openai_model"]
    current["openai_base_url"] = data["openai_base_url"]
    current["anthropic_model"] = data["anthropic_model"]
    current["ollama_base_url"] = data["ollama_base_url"]
    current["ollama_model"] = data["ollama_model"]

    # Only update API keys if user typed a new non-masked value
    for key_field in ("gemini_api_key", "openai_api_key", "anthropic_api_key"):
        val = data.get(key_field)
        if val is not None and not val.startswith("••••"):
            current[key_field] = val.strip()

    save_ai_settings(current)
    return api_get_settings()


# ---------- Static Frontend, PWA & Privacy Policy ----------

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def serve_index() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/manifest.json")
def serve_manifest() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "manifest.json"), media_type="application/manifest+json")


@app.get("/sw.js")
def serve_sw() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "sw.js"), media_type="application/javascript", headers={"Service-Worker-Allowed": "/"})


@app.get("/offline.html")
def serve_offline() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "offline.html"))


@app.get("/privacy")
def serve_privacy() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "privacy.html"))
