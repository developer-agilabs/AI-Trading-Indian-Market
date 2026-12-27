# AGENTS.md — India Equity Compounder Technical Architecture

Architecture, component guide, interaction diagrams, and engineering conventions for AI agents and developers working on **India Equity Compounder** (local NSE/BSE long-term fundamental & technical research platform).

---

## 1. System Overview

India Equity Compounder is a **zero-Node.js, local-first** Python web application designed to discover, score, monitor, and research Indian equities listed on **NSE/BSE**.

### Design Principles
- **Local-First Persistence**: All stocks, financials, watchlists, AI memos, notes, and settings live in a single SQLite WAL database (`data/equity_lab.db`).
- **Hybrid Free Data Pipeline**: Combines live `yfinance` statements/prices/OHLCV, official **NSE Archives** index CSVs, official **NSE Corporate Actions** JSON API, and user-uploaded **Screener.in** CSV/Excel exports.
- **Sector-Aware Scoring**: Automatically differentiates **Financials (Banks/NBFCs/Insurance)** from **Corporate / Non-Financial** equities so meaningless metrics (`ROCE`, `OPM`, `D/E` caps) don't distort rankings.
- **Zero-CDN Frontend**: Single-page vanilla HTML/CSS/JS dashboard with custom **offline SVG charts** (radar, 1Y price, multi-year financials, annual dividends, interactive candlestick/line + Volume + RSI + MACD).
- **Optional Pluggable AI**: Supports Gemini, OpenAI (or compatible), Anthropic Claude, and local Ollama via REST (`httpx`), with a **zero-key prompt-copy fallback**.

---

## 2. Repository & Component Map

```text
AI-Trading-Indian-Market/
├── start.bat                         # Windows one-click launcher (uses Python 3.12)
├── run.py                            # Uvicorn entrypoint + auto-opens browser
├── requirements.txt                  # Python runtime dependencies
├── .env.example                      # Optional environment & security config template
├── Dockerfile                        # Production container (non-root, persistent /app/data)
├── docker-compose.yml                # One-command container deployment
├── INSTRUCTIONS.md                   # Run, debug, logs & SQLite ops manual
├── AGENTS.md                         # This architecture & agent guidelines doc
├── mobile/                           # Capacitor Android wrapper & Play Store assets
│   ├── package.json                  # Capacitor core / android / status-bar
│   ├── capacitor.config.json         # HTTPS-only Android config (in.compounder.equitylab)
│   ├── PLAY_STORE_GUIDE.md           # Signed .aab & Play Console Internal Testing guide
│   ├── web/                          # Bundled fallback pages (index.html, error.html)
│   └── android-templates/            # network_security_config.xml & manifest hardening notes
├── app/
│   ├── __init__.py
│   ├── config.py                     # Paths, defaults, auth/CORS, holidays, sector rules
│   ├── security.py                   # Fernet secret encryption, HMAC auth, upload sanitizer
│   ├── main.py                       # FastAPI app, security/auth middleware, REST API, PWA routes
│   ├── db.py                         # SQLite WAL engine, schema, migrations, encrypted settings
│   ├── universe.py                   # NSE index CSV fetcher + 3-day cache + fallback list
│   ├── scoring.py                    # 5-pillar sector-aware scoring, tags & red flags
│   ├── scanner.py                    # Threaded background scan orchestrator + progress state
│   ├── scheduler.py                  # IST market-open 3x intraday + daily + on-demand hook
│   ├── ai_research.py                # Neutral prompt builder + Gemini/OpenAI/Anthropic/Ollama
│   ├── fetchers/
│   │   ├── __init__.py
│   │   ├── yfinance_fetcher.py       # Info, 4-5Y statements, 1Y history, dividends & splits
│   │   ├── corporate_actions.py      # Official NSE corporate actions + yf reconciliation
│   │   ├── technicals.py             # Multi-timeframe OHLCV + indicators + clear_chart_cache()
│   │   └── screener_importer.py      # Screener.in table CSV/XLSX & single-company XLSX parser
│   └── static/
│       ├── index.html                # Single-page dashboard shell, mobile nav & auth gate
│       ├── styles.css                # Dark/light tokens, responsive mobile rules & charts
│       ├── app.js                    # State, API, offline SVG charts, touch crosshair, SW reg
│       ├── manifest.json             # PWA web app manifest
│       ├── sw.js                     # Service worker (app-shell cache + offline fallback)
│       ├── offline.html              # Offline fallback page
│       ├── privacy.html              # Play Store compliant Privacy Policy page
│       └── icons/                    # Generated PNG icons (180, 192, 512, maskable-512)
└── data/                             # Runtime-only (gitignored)
    ├── equity_lab.db                 # SQLite database (+ -wal / -shm)
    ├── .fernet.key / .session.key    # Auto-generated local encryption/session keys
    ├── cache/                        # Cached NSE constituent JSON files
    ├── uploads/                      # Sanitized copies of uploaded Screener.in files
    └── logs/                         # Optional captured server logs
```

