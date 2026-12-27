from __future__ import annotations

import json
import re
from typing import Any

import httpx

from app.db import get_ai_settings, save_ai_research


def build_research_prompt(stock: dict[str, Any]) -> str:
    """Build a crisp, Indian-market-focused institutional qualitative research prompt."""
    def fmt(v: Any, suffix: str = "") -> str:
        return f"{v}{suffix}" if v is not None else "N/A"

    tags = ", ".join(stock.get("thesis_tags") or []) or "None"
    flags = ", ".join(stock.get("red_flags") or []) or "None"
    fin_rows = (stock.get("annual_financials") or [])[-5:]
    fin_table = ""
    if fin_rows:
        lines = ["Year | Rev(Cr) | PAT(Cr) | CFO(Cr) | OPM% | ROE%"]
        for r in fin_rows:
            lines.append(
                f"{r.get('year')} | {fmt(r.get('revenue_cr'))} | {fmt(r.get('net_profit_cr'))} | "
                f"{fmt(r.get('cfo_cr'))} | {fmt(r.get('opm'))} | {fmt(r.get('roe'))}"
            )
        fin_table = "\n".join(lines)

    return f"""You are a senior Indian equity research analyst focused on finding long-term (5-10 year) wealth compounders listed on NSE/BSE.

Analyze **{stock.get('name')} ({stock.get('symbol')})** — Sector: {stock.get('sector') or 'Unknown'} | Industry: {stock.get('industry') or 'Unknown'}.

### Quantitative Snapshot
- Composite Fundamental Score: **{fmt(stock.get('total_score'))}/100 (Grade {stock.get('grade') or 'N/A'})**
  - Growth: {fmt(stock.get('growth_score'))} | Profitability/Moat: {fmt(stock.get('profitability_score'))} | Health: {fmt(stock.get('health_score'))} | Valuation: {fmt(stock.get('valuation_score'))} ({stock.get('valuation_zone')}) | Timing: {fmt(stock.get('momentum_score'))}
- CMP: ₹{fmt(stock.get('cmp'))} | Market Cap: ₹{fmt(stock.get('market_cap_cr'))} Cr | 52W High: ₹{fmt(stock.get('week_52_high'))} ({fmt(stock.get('pct_from_52w_high'), '%')})
- Valuation: P/E {fmt(stock.get('pe'))} | Forward P/E {fmt(stock.get('forward_pe'))} | PEG {fmt(stock.get('peg'))} | P/B {fmt(stock.get('pb'))} | EV/EBITDA {fmt(stock.get('ev_ebitda'))} | Div Yield {fmt(stock.get('dividend_yield'), '%')}
- Growth: 3Y Rev CAGR {fmt(stock.get('revenue_cagr_3y'), '%')} | 3Y Profit CAGR {fmt(stock.get('profit_cagr_3y'), '%')} | YoY Rev {fmt(stock.get('revenue_growth_yoy'), '%')} | YoY Profit {fmt(stock.get('profit_growth_yoy'), '%')}
- Profitability: ROE {fmt(stock.get('roe'), '%')} | ROCE {fmt(stock.get('roce'), '%')} | OPM {fmt(stock.get('opm'), '%')} (3Y avg {fmt(stock.get('opm_3y_avg'), '%')}) | NPM {fmt(stock.get('npm'), '%')}
- Balance Sheet & Governance: D/E {fmt(stock.get('debt_to_equity'))} | Interest Cov {fmt(stock.get('interest_coverage'), 'x')} | CFO/PAT (3Y) {fmt(stock.get('cfo_to_pat_3y') or stock.get('cfo_to_pat'), 'x')} | Promoter Holding {fmt(stock.get('promoter_holding'), '%')} | Pledge {fmt(stock.get('promoter_pledge'), '%')}
- Auto Tags: {tags}
- Auto Red Flags: {flags}

### Multi-Year Financials (INR Cr)
{fin_table or 'No multi-year statement table available.'}

### Business Description
{(stock.get('summary') or 'Not available.')[:900]}

---
Please write a structured, brutally honest, educational long-term fundamental research memo covering:
1. **Qualitative Assessment Summary**: Start with one line: `ASSESSMENT: [Strong Fundamentals / Favorable / Neutral / Caution] | CONVICTION: [High / Medium / Low]` and a 2-sentence factual summary. *(Do NOT issue direct Buy/Sell financial advice.)*
2. **Economic Moat & Competitive Advantage** (Rate 1-5): Brand, switching costs, distribution, cost leadership, regulatory edge in India.
3. **Growth Runway (Next 5-10 Years)** (Rate 1-5): TAM expansion, market share gains, capex/expansion, India structural tailwinds (formalization, PLI, capex, financialization, consumption).
4. **Management, Governance & Capital Allocation** (Rate 1-5): Promoter track record, related-party risks, dilution, ROCE discipline, cash conversion.
5. **Key Risks & Bear Case** (Risk Severity 1-5, where 5 = highest risk): Disruption, cyclicality, customer concentration, regulation, margin compression.
6. **Valuation Context & Scenarios**: Bull / Base / Bear fundamental scenario framing (historical multiples & key drivers to monitor).
7. **Key Things to Verify in Latest Annual Report / Concall**: 4 specific questions an analyst should verify from official filings.

End your response with a single JSON block fenced as ```json containing:
{{"verdict": "Favorable", "conviction": "High", "moat_rating": 4, "management_rating": 4, "growth_runway_rating": 4, "risk_rating": 2}}

Note: Educational research summary only — not investment advice. Do not fabricate recent quarterly numbers not provided above; distinguish clearly between facts from the snapshot and general business knowledge.
"""


