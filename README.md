# India Equity Compounder

Local web platform to analyze Indian NSE/BSE stocks and uncover fundamentally strong, high-growth long-term compounders.

## Key Features
- **Nifty 500 Scanner (default)** + Starter 30, Nifty 50, Nifty 100, Nifty 200, Midcap 150, Smallcap 250, and custom NSE/BSE symbol lists.
- **Sector-Aware 5-Pillar Scoring Engine (0–100)** with customizable weights:
  - **Growth (30%)**: Revenue & Profit 3Y/5Y CAGRs, YoY acceleration, quarterly momentum, FCF growth
  - **Profitability & Moat (25%)**: ROCE, ROE, OPM, margin expansion (adapted to ROE + ROA for Banks/NBFCs)
  - **Financial Health (20%)**: Debt/Equity, Interest Coverage, Current Ratio, CFO/PAT cash conversion, Promoter Holding & Pledge
  - **Valuation (15%)**: P/E, PEG, EV/EBITDA, FCF Yield, P/S (adapted to P/B + P/E for Financials)
  - **Timing / Structure (10%)**: Distance from 52W High, 50/200-DMA trend, 1Y return, dividend yield
- **Automatic Thesis Tags & Red Flags**: Flags `High Compounder`, `GARP Pick`, `Cash Machine`, `Debt-Free`, `Pullback Opportunity`, plus risks like high pledge, weak cash conversion, stretched valuation, and low data coverage.
- **Screener.in CSV / Excel Importer**: Supports both Screener.in **query/screen table exports** (`.csv`/`.xlsx`) and **single-company "Export to Excel"** workbooks (`Data Sheet`). Merges cleanly with `yfinance` data and optionally triggers live enrichment.
- **Hybrid AI Qualitative Research (Optional)**: Plug in **Gemini**, **OpenAI** (or compatible), **Anthropic**, or local **Ollama** — or use the built-in structured institutional research prompt with zero API keys required.
- **Personal Thesis Notes & Watchlists**: Track `High Conviction`, `Buy on Dip`, or custom watchlists with target prices and a 6-point qualitative checklist.
- **Local SQLite Persistence**: All fetched data, scores, uploads, watchlists, AI memos, and notes persist in `data/equity_lab.db`.

## Quick Start

```powershell
# Activate / use Python 3.12
python -m pip install -r requirements.txt
python run.py
```

The dashboard opens automatically at `http://127.0.0.1:8000`.

## Disclaimer
For research and educational purposes only. This software is not SEBI-registered investment advice. Always verify financials against official NSE/BSE filings, annual reports, and earnings concalls before investing.
