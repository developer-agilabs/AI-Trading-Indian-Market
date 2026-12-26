# India Equity Compounder — Run, Debug & Logs Guide

Practical reference for running, monitoring, debugging, and maintaining the **India Equity Compounder** application on Windows (PowerShell).

---

## 1. Quick Start (Running the App)

### Option A: One-Click Launcher (Easiest)
Double-click [`start.bat`](start.bat) in File Explorer, or run from PowerShell:
```powershell
cd d:\Gemini-Projects\AI-Trading-Indian-Market
.\start.bat
```
This automatically uses Python 3.12 installed at `%LOCALAPPDATA%\Programs\Python\Python312\python.exe`, starts the server at **http://127.0.0.1:8000**, and opens your browser.

### Option B: Standard Python Launch
```powershell
cd d:\Gemini-Projects\AI-Trading-Indian-Market
$py = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
& $py run.py
```
*(If Python is already on your `PATH`, you can simply run `python run.py`.)*

### Option C: Run Directly with Uvicorn (Recommended for Debugging / Dev)
```powershell
cd d:\Gemini-Projects\AI-Trading-Indian-Market
$py = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"

# Standard mode with verbose debug logs
& $py -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --log-level debug

# Development auto-reload (restarts automatically when you edit .py files)
& $py -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload --log-level info
```

### Option D: Change Host or Port
Create a `.env` file (copy from `.env.example`) and edit:
```env
APP_HOST=127.0.0.1
APP_PORT=8050
```
Or pass flags directly to Uvicorn:
```powershell
& $py -m uvicorn app.main:app --host 127.0.0.1 --port 8050
```

### Stopping the Server
- If running in a terminal window: press **`Ctrl + C`**.
- If running in the background or orphaned on port `8000`:
```powershell
# Find the process using port 8000
Get-NetTCPConnection -LocalPort 8000 -ErrorAction SilentlyContinue | Select-Object LocalAddress, LocalPort, State, OwningProcess

# Stop it (replace <PID> with the OwningProcess number above)
Stop-Process -Id <PID> -Force
```

---

## 2. Observing Logs

### Server & HTTP Access Logs
By default, Uvicorn streams HTTP request logs (`GET /api/stocks ... 200 OK`), startup/shutdown messages, and uncaught Python tracebacks directly to the terminal where it is running.

### Save Logs to a File While Viewing Them Live
```powershell
cd d:\Gemini-Projects\AI-Trading-Indian-Market
New-Item -ItemType Directory -Force -Path data\logs | Out-Null
$py = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
$logFile = "data\logs\server_$(Get-Date -Format 'yyyyMMdd_HHmmss').log"

& $py -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --log-level debug 2>&1 | Tee-Object -FilePath $logFile
```
To watch that log file in a **second** PowerShell window:
```powershell
Get-Content "d:\Gemini-Projects\AI-Trading-Indian-Market\data\logs\server_*.log" -Tail 50 -Wait
```

### Enable Verbose Application-Level Logs (`yfinance`, `universe`, `scanner`)
`app/universe.py`, `app/fetchers/yfinance_fetcher.py`, and `app/scanner.py` use Python's standard `logging` module. To print `DEBUG` messages from those modules too, run:
```powershell
$py = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
& $py -c "import logging, uvicorn; logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(name)s: %(message)s'); uvicorn.run('app.main:app', host='127.0.0.1', port=8000, log_level='debug')"
```

### Live Background Scan Logs & Errors (API)
While (or right after) a Nifty 500 or custom symbol scan runs, inspect progress and per-symbol error messages:
```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/scan/status | ConvertTo-Json -Depth 4
```
Key fields returned:
- `running`: `true` / `false`
- `universe`, `completed`, `total`, `progress_pct`
- `succeeded`, `failed`, `current_symbol`
- `errors`: last 15 symbol-level error messages (e.g., `XYZ: No data returned`)

### Browser Frontend Logs
Open DevTools in your browser (`F12` or `Ctrl + Shift + I`):
- **Console** tab: JavaScript errors or failed UI calls.
- **Network** tab: Inspect exact status codes, request payloads, and JSON responses from `/api/*`.

---

## 3. Interactive API Docs & Health Checks

FastAPI exposes automatic interactive API docs where you can test every endpoint directly in your browser:

- **Swagger UI**: http://127.0.0.1:8000/docs
- **ReDoc**: http://127.0.0.1:8000/redoc
- **Health Check**: http://127.0.0.1:8000/api/health