---

## 3. Component Responsibilities

| Component | Module | Responsibility | Key Dependencies |
|---|---|---|---|
| **SPA Dashboard** | `app/static/*` | Renders 7 views (`Overview`, `Screener`, `Watchlists`, `Div & Actions`, `Scan & Import`, `AI Research`, `Settings`), Deep-Dive Drawer (6 tabs), offline SVG charts, freshness badges, and background scan polling. | Browser Fetch API |
| **API Gateway** | `app/main.py` | Exposes REST endpoints (`/api/*`), Pydantic validation, CSV exports, file uploads, CORS/local serving, and FastAPI lifespan DB initialization. | `fastapi`, `uvicorn`, `pydantic` |
| **Configuration** | `app/config.py` | Loads `.env`, ensures `data/` directories exist, defines `DEFAULT_WEIGHTS` & `DEFAULT_AI_SETTINGS`, and provides `is_financial_sector()`. | `python-dotenv`, `pathlib` |
| **Persistence Layer** | `app/db.py` | Thread-local SQLite connections in WAL mode with global `_write_lock`, idempotent `ALTER TABLE` schema migrations, non-null merge upserts, and JSON serialization. | `sqlite3`, `threading` |
| **Universe Manager** | `app/universe.py` | Fetches official NSE CSV lists (`nifty50`–`nifty500`, `midcap150`, `smallcap250`), caches for 3 days in `data/cache/`, falls back to curated liquid stocks if offline/blocked. | `requests`, `csv` |
| **Fundamental Fetcher** | `app/fetchers/yfinance_fetcher.py` | Pulls `.NS` (fallback `.BO`) `info`, 1Y price history, Income/Balance/Cashflow statements (INR Cr), derives 3Y/5Y CAGRs, ROCE, OPM trend, CFO/PAT, ICR, FCF yield, and invokes corporate actions enrichment. | `yfinance`, `pandas` |
| **Corporate Actions** | `app/fetchers/corporate_actions.py` | Maintains cookie-warmed NSE session, classifies `Bonus`, `Stock Split`, `Demerger`, `Buyback`, `Rights Issue`, `Dividend`, merges with multi-decade `yfinance` splits/dividends, computes streak, 5Y growth CAGR, and cumulative share multiplier. | `requests`, `fractions` |
| **Technicals Engine** | `app/fetchers/technicals.py` | Fetches multi-timeframe OHLCV (`daily`, `1y`, `monthly`, `5y`, `yearly`) with 5-minute TTL in-memory cache, computes SMA20/50/200, EMA20, Bollinger(20,2), RSI(14), MACD(12,26,9), Support/Resistance, Returns (`1D`–`5Y`), and consistent Daily/Monthly/Yearly trend matrix. | `yfinance`, `pandas`, `numpy` |
| **Screener Importer** | `app/fetchers/screener_importer.py` | Auto-detects & parses Screener.in **query table exports** (`.csv`/`.xlsx`) and **single-company Excel workbooks** (`Data Sheet`), normalizes column aliases, and outputs DB-ready dicts. | `pandas`, `openpyxl` |
| **Scoring Engine** | `app/scoring.py` | Computes 0–100 composite score across 5 customizable pillars using piecewise linear curves, sector-aware metric weights, `data_coverage` %, `valuation_zone`, `thesis_tags`, and `red_flags`. | Pure Python (`math`) |
| **Scan Orchestrator** | `app/scanner.py` | Runs background `ThreadPoolExecutor` scans with request throttling, stop signaling, non-null merge + rescore, progress state, and `scan_history` recording. | `concurrent.futures`, `threading` |
| **AI Research Lab** | `app/ai_research.py` | Builds neutral, educational institutional research prompts from quantitative snapshots + multi-year financials; calls Gemini, OpenAI-compatible, Anthropic, or Ollama via async HTTP; extracts JSON rating metadata (`verdict`, `conviction`, moat/mgmt/runway/risk). | `httpx`, `re`, `json` |
| **Refresh Scheduler** | `app/scheduler.py` | Runs IST (`Asia/Kolkata`) background scheduler: 3× intraday (`10:00`, `12:00`, `15:00`) on NSE market-open days + once daily (`16:00`), skips weekends/holidays, tracks fired slots in SQLite to prevent double-runs, clears chart cache on completion, and handles on-demand hooks. | `zoneinfo`, `threading` |
| **Security & Auth** | `app/security.py` | Fernet encryption at rest (`enc:v1:`) for API keys & `hook_token`, optional HMAC-SHA256 session cookie / Bearer auth with IP rate limiting, and upload filename/extension/size sanitization (10 MB max). | `cryptography`, `hmac` |
| **PWA & Android Shell** | `app/static/*`, `mobile/` | Installable PWA (`manifest.json`, `sw.js`, `offline.html`, `/privacy`, PNG icons, mobile bottom nav, touch crosshair) + Capacitor Android project scaffold & Play Store compliance guide. | Capacitor 6, Service Worker |