def _extract_metadata(text: str) -> dict[str, Any]:
    meta: dict[str, Any] = {
        "verdict": None,
        "conviction": None,
        "moat_rating": None,
        "management_rating": None,
        "growth_runway_rating": None,
        "risk_rating": None,
    }
    json_blocks = re.findall(r"```json\s*(\{.*?\})\s*```", text, flags=re.S | re.I)
    if json_blocks:
        try:
            parsed = json.loads(json_blocks[-1])
            for k in meta:
                if k in parsed:
                    meta[k] = parsed[k]
        except Exception:
            pass
    if not meta["verdict"]:
        m = re.search(r"(?:ASSESSMENT|VERDICT):\s*([^|\n]+)", text, flags=re.I)
        if m:
            meta["verdict"] = m.group(1).strip().strip("*[]")
    if not meta["conviction"]:
        m = re.search(r"CONVICTION:\s*([^\n|*]+)", text, flags=re.I)
        if m:
            meta["conviction"] = m.group(1).strip().strip("*[]")
    return meta


async def run_ai_research(stock: dict[str, Any], custom_provider: str | None = None) -> dict[str, Any]:
    cfg = get_ai_settings()
    provider = (custom_provider or cfg.get("provider") or "none").lower().strip()
    prompt = build_research_prompt(stock)

    if provider == "none":
        return {
            "mode": "prompt_only",
            "provider": "none",
            "model": "manual",
            "prompt": prompt,
            "message": "No AI provider configured yet. Configure Gemini, OpenAI, Anthropic, or Ollama in Settings — or copy this prompt to run anywhere.",
        }

    content = ""
    model_used = ""

    async with httpx.AsyncClient(timeout=90.0) as client:
        if provider == "gemini":
            api_key = (cfg.get("gemini_api_key") or "").strip()
            if not api_key:
                raise ValueError("Gemini API key is missing. Add it in Settings → AI Research.")
            model_used = (cfg.get("gemini_model") or "gemini-2.5-flash").strip()
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_used}:generateContent?key={api_key}"
            resp = await client.post(url, json={"contents": [{"parts": [{"text": prompt}]}]})
            if resp.status_code != 200:
                raise RuntimeError(f"Gemini API error ({resp.status_code}): {resp.text[:400]}")
            data = resp.json()
            candidates = data.get("candidates") or []
            if not candidates:
                raise RuntimeError("Gemini returned no candidates.")
            parts = candidates[0].get("content", {}).get("parts", [])
            content = "\n".join(p.get("text", "") for p in parts).strip()

        elif provider == "openai":
            api_key = (cfg.get("openai_api_key") or "").strip()
            if not api_key:
                raise ValueError("OpenAI API key is missing. Add it in Settings → AI Research.")
            model_used = (cfg.get("openai_model") or "gpt-4o-mini").strip()
            base_url = (cfg.get("openai_base_url") or "https://api.openai.com/v1").rstrip("/")
            resp = await client.post(
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json={
                    "model": model_used,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.3,
                },
            )
            if resp.status_code != 200:
                raise RuntimeError(f"OpenAI API error ({resp.status_code}): {resp.text[:400]}")
            data = resp.json()
            content = data["choices"][0]["message"]["content"].strip()

        elif provider == "anthropic":
            api_key = (cfg.get("anthropic_api_key") or "").strip()
            if not api_key:
                raise ValueError("Anthropic API key is missing. Add it in Settings → AI Research.")
            model_used = (cfg.get("anthropic_model") or "claude-3-5-sonnet-20241022").strip()
            resp = await client.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": api_key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json={
                    "model": model_used,
                    "max_tokens": 2000,
                    "messages": [{"role": "user", "content": prompt}],
                },
            )
            if resp.status_code != 200:
                raise RuntimeError(f"Anthropic API error ({resp.status_code}): {resp.text[:400]}")
            data = resp.json()
            content = "\n".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text").strip()

        elif provider == "ollama":
            base_url = (cfg.get("ollama_base_url") or "http://localhost:11434").rstrip("/")
            model_used = (cfg.get("ollama_model") or "llama3.1").strip()
            resp = await client.post(
                f"{base_url}/api/generate",
                json={"model": model_used, "prompt": prompt, "stream": False},
            )
            if resp.status_code != 200:
                raise RuntimeError(f"Ollama error ({resp.status_code}): {resp.text[:400]}")
            data = resp.json()
            content = (data.get("response") or "").strip()

        else:
            raise ValueError(f"Unsupported AI provider: {provider}")

    if not content:
        raise RuntimeError("AI provider returned an empty response.")

    meta = _extract_metadata(content)
    # Strip trailing raw JSON metadata block from displayed markdown
    clean_md = re.sub(r"\n?```json\s*\{[^`]*\"verdict\"[^`]*\}\s*```\s*$", "", content, flags=re.S | re.I).strip()

    record = {
        "symbol": stock["symbol"],
        "provider": provider,
        "model": model_used,
        "verdict": meta.get("verdict"),
        "conviction": meta.get("conviction"),
        "moat_rating": meta.get("moat_rating"),
        "management_rating": meta.get("management_rating"),
        "growth_runway_rating": meta.get("growth_runway_rating"),
        "risk_rating": meta.get("risk_rating"),
        "content_markdown": clean_md,
        "prompt_used": prompt,
    }
    row_id = save_ai_research(record)
    record["id"] = row_id
    record["mode"] = "generated"
    return record