Quick PowerShell smoke checks:
```powershell
# Health check
Invoke-RestMethod http://127.0.0.1:8000/api/health

# Overview stats
Invoke-RestMethod http://127.0.0.1:8000/api/overview | Select-Object total_stocks, strong_picks, garp_picks, avg_score, ai_provider

# Inspect a single stock JSON
Invoke-RestMethod http://127.0.0.1:8000/api/stocks/POLYCAB | Select-Object symbol, name, cmp, total_score, grade, data_coverage, red_flags

# Recent Screener.in upload logs
Invoke-RestMethod http://127.0.0.1:8000/api/upload/logs | ConvertTo-Json -Depth 4
```

---

## 4. Debugging Core Components Directly

Run these snippets from `d:\Gemini-Projects\AI-Trading-Indian-Market` to isolate problems without starting the web server.

### Test NSE Nifty 500 Universe Fetching
```powershell
$py = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
& $py -c "from app.universe import fetch_universe; u = fetch_universe('nifty500', force_refresh=True); print('Count:', len(u), 'Sample:', u[:5])"
```
*(Cached lists live in `data/cache/*.json` and refresh every 3 days.)*

### Test Single-Stock `yfinance` Fetch & Scoring
Replace `POLYCAB` with any NSE symbol:
```powershell
$py = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
& $py -c "
import json
from app.fetchers.yfinance_fetcher import fetch_stock_yfinance
from app.scoring import score_stock
rec = fetch_stock_yfinance('POLYCAB')
print('Fetched:', bool(rec))
if rec:
    print('CMP:', rec['cmp'], 'PE:', rec['pe'], 'ROE:', rec['roe'], 'ROCE:', rec['roce'], '3Y PAT:', rec['profit_cagr_3y'])
    sc = score_stock(rec)
    print('Score:', sc['total_score'], sc['grade'], 'Coverage:', sc['data_coverage'])
    print('Tags:', json.loads(sc['thesis_tags_json']))
    print('Flags:', json.loads(sc['red_flags_json']))
"
```

### Test Screener.in CSV / Excel Parsing
```powershell
$py = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
& $py -c "
from pathlib import Path
from app.fetchers.screener_importer import parse_screener_file
p = Path(r'C:\path\to\your_screener_export.csv')
fmt, rows, meta = parse_screener_file(p.read_bytes(), p.name)
print('Format:', fmt)
print('Rows parsed:', len(rows))
print('Mapped columns:', meta.get('columns_mapped'))
if rows: print('First row:', rows[0])
"
```

### Test Re-Scoring All Stocks in DB
```powershell
$py = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
& $py -c "from app.db import init_db; from app.scanner import rescore_all_stocks; init_db(); print('Rescored:', rescore_all_stocks())"
```

### Test AI Provider Configuration
Check current AI settings (keys are masked):
```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/settings | ConvertTo-Json -Depth 4
```
Run a research request for a stock and inspect error details if any:
```powershell
try {
  Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/stocks/POLYCAB/ai-research -ContentType "application/json" -Body "{}"
} catch {
  $_.Exception.Response | Format-List StatusCode
  $_.ErrorDetails.Message
}
```

---

## 5. Inspecting & Managing the SQLite Database

All persistent data lives in a single file: **`data\equity_lab.db`**.

Tables:
- `stocks` — fundamentals, historical financials JSON, 1Y price history JSON, scores, tags, red flags
- `watchlists` & `watchlist_items` — your saved watchlists, target prices, notes
- `ai_research` — generated AI qualitative memos & ratings
- `user_notes` — your personal thesis, risks, and 6-point checklist
- `settings` — custom pillar weights & AI provider configuration
- `import_logs` — history of Screener.in uploads and mapped columns
- `scan_history` — history of universe scans and succeeded/failed counts

### Quick DB Summary
```powershell
$py = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
& $py -c "
import sqlite3
con = sqlite3.connect(r'data\equity_lab.db')
for t in ['stocks','watchlists','watchlist_items','ai_research','user_notes','import_logs','scan_history']:
    cnt = con.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]
    print(f'{t:18s}: {cnt}')
"
```

### View Recent Scan History
```powershell
$py = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
& $py -c "
import sqlite3
con = sqlite3.connect(r'data\equity_lab.db')
for row in con.execute('SELECT id, universe, total_symbols, succeeded, failed, status, started_at, finished_at FROM scan_history ORDER BY id DESC LIMIT 10'):
    print(row)
"
```

### View Last 10 Stocks Ordered by Score
```powershell
$py = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
& $py -c "
import sqlite3
con = sqlite3.connect(r'data\equity_lab.db')
for row in con.execute('SELECT symbol, total_score, grade, pe, roe, data_coverage, source, updated_at FROM stocks ORDER BY total_score DESC LIMIT 10'):
    print(row)
"
```