---

## 4. High-Level Architecture Diagram

```mermaid
flowchart TB
    subgraph Client["Client Layer (Browser / PWA / Android Capacitor — Zero CDN)"]
        UI["SPA Dashboard + Mobile Bottom Nav (index.html / styles.css / app.js)"]
        SW["Service Worker & Offline Cache (sw.js / manifest.json)"]
        SVG["Offline SVG Charts (Touch + Hover Crosshair)"]
        UI --> SVG
        UI --> SW
    end

    subgraph Server["Application Layer (FastAPI / Uvicorn — HTTPS in Prod)"]
        SEC["Security & Auth Middleware (app/security.py)"]
        API["REST API Router (app/main.py)"]
        SCHED["RefreshScheduler IST (app/scheduler.py)"]
        SCAN["ScanManager (app/scanner.py)"]
        SCORE["Scoring Engine (app/scoring.py)"]
        AI["AI Research Engine (app/ai_research.py)"]
        CFG["Config & Holidays (app/config.py)"]
    end

    subgraph DataLayer["Data Ingestion & Analysis Layer"]
        UNIV["Universe Manager (app/universe.py)"]
        YF["yfinance Fetcher (yfinance_fetcher.py)"]
        CA["Corporate Actions Fetcher (corporate_actions.py)"]
        TECH["Technicals Engine (technicals.py + 5m Cache)"]
        IMP["Screener.in Importer (screener_importer.py)"]
    end

    subgraph Storage["Local Storage (data/)"]
        DB["SQLite WAL DB (equity_lab.db)"]
        CACHE["NSE Index Cache (data/cache/*.json)"]
        UPLOADS["Uploaded Files (data/uploads/*)"]
    end

    subgraph External["External Services"]
        NSECSV["NSE Archives (Index CSVs)"]
        NSEAPI["NSE Corporate Actions API"]
        YFIN["Yahoo Finance (.NS / .BO)"]
        LLMS["Optional LLMs (Gemini / OpenAI / Anthropic / Ollama)"]
    end

    UI <-->|"HTTP/HTTPS JSON & Multipart"| SEC --> API
    SCHED --> SCAN
    SCHED --> TECH
    SCHED --> DB
    API --> SCHED
    API --> SCAN
    API --> TECH
    API --> IMP
    API --> AI
    API --> SCORE
    API <--> DB

    SCAN --> UNIV
    SCAN --> YF
    SCAN --> SCORE
    SCAN --> DB

    UNIV <--> CACHE
    UNIV --> NSECSV
    YF --> YFIN
    YF --> CA
    CA --> NSEAPI
    TECH --> YFIN
    IMP --> UPLOADS
    IMP --> SCORE
    AI --> LLMS
    CFG -.-> API
    CFG -.-> SCORE
    CFG -.-> AI
```

---

## 5. Swimlane Diagrams (Cross-Functional Lanes)

### 5.1 Universe Scan & Fundamental Enrichment Flow

```mermaid
flowchart LR
    subgraph User["Lane 1: User / Browser UI"]
        U1["Click Start Universe Scan"]
        U2["Poll /api/scan/status (1.8s)"]
        U3["View Updated Overview & Screener"]
    end

    subgraph API["Lane 2: FastAPI (app/main.py)"]
        A1["POST /api/scan/start"]
        A2["GET /api/scan/status"]
        A3["GET /api/stocks"]
    end

    subgraph Worker["Lane 3: ScanManager (ThreadPool)"]
        W1["fetch_universe (Nifty 500)"]
        W2["Throttle + fetch_stock_yfinance"]
        W3["merge_corporate_actions"]
        W4["score_stock (5 Pillars)"]
    end

    subgraph Ext["Lane 4: External Sources"]
        E1["NSE Archives CSV"]
        E2["Yahoo Finance (.NS/.BO)"]
        E3["NSE Corp Actions JSON"]
    end

    subgraph DB["Lane 5: SQLite (equity_lab.db)"]
        D1[("scan_history")]
        D2[("stocks (upsert non-null)")]
    end

    U1 --> A1 --> W1
    W1 --> E1
    W1 --> D1
    W1 --> W2
    W2 --> E2
    W2 --> W3 --> E3
    W3 --> D2
    W3 --> W4 --> D2
    U2 --> A2
    W4 -.->|"updates progress"| A2
    D2 --> A3 --> U3
```

### 5.2 Screener.in Upload & Non-Destructive Merge Flow

```mermaid
flowchart LR
    subgraph User["Lane 1: User / Browser UI"]
        SU1["Drop CSV / XLSX in Dropzone"]
        SU2["Optional: Auto-enrich checked"]
        SU3["Inspect Mapped Columns & Results"]
    end

    subgraph API["Lane 2: FastAPI (app/main.py)"]
        SA1["POST /api/upload/screener"]
        SA2["Save raw file to data/uploads/"]
        SA3["Return import summary + enrich status"]
    end

    subgraph Parser["Lane 3: screener_importer.py"]
        SP1{"Detect Workbook Format"}
        SP2["Parse Single-Company Data Sheet"]
        SP3["Parse Tabular Export + Alias Match"]
        SP4["Normalize Symbols & Numeric Units"]
    end

    subgraph Core["Lane 4: Scoring & Scanner"]
        SC1["score_stock on merged record"]
        SC2["scan_manager.start_universe_scan (custom)"]
    end

    subgraph DB["Lane 5: SQLite"]
        SD1[("stocks (preserve non-null)")]
        SD2[("import_logs")]
    end

    SU1 --> SA1 --> SA2 --> SP1
    SP1 -->|"Has 'Data Sheet'"| SP2 --> SP4
    SP1 -->|"CSV / Table XLSX"| SP3 --> SP4
    SP4 --> SD1
    SD1 --> SC1 --> SD1
    SC1 --> SD2 --> SA3 --> SU3
    SU2 -.->|"enrich=true"| SC2 -.-> SD1
```

---

## 6. Sequence Diagrams