### Backup the Database
```powershell
Copy-Item "data\equity_lab.db" "data\equity_lab_backup_$(Get-Date -Format 'yyyyMMdd_HHmm').db"
```

### Full Reset (Start Fresh)
Stop the server first, then delete the DB file (it will be recreated automatically on next launch):
```powershell
Remove-Item "data\equity_lab.db", "data\equity_lab.db-wal", "data\equity_lab.db-shm" -ErrorAction SilentlyContinue
```
*(Optional: clear cached NSE lists in `data\cache\` and uploaded files in `data\uploads\` if you want a completely clean slate.)*

---

## 6. Configuration & File Map

### Environment Variables (`.env`)
Copy [`.env.example`](.env.example) to `.env` if you want to configure defaults via file instead of the Settings UI:
```powershell
Copy-Item .env.example .env
```
| Variable | Default | Purpose |
|---|---|---|
| `APP_HOST` | `127.0.0.1` | Bind host |
| `APP_PORT` | `8000` | Web dashboard port |
| `SCAN_MAX_WORKERS` | `4` | Parallel worker threads during scans |
| `SCAN_REQUEST_DELAY_SEC` | `0.25` | Delay between `yfinance` calls (raise to `0.5–1.0` if rate-limited) |
| `AI_PROVIDER` | `none` | `none`, `gemini`, `openai`, `anthropic`, `ollama` |

### Key Project Files
```
AI-Trading-Indian-Market/
├── start.bat                        # Windows one-click launcher
├── run.py                           # Starts Uvicorn & opens browser
├── requirements.txt                 # Python dependencies
├── .env.example                     # Optional env configuration template
├── app/
│   ├── main.py                      # FastAPI REST endpoints & static serving
│   ├── config.py                    # Paths, defaults, sector detection
│   ├── db.py                        # SQLite schema & queries
│   ├── scoring.py                   # 5-pillar sector-aware scoring engine
│   ├── universe.py                  # NSE index CSV fetcher + cache/fallback
│   ├── scanner.py                   # Background threaded scan manager
│   ├── ai_research.py               # Optional LLM research memo generator
│   ├── fetchers/
│   │   ├── yfinance_fetcher.py      # Yahoo Finance (.NS/.BO) data & statements
│   │   └── screener_importer.py     # Screener.in CSV & Excel parser
│   └── static/
│       ├── index.html               # Dashboard UI shell
│       ├── styles.css               # Dark/light theme styles
│       └── app.js                   # Client logic & offline SVG charts
└── data/                            # Created at runtime
    ├── equity_lab.db                # SQLite database
    ├── cache/                       # Cached NSE constituent lists
    └── uploads/                     # Saved copies of uploaded Screener files
```

---

## 7. Common Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `'python' is not recognized` | Python 3.12 isn't on shell `PATH` | Use `.\start.bat` or `$env:LOCALAPPDATA\Programs\Python\Python312\python.exe` |
| `WinError 10048: address already in use` | Server is already running on port `8000` | Find & stop PID (Section 1) or run on `--port 8050` |
| `yfinance` scan has many `failed` symbols | Yahoo Finance rate-limiting / temporary hiccup | Set `SCAN_MAX_WORKERS=2` and `SCAN_REQUEST_DELAY_SEC=0.75` in `.env`, restart, and re-scan |
| A symbol shows `No data returned` | Ticker renamed/delisted on NSE or only on BSE | Refresh individually or upload via Screener.in CSV (`BSE Code` / `NSE Code`) |
| Screener.in upload says `Could not detect stock identifier column` | Custom header names | Compare your CSV headers against the sample at `http://127.0.0.1:8000/api/upload/template` |
| Changes to `app.js` / `styles.css` don't show up | Browser cache | Hard refresh with **`Ctrl + F5`** |
| NSE Nifty 500 fetch falls back to ~99 stocks | NSE blocked the request or offline | Wait/retry later with `force_refresh=True` (Section 4) |
| AI memo button says `API key is missing` | Provider selected without key | Go to **Settings → Optional AI Provider**, paste key, click **Save AI Settings** |
| Low `Data Coverage %` on a stock | Missing fields in Yahoo Finance | Upload Screener.in export for that stock — values merge automatically and re-score |

### Reinstall / Verify Dependencies
```powershell
$py = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
& $py -m pip install -r requirements.txt --upgrade
```

### Check `yfinance` Version (Useful if Yahoo Changes Endpoints)
```powershell
$py = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
& $py -c "import yfinance; print(yfinance.__version__)"
```
If Yahoo Finance ever breaks fetching, upgrading `yfinance` (`& $py -m pip install -U yfinance`) usually fixes it immediately.