### 6.1 Background Universe Scan (`Nifty 500` / Custom Symbols)

```mermaid
sequenceDiagram
    actor User
    participant UI as Browser UI
    participant API as FastAPI (main.py)
    participant SM as ScanManager
    participant U as universe.py
    participant YF as yfinance_fetcher.py
    participant CA as corporate_actions.py
    participant SC as scoring.py
    participant DB as SQLite (db.py)

    User->>UI: Select Nifty 500 & click Start
    UI->>API: POST /api/scan/start {universe: "nifty500"}
    API->>SM: start_universe_scan("nifty500")
    SM->>U: fetch_universe("nifty500")
    U-->>SM: 500 constituent symbols (cache or NSE CSV)
    SM->>DB: create_scan_history("nifty500", 500)
    SM-->>API: {started: true, total: 500}
    API-->>UI: 200 OK

    loop Every 1.8s while running
        UI->>API: GET /api/scan/status
        API->>SM: get_status()
        API-->>UI: {completed, total, succeeded, failed, current_symbol}
    end

    par ThreadPoolExecutor (SCAN_MAX_WORKERS=4)
        SM->>YF: fetch_stock_yfinance(symbol)
        YF->>CA: fetch_nse_corporate_actions(symbol)
        CA-->>YF: NSE Bonus / Split / Demerger / Dividend JSON
        YF-->>SM: Normalized stock dict + statements + 1Y history
        SM->>DB: upsert_stock(data, preserve_existing_non_null=True)
        SM->>DB: get_stock(symbol)
        DB-->>SM: Merged Screener + yfinance record
        SM->>SC: score_stock(merged, weights)
        SC-->>SM: Scores, grade, tags, red_flags, breakdown
        SM->>DB: upsert_stock(scores, preserve_existing_non_null=True)
    end

    SM->>DB: finish_scan_history(scan_id, succeeded, failed)
    UI->>API: GET /api/overview & /api/stocks
    API-->>UI: Refreshed dashboard with freshness badges
```

### 6.2 Interactive Multi-Timeframe Chart & Technical Signals

```mermaid
sequenceDiagram
    actor User
    participant UI as Deep-Dive Drawer
    participant API as FastAPI (main.py)
    participant T as technicals.py
    participant Cache as In-Memory Cache (5m TTL)
    participant YF as Yahoo Finance

    User->>UI: Open stock -> Chart & Technicals tab
    UI->>API: GET /api/stocks/{symbol}/chart?tf=daily&refresh=false
    API->>T: fetch_stock_chart_and_technicals(symbol, "daily")
    T->>Cache: Lookup (symbol, "daily")

    alt Cache Hit (< 5 min old)
        Cache-->>T: Cached OHLCV + technicals payload
    else Cache Miss or refresh=true
        T->>YF: history(period="2y", interval="1d")
        YF-->>T: Daily OHLCV DataFrame
        T->>YF: history(period="10y", interval="1mo")
        YF-->>T: Monthly OHLCV DataFrame (consistent Yearly/3Y/5Y)
        T->>T: Compute SMA20/50/200, EMA20, BB, RSI(14), MACD, S/R
        T->>T: Build Daily/Monthly/Yearly Trend Matrix
        T->>Cache: Store payload with analyzed_at UTC timestamp
    end

    T-->>API: {candles, technicals, analyzed_at}
    API-->>UI: 200 OK JSON
    UI->>UI: Render SVG Candles/Line, Vol, RSI, MACD + Freshness Pill
    User->>UI: Hover candle / toggle Bollinger / switch Monthly (3Y)
    UI->>UI: Update crosshair tooltip or re-query ?tf=monthly
```

### 6.3 Hybrid AI Qualitative Research Memo

```mermaid
sequenceDiagram
    actor User
    participant UI as Drawer AI Tab
    participant API as FastAPI (main.py)
    participant AI as ai_research.py
    participant DB as SQLite (db.py)
    participant LLM as Gemini / OpenAI / Anthropic / Ollama

    User->>UI: Click Generate AI Research Memo
    UI->>API: POST /api/stocks/{symbol}/ai-research
    API->>DB: get_stock(symbol, include_history=True)
    DB-->>API: Quantitative snapshot + 4-5Y financials + flags
    API->>AI: run_ai_research(stock)
    AI->>DB: get_ai_settings()
    AI->>AI: build_research_prompt(stock)

    alt provider == "none"
        AI-->>API: {mode: "prompt_only", prompt}
        API-->>UI: Show copyable institutional prompt
    else Provider Configured
        AI->>LLM: Async HTTP POST prompt (timeout 90s)
        LLM-->>AI: Structured markdown memo + trailing JSON ratings
        AI->>AI: Extract verdict, conviction, moat/mgmt/runway/risk ratings
        AI->>DB: save_ai_research(record)
        AI-->>API: {mode: "generated", record}
        API-->>UI: Render formatted markdown memo & rating badges
    end
```

### 6.4 Scheduled (IST 3× Market-Open / Daily) & On-Demand Refresh Flow

```mermaid
sequenceDiagram
    participant Cron as IST Clock / External Hook
    participant SCH as RefreshScheduler (scheduler.py)
    participant API as FastAPI (/api/scheduler/run)
    participant SM as ScanManager (scanner.py)
    participant T as technicals.py Cache
    participant DB as SQLite (db.py)

    alt Scheduled Tick (every 20s, Asia/Kolkata)
        Cron->>SCH: 10:00 / 12:00 / 15:00 (open day) or 16:00 (daily)
        SCH->>SCH: Check weekday, holiday list & fired_slots
    else On-Demand Hook (UI Button / curl / Task Scheduler)
        Cron->>API: POST /api/scheduler/run (optional X-Hook-Token)
        API->>SCH: trigger_refresh("on_demand")
    end

    SCH->>DB: create_scheduler_log(status="running")
    SCH->>SM: start_universe_scan(tracked or universe)
    alt Another scan already active
        SM-->>SCH: {started: false}
        SCH->>DB: finish_scheduler_log(status="skipped")
    else Scan started
        SM-->>SCH: {started: true, total}
        loop Poll until scan finishes (2s)
            SCH->>SM: get_status()
        end
        SCH->>T: clear_chart_cache()
        SCH->>DB: finish_scheduler_log(succeeded, failed, status)
    end
```

---

## 7. SQLite Entity-Relationship Diagram

```mermaid
erDiagram
    STOCKS {
        text symbol PK
        text exchange
        text name
        text sector
        int is_financial
        real cmp
        real market_cap_cr
        real pe
        real peg
        real roe
        real roce
        real dividend_yield
        real dividend_rate
        int dividend_streak_years
        int bonus_count
        int split_count
        real total_score
        text grade
        real data_coverage
        text score_breakdown_json
        text annual_financials_json
        text corporate_actions_json
        text dividend_history_json
        text last_fetched_at
        text screener_updated_at
        text updated_at
    }

    WATCHLISTS {
        int id PK
        text name UK
        text description
        text created_at
    }

    WATCHLIST_ITEMS {
        int watchlist_id PK,FK
        text symbol PK,FK
        text notes
        real target_price
        text added_at
    }

    AI_RESEARCH {
        int id PK
        text symbol FK
        text provider
        text model
        text verdict
        text conviction
        int moat_rating
        int management_rating
        int growth_runway_rating
        int risk_rating
        text content_markdown
        text created_at
    }

    USER_NOTES {
        text symbol PK,FK
        text thesis
        text risks
        text checklist_json
        text updated_at
    }

    SETTINGS {
        text key PK
        text value_json
        text updated_at
    }

    IMPORT_LOGS {
        int id PK
        text filename
        text format_detected
        int rows_processed
        int rows_matched
        text summary_json
        text created_at
    }

    SCAN_HISTORY {
        int id PK
        text universe
        int total_symbols
        int succeeded
        int failed
        text started_at
        text finished_at
        text status
    }

    SCHEDULER_LOGS {
        int id PK
        text trigger_type
        text slot_label
        text target
        int total_symbols
        int succeeded
        int failed
        text status
        text message
        text started_at
        text finished_at
    }

    WATCHLISTS ||--o{ WATCHLIST_ITEMS : contains
    STOCKS ||--o{ WATCHLIST_ITEMS : tracked_in
    STOCKS ||--o{ AI_RESEARCH : analyzed_by
    STOCKS ||--o| USER_NOTES : annotated_with
```

---

## 8. REST API Surface Summary

| Group | Method & Path | Purpose |
|---|---|---|
| **Health & Overview** | `GET /api/health` | Liveness check |
| | `GET /api/overview` | KPI totals, grade/sector/valuation distributions, freshness counts |
| **Stocks & Screener** | `GET /api/stocks` | Multi-filter, sortable stock listing (supports `min_div_yield`, `cap_tier`, `no_red_flags`, etc.) |
| | `GET /api/stocks/export` | Download full scored universe as CSV (including dividend/split/bonus columns) |
| | `GET /api/stocks/{symbol}` | Full stock record, financials, corporate actions, watchlists, AI memos, user note, prompt |
| | `GET /api/stocks/{symbol}/chart` | Multi-timeframe OHLCV + indicators + Daily/Monthly/Yearly signals (`?tf=...&refresh=...`) |
| | `POST /api/stocks/{symbol}/refresh` | Refresh single stock via `yfinance` + NSE corporate actions & re-score |
| | `PUT /api/stocks/{symbol}/note` | Save personal thesis, risks & 6-point checklist |
| | `DELETE /api/stocks/{symbol}` | Remove stock from local DB |
| **Corporate Actions** | `GET /api/corporate-actions` | Cross-universe dividend leaders & filterable Bonus/Split/Demerger/Buyback/Rights feed |
| | `POST /api/corporate-actions/refresh-all` | Trigger background refresh across all tracked symbols |
| **Scanner** | `POST /api/scan/start` | Launch background scan (`universe`, `symbols`, `limit`) |
| | `POST /api/scan/stop` | Cancel active scan cleanly |
| | `GET /api/scan/status` | Live progress, current symbol, succeeded/failed counts, recent errors |
| | `GET /api/universes` | Available NSE index universes |
| **Screener.in Upload** | `POST /api/upload/screener` | Upload `.csv`/`.xlsx` (query table or single-company `Data Sheet`), optional `?enrich=true` |
| | `GET /api/upload/logs` | Recent upload logs & mapped columns |
| | `GET /api/upload/template` | Sample Screener.in CSV download |
| **Watchlists** | `GET / POST /api/watchlists` | List / create watchlists |
| | `DELETE /api/watchlists/{id}` | Delete watchlist |
| | `POST /api/watchlists/{id}/items` | Add/update stock with notes & target price |
| | `DELETE /api/watchlists/{id}/items/{symbol}` | Remove stock from watchlist |
| **AI Research** | `POST /api/stocks/{symbol}/ai-research` | Generate qualitative memo (or return prompt in `none` mode) |
| | `GET /api/ai-research` | Recent AI memos across all stocks |
| **Settings** | `GET /api/settings` | Pillar weights + masked AI provider config |
| | `PUT /api/settings/weights` | Update weights (auto-normalized to 100%) and **re-score all stocks** |
| | `PUT /api/settings/ai` | Update AI provider/model/keys (encrypted at rest; masked `••••` preserves existing) |
| **Scheduler & Hook** | `GET /api/scheduler/status` | IST clock, market status, today's slots, next run, masked config & recent logs |
| | `PUT /api/scheduler/config` | Configure 3× intraday times, daily time, holidays, target & optional hook token |
| | `POST /api/scheduler/run` | On-demand refresh hook (optional `X-Hook-Token` header) |
| **Auth, Privacy & PWA** | `GET /api/auth/status` | Check whether login auth is enabled & current session state |
| | `POST /api/auth/login` / `logout` | Sign in (rate-limited, signed `HttpOnly` cookie + Bearer token) / sign out |
| | `POST /api/privacy/delete-data` | In-app data deletion (`{"confirm": "DELETE"}`) for Play Store compliance |
| | `GET /privacy` | Public Privacy Policy HTML page |
| | `GET /manifest.json`, `/sw.js`, `/offline.html` | Root-scoped PWA manifest, service worker & offline fallback |

---

## 9. Agent & Developer Conventions (Important Gotchas)

1. **Financial vs. Non-Financial Equities**:
   - Always check `is_financial_sector(sector, industry)` (`app/config.py`).
   - Do **not** store or score `roce`, `opm`, or `opm_3y_avg` for Banks/NBFCs/Insurance. Their Profitability pillar uses `ROE`, `ROA`, and `NPM`; Valuation uses `P/B`, `P/E`, and `PEG`.
2. **Dividend Yield Accuracy (`yfinance` quirk)**:
   - Newer `yfinance` returns `info["dividendYield"]` directly as a percentage (e.g. `0.07` = `0.07%`, **not** `7%`). Always compute `(dividendRate / cmp) * 100` first when both are available, and only fall back to `dividendYield` directly without multiplying by `100`.
3. **Stock Splits vs. Bonus Issues in India**:
   - Yahoo Finance lumps both bonus shares and stock splits into `ticker.splits`. Always prefer official **NSE Corporate Actions API** (`corporate_actions.py`) for exact classification (`Bonus 1:1`, `Stock Split`, `Demerger`, `Rights Issue`, `Buyback`), and label unmatched historical `yfinance` rows honestly as `Bonus (yf)` or `Split / Bonus (yf)`.
4. **Cross-Timeframe Technical Consistency**:
   - When computing `Daily` / `Monthly` / `Yearly` trend badges and `3Y`/`5Y` returns in `technicals.py`, always source from **2Y daily** + **10Y monthly** histories — never reuse a shorter 3Y display slice for yearly metrics.
5. **Non-Destructive Data Merging**:
   - Always call `upsert_stock(data, preserve_existing_non_null=True)` so `yfinance` refreshes never wipe Screener.in-only fields (`promoter_pledge`, `bse_code`, etc.), and Screener.in uploads never wipe `yfinance` chart/statement history.
6. **Safe SQLite Migrations**:
   - Add new columns to both the `CREATE TABLE` DDL **and** the `PRAGMA table_info(stocks)` migration dict inside `init_db()` (`app/db.py`) so existing user databases upgrade cleanly with zero data loss.
7. **Frontend Standards**:
   - Keep charts **100% offline SVG** (no external CDN scripts).
   - Escape all dynamic strings with `esc()` before inserting into HTML.
   - Always show `freshnessMeta()` timestamps (IST) when displaying cached or analyzed data.
8. **Security, Privacy & Play Store Compliance**:
   - Store secrets encrypted via `encrypt_secret()` / `decrypt_secret()` (`app/security.py`); never embed API keys or hook tokens inside `mobile/`.
   - Always sanitize uploaded filenames via `sanitize_upload_filename()` and enforce `MAX_UPLOAD_BYTES` (10 MB).
   - Set `APP_ENV=production`, `APP_AUTH_PASS`, `APP_SESSION_SECRET`, and `APP_ENCRYPTION_KEY` before remote/mobile hosting; serve strictly over HTTPS (`cleartextTrafficPermitted="false"`).
   - Keep AI research prompt wording analytical/educational (no direct Buy/Sell directives) and link to `/privacy` + in-app data deletion.
9. **Git & Secrets Hygiene**:
   - Never commit `.env`, `data/`, `*.db`, `*.log`, `*.jks`, `*.keystore`, `key.properties`, `data/.fernet.key`, `data/.session.key`, or uploaded files (enforced by `.gitignore`).
   - Restart Uvicorn after editing `.py` files, and verify with both API smoke checks and browser console checks (desktop + mobile viewport) before pushing.
