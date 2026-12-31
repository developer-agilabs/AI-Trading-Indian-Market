(() => {
  "use strict";

  const state = {
    view: "overview",
    sortBy: "total_score",
    sortDir: "desc",
    stocks: [],
    watchlists: [],
    sectors: [],
    currentStock: null,
    scanPollTimer: null,
    wasScanning: false,
    weights: { growth: 30, profitability: 25, health: 20, valuation: 15, momentum: 10 },
    defaultWeights: { growth: 30, profitability: 25, health: 20, valuation: 15, momentum: 10 },
    aiConfigured: false,
    aiProvider: "none",
    chartTf: "daily",
    chartMode: "candles",
    chartOverlays: { sma50: true, sma200: true, ema20: false, bb: false },
    chartData: null,
  };

  function parseUtcDate(iso) {
    if (!iso) return null;
    const s = String(iso);
    const d = new Date(s.endsWith("Z") || /[+-]\d{2}:\d{2}$/.test(s) ? s : s + "Z");
    return Number.isNaN(d.getTime()) ? null : d;
  }

  function freshnessMeta(iso) {
    const d = parseUtcDate(iso);
    if (!d) return { cls: "fresh-stale", text: "Never", full: "No timestamp recorded" };
    const diffSec = Math.max(0, Math.floor((Date.now() - d.getTime()) / 1000));
    let text;
    if (diffSec < 60) text = "Just now";
    else if (diffSec < 3600) text = `${Math.floor(diffSec / 60)}m ago`;
    else if (diffSec < 86400) text = `${Math.floor(diffSec / 3600)}h ago`;
    else text = `${Math.floor(diffSec / 86400)}d ago`;
    const hours = diffSec / 3600;
    const cls = hours <= 24 ? "fresh-fresh" : (hours <= 168 ? "fresh-aging" : "fresh-stale");
    const full = d.toLocaleString("en-IN", { timeZone: "Asia/Kolkata", day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" }) + " IST";
    return { cls, text, full };
  }

  // ---------- Helpers ----------
  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function fmtNum(v, decimals = 1, suffix = "") {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
    return Number(v).toLocaleString("en-IN", { minimumFractionDigits: decimals, maximumFractionDigits: decimals }) + suffix;
  }

  function fmtInr(v, decimals = 0) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
    return "₹" + Number(v).toLocaleString("en-IN", { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
  }

  function fmtMcap(v) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
    const n = Number(v);
    if (n >= 100000) return `${(n / 100000).toFixed(2)}L`;
    return Math.round(n).toLocaleString("en-IN");
  }

  function gradeClass(g) {
    if (g === "A+") return "g-ap";
    if (g === "A") return "g-a";
    if (g === "B+") return "g-bp";
    if (g === "B") return "g-b";
    if (g === "C") return "g-c";
    return "g-d";
  }

  function scoreColor(s) {
    if (s >= 74) return "var(--green)";
    if (s >= 58) return "var(--primary)";
    if (s >= 45) return "var(--amber)";
    return "var(--red)";
  }

  function toast(msg, type = "info") {
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = msg;
    $("#toastContainer").appendChild(el);
    setTimeout(() => { el.style.opacity = "0"; setTimeout(() => el.remove(), 250); }, 3800);
  }

  async function api(url, opts = {}) {
    const resp = await fetch(url, {
      headers: opts.body instanceof FormData ? {} : { "Content-Type": "application/json", ...(opts.headers || {}) },
      ...opts,
    });
    if (!resp.ok) {
      let detail = `HTTP ${resp.status}`;
      try {
        const j = await resp.json();
        detail = j.detail || JSON.stringify(j);
      } catch { /* ignore */ }
      throw new Error(detail);
    }
    return resp.json();
  }

  // Lightweight safe Markdown renderer for AI memos
  function renderMarkdown(md) {
    if (!md) return "";
    const lines = esc(md).split("\n");
    let html = "";
    let inList = false;
    let inCode = false;
    for (let raw of lines) {
      if (raw.trim().startsWith("```")) {
        if (!inCode) { html += "<pre><code>"; inCode = true; }
        else { html += "</code></pre>"; inCode = false; }
        continue;
      }
      if (inCode) { html += raw + "\n"; continue; }
      const t = raw.trim();
      if (!t) {
        if (inList) { html += "</ul>"; inList = false; }
        continue;
      }
      const inline = (s) => s
        .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
        .replace(/\*(.+?)\*/g, "<em>$1</em>")
        .replace(/`([^`]+)`/g, "<code>$1</code>");
      if (/^#{1,4}\s+/.test(t)) {
        if (inList) { html += "</ul>"; inList = false; }
        const txt = t.replace(/^#{1,4}\s+/, "");
        html += `<h3>${inline(txt)}</h3>`;
      } else if (/^[-*•]\s+/.test(t) || /^\d+\.\s+/.test(t)) {
        if (!inList) { html += "<ul>"; inList = true; }
        const txt = t.replace(/^([-*•]|\d+\.)\s+/, "");
        html += `<li>${inline(txt)}</li>`;
      } else if (t === "---") {
        if (inList) { html += "</ul>"; inList = false; }
        html += `<hr class="divider"/>`;
      } else {
        if (inList) { html += "</ul>"; inList = false; }
        html += `<p>${inline(t)}</p>`;
      }
    }
    if (inList) html += "</ul>";
    if (inCode) html += "</code></pre>";
    return html;
  }

  // ---------- Offline SVG Charts ----------
  function svgRadarChart(stock) {
    const labels = [
      { k: "growth_score", name: "Growth" },
      { k: "profitability_score", name: "Profit" },
      { k: "health_score", name: "Health" },
      { k: "valuation_score", name: "Value" },
      { k: "momentum_score", name: "Timing" },
    ];
    const cx = 130, cy = 122, r = 82;
    const n = labels.length;
    const angleAt = (i) => (-Math.PI / 2) + (i * 2 * Math.PI) / n;
    const pt = (i, frac) => [cx + Math.cos(angleAt(i)) * r * frac, cy + Math.sin(angleAt(i)) * r * frac];

    let rings = "";
    for (const frac of [0.25, 0.5, 0.75, 1]) {
      const pts = labels.map((_, i) => pt(i, frac).map((v) => v.toFixed(1)).join(",")).join(" ");
      rings += `<polygon points="${pts}" fill="none" stroke="var(--border-strong)" stroke-width="1"/>`;
    }
    let axes = "", lbls = "";
    labels.forEach((l, i) => {
      const [x, y] = pt(i, 1);
      const [lx, ly] = pt(i, 1.24);
      const val = Number(stock[l.k] ?? 50);
      axes += `<line x1="${cx}" y1="${cy}" x2="${x.toFixed(1)}" y2="${y.toFixed(1)}" stroke="var(--border)" stroke-width="1"/>`;
      lbls += `<text x="${lx.toFixed(1)}" y="${ly.toFixed(1)}" text-anchor="middle" dominant-baseline="middle" fill="var(--text-muted)" font-size="11" font-weight="600">${l.name} ${Math.round(val)}</text>`;
    });
    const dataPts = labels.map((l, i) => {
      const frac = Math.max(0.06, Math.min(1, Number(stock[l.k] ?? 50) / 100));
      return pt(i, frac).map((v) => v.toFixed(1)).join(",");
    }).join(" ");
    const dots = labels.map((l, i) => {
      const frac = Math.max(0.06, Math.min(1, Number(stock[l.k] ?? 50) / 100));
      const [dx, dy] = pt(i, frac);
      return `<circle cx="${dx.toFixed(1)}" cy="${dy.toFixed(1)}" r="3.5" fill="var(--green)" stroke="var(--bg-elev)" stroke-width="1.5"/>`;
    }).join("");

    return `<svg viewBox="0 0 260 245" width="100%" height="230">
      ${rings}${axes}
      <polygon points="${dataPts}" fill="rgba(16,185,129,0.22)" stroke="var(--green)" stroke-width="2"/>
      ${dots}${lbls}
    </svg>`;
  }

  function svgPriceChart(stock) {
    const hist = stock.price_history || [];
    if (hist.length < 2) {
      return `<div class="muted" style="padding:40px 0;text-align:center;">No 1Y price history available. Click <strong>↻ Refresh</strong> to pull live chart data.</div>`;
    }
    const W = 500, H = 200, padL = 52, padR = 12, padT = 16, padB = 26;
    const vals = hist.map((p) => p.close);
    if (stock.dma_50) vals.push(stock.dma_50);
    if (stock.dma_200) vals.push(stock.dma_200);
    const minV = Math.min(...vals) * 0.97;
    const maxV = Math.max(...vals) * 1.03;
    const xOf = (i) => padL + (i / (hist.length - 1)) * (W - padL - padR);
    const yOf = (v) => padT + (1 - (v - minV) / (maxV - minV || 1)) * (H - padT - padB);

    const linePts = hist.map((p, i) => `${xOf(i).toFixed(1)},${yOf(p.close).toFixed(1)}`).join(" ");
    const areaPts = `${padL},${H - padB} ${linePts} ${W - padR},${H - padB}`;
    const up = hist[hist.length - 1].close >= hist[0].close;
    const col = up ? "var(--green)" : "var(--red)";
    const fillCol = up ? "rgba(16,185,129,0.14)" : "rgba(239,68,68,0.14)";

    let refLines = "";
    if (stock.dma_50) {
      const y = yOf(stock.dma_50);
      refLines += `<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="var(--amber)" stroke-dasharray="4 4" stroke-width="1.2"/>
        <text x="${W - padR - 2}" y="${y - 4}" text-anchor="end" fill="var(--amber)" font-size="9.5">50 DMA ₹${Math.round(stock.dma_50)}</text>`;
    }
    if (stock.dma_200) {
      const y = yOf(stock.dma_200);
      refLines += `<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="var(--indigo)" stroke-dasharray="4 4" stroke-width="1.2"/>
        <text x="${W - padR - 2}" y="${y + 11}" text-anchor="end" fill="var(--indigo)" font-size="9.5">200 DMA ₹${Math.round(stock.dma_200)}</text>`;
    }

    const yTicks = [minV, (minV + maxV) / 2, maxV].map((v) => {
      const y = yOf(v);
      return `<text x="${padL - 6}" y="${y + 3}" text-anchor="end" fill="var(--text-dim)" font-size="10">₹${Math.round(v)}</text>
        <line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="var(--border)" stroke-width="0.7"/>`;
    }).join("");

    return `<svg viewBox="0 0 ${W} ${H}" width="100%" height="205">
      ${yTicks}
      <polygon points="${areaPts}" fill="${fillCol}"/>
      <polyline points="${linePts}" fill="none" stroke="${col}" stroke-width="2"/>
      ${refLines}
      <text x="${padL}" y="${H - 6}" fill="var(--text-dim)" font-size="10">${esc(hist[0].date)}</text>
      <text x="${W - padR}" y="${H - 6}" text-anchor="end" fill="var(--text-dim)" font-size="10">${esc(hist[hist.length - 1].date)}</text>
    </svg>`;
  }

  function svgFinancialsChart(rows) {
    if (!rows || !rows.length) {
      return `<div class="muted" style="padding:24px 0;text-align:center;">No multi-year statement data available.</div>`;
    }
    const W = 740, H = 220, padL = 58, padR = 16, padT = 24, padB = 28;
    const allVals = [];
    rows.forEach((r) => {
      if (r.revenue_cr != null) allVals.push(r.revenue_cr);
      if (r.net_profit_cr != null) allVals.push(r.net_profit_cr);
      if (r.cfo_cr != null) allVals.push(r.cfo_cr);
    });
    if (!allVals.length) return "";
    const minV = Math.min(0, ...allVals);
    const maxV = Math.max(1, ...allVals) * 1.1;
    const yOf = (v) => padT + (1 - (v - minV) / (maxV - minV || 1)) * (H - padT - padB);
    const yZero = yOf(0);
    const grpW = (W - padL - padR) / rows.length;
    const barW = Math.min(20, (grpW - 14) / 3);

    let bars = "";
    rows.forEach((r, idx) => {
      const gx = padL + idx * grpW + grpW / 2;
      const series = [
        { val: r.revenue_cr, color: "var(--primary)", dx: -barW * 1.55 },
        { val: r.net_profit_cr, color: "var(--green)", dx: -barW * 0.5 },
        { val: r.cfo_cr, color: "var(--amber)", dx: barW * 0.55 },
      ];
      series.forEach((s) => {
        if (s.val === null || s.val === undefined) return;
        const y = yOf(Math.max(0, s.val));
        const h = Math.abs(yOf(s.val) - yZero);
        const top = s.val >= 0 ? y : yZero;
        bars += `<rect x="${(gx + s.dx).toFixed(1)}" y="${top.toFixed(1)}" width="${(barW - 1).toFixed(1)}" height="${Math.max(1, h).toFixed(1)}" rx="2" fill="${s.color}"><title>${r.year}: ₹${s.val} Cr</title></rect>`;
      });
      bars += `<text x="${gx.toFixed(1)}" y="${H - 8}" text-anchor="middle" fill="var(--text-muted)" font-size="11">${esc(r.year)}</text>`;
    });

    const ticks = [minV, maxV / 2, maxV].map((v) => {
      const y = yOf(v);
      return `<text x="${padL - 6}" y="${y + 3}" text-anchor="end" fill="var(--text-dim)" font-size="10">${Math.round(v).toLocaleString("en-IN")}</text>
        <line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="var(--border)" stroke-width="0.7"/>`;
    }).join("");

    return `<div style="display:flex;gap:14px;font-size:11.5px;margin-bottom:4px;">
        <span><span style="color:var(--primary)">■</span> Revenue (Cr)</span>
        <span><span style="color:var(--green)">■</span> Net Profit (Cr)</span>
        <span><span style="color:var(--amber)">■</span> Operating Cash Flow (Cr)</span>
      </div>
      <svg viewBox="0 0 ${W} ${H}" width="100%" height="220">
        ${ticks}
        <line x1="${padL}" y1="${yZero}" x2="${W - padR}" y2="${yZero}" stroke="var(--border-strong)" stroke-width="1"/>
        ${bars}
      </svg>`;
  }

  // ---------- View Navigation ----------
  const VIEW_TITLES = {
    overview: ["Market Overview", "Long-term fundamental compounder discovery"],
    screener: ["Stock Screener", "Filter & rank NSE/BSE equities by fundamentals and valuation"],
    trends: ["Market Trends & Movers", "Top gainers, losers, volume surges, turnover leaders & sector heatmap"],
    watchlists: ["Watchlists", "Track high-conviction ideas and buy-on-dip candidates"],
    "corporate-actions": ["Dividends & Corporate Actions", "Dividend yields, payouts, bonus shares, stock splits, demergers & buybacks (NSE + yfinance)"],
    import: ["Scan & Import", "Scan Nifty 500 via yfinance or upload Screener.in CSV/Excel"],
    "ai-hub": ["AI Research Hub", "Institutional qualitative memos on top compounders"],
    settings: ["Settings", "Customize scoring pillar weights and optional AI provider"],
  };

  window.switchView = function (view) {
    state.view = view;
    $$(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
    $$(".mnav-item").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
    $$(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${view}`));
    const [title, sub] = VIEW_TITLES[view] || ["Dashboard", ""];
    $("#pageTitle").textContent = title;
    $("#pageSubtitle").textContent = sub;

    if (view === "overview") loadOverview();
    if (view === "screener") loadScreener();
    if (view === "trends") loadTrends();
    if (view === "watchlists") loadWatchlists();
    if (view === "corporate-actions") loadCorporateActions();
    if (view === "import") { loadSchedulerStatus(); loadImportLogs(); }
    if (view === "ai-hub") loadAiHub();
    if (view === "settings") loadSettings();
  };

  // ---------- Market Trends & Movers View ----------
  let trState = { tf: "1d", sector: "", cap: "", cat: "overview", pollTimer: null };

  function fmtVol(v) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
    const n = Number(v);
    if (n >= 1e7) return `${(n / 1e7).toFixed(2)} Cr`;
    if (n >= 1e5) return `${(n / 1e5).toFixed(2)} L`;
    if (n >= 1e3) return `${(n / 1e3).toFixed(1)}K`;
    return Math.round(n).toLocaleString("en-IN");
  }

  function renderTrendTable(title, subtitle, rows, mode = "return") {
    const body = (rows || []).length
      ? rows.map((s) => {
          const ret = s.selected_return;
          const retHtml = ret == null ? "—" : `<strong class="${ret >= 0 ? "sig-bull" : "sig-bear"}">${ret >= 0 ? "+" : ""}${Number(ret).toFixed(2)}%</strong>`;
          let thirdCol = "";
          if (mode === "vol_surge") {
            const vr = s.volume_ratio;
            thirdCol = `<td class="num"><strong class="${vr >= 2 ? "sig-bull" : ""}">${vr != null ? `${Number(vr).toFixed(2)}x` : "—"}</strong></td><td class="num muted">${fmtVol(s.day_volume)}</td>`;
          } else if (mode === "high_volume") {
            thirdCol = `<td class="num"><strong>${fmtVol(s.day_volume)}</strong></td><td class="num muted">${s.volume_ratio != null ? `${Number(s.volume_ratio).toFixed(2)}x` : "—"}</td>`;
          } else if (mode === "turnover") {
            thirdCol = `<td class="num"><strong>₹${fmtNum(s.turnover_cr, 1)} Cr</strong></td><td class="num muted">${fmtVol(s.day_volume)}</td>`;
          } else if (mode === "52w") {
            const p52 = s.pct_from_52w_high;
            thirdCol = `<td class="num"><strong class="${p52 >= -5 ? "sig-bull" : "sig-bear"}">${fmtNum(p52, 1, "%")}</strong></td><td class="num muted">${fmtInr(s.week_52_high, 0)}</td>`;
          } else {
            thirdCol = `<td class="num">${s.volume_ratio != null ? `${Number(s.volume_ratio).toFixed(1)}x` : fmtVol(s.day_volume)}</td><td class="num">${s.grade ? `<span class="grade-pill ${gradeClass(s.grade)}">${esc(s.grade)}</span>` : "—"}</td>`;
          }
          return `<tr onclick="openStock('${esc(s.symbol)}')" style="cursor:pointer">
            <td><div class="sym-cell"><span class="sym-code">${esc(s.symbol)}</span><span class="sym-name" style="max-width:140px">${esc(s.sector || "")}</span></div></td>
            <td class="num">${fmtInr(s.cmp, 1)}</td>
            <td class="num">${retHtml}</td>
            ${thirdCol}
          </tr>`;
        }).join("")
      : `<tr><td colspan="5" class="muted" style="text-align:center;padding:22px;">No matching stocks — click <strong>↻ Refresh Live Trends</strong> to pull fresh daily/volume data.</td></tr>`;

    let col4 = "Vol Ratio", col5 = "Grade";
    if (mode === "vol_surge") { col4 = "Vol / 20D"; col5 = "Volume"; }
    else if (mode === "high_volume") { col4 = "Volume"; col5 = "Vol / 20D"; }
    else if (mode === "turnover") { col4 = "Turnover"; col5 = "Volume"; }
    else if (mode === "52w") { col4 = "vs 52W Hi"; col5 = "52W High"; }

    return `<div class="card">
      <div class="card-header">
        <div><h3>${esc(title)}</h3><div class="muted" style="font-size:11.5px">${esc(subtitle)}</div></div>
        <span class="muted" style="font-size:11.5px">${(rows || []).length} stocks</span>
      </div>
      <div class="table-wrap">
        <table class="data-table compact">
          <thead><tr><th>Stock</th><th class="num">CMP</th><th class="num">${esc(trState.tf.toUpperCase())} %</th><th class="num">${col4}</th><th class="num">${col5}</th></tr></thead>
          <tbody>${body}</tbody>
        </table>
      </div>
    </div>`;
  }

  async function loadTrends() {
    try {
      const qs = new URLSearchParams({ timeframe: trState.tf, limit: trState.cat === "overview" ? "10" : "25" });
      if (trState.sector) qs.set("sector", trState.sector);
      if (trState.cap) qs.set("cap_tier", trState.cap);
      const data = await api(`/api/trends?${qs.toString()}`);

      // Populate sector dropdown
      const secSel = $("#trSectorSelect");
      const curSec = trState.sector;
      secSel.innerHTML = `<option value="">All Sectors</option>` + (data.sectors || []).map((s) => `<option value="${esc(s)}">${esc(s)}</option>`).join("");
      secSel.value = curSec;
      $("#trClearSectorBtn").classList.toggle("hidden", !curSec);

      // Freshness pill
      const fp = $("#trFreshness");
      if (data.trends_updated_at) {
        const fm = freshnessMeta(data.trends_updated_at);
        fp.className = `fresh-pill ${fm.cls}`;
        fp.title = `Trends snapshot refreshed: ${fm.full}`;
        fp.innerHTML = `<span class="fresh-dot"></span>Trends ${esc(fm.text)}`;
        fp.classList.remove("hidden");
      } else {
        fp.classList.add("hidden");
      }

      // Breadth KPIs
      const b = data.breadth || {};
      $("#trKpiAD").innerHTML = `<span class="sig-bull">${b.advancers || 0}</span> / <span class="sig-bear">${b.decliners || 0}</span>`;
      $("#trKpiADHint").textContent = `A/D Ratio: ${b.adv_dec_ratio ?? 0} · ${data.total_in_scope} stocks`;
      $("#trKpi200").textContent = `${b.above_200dma || 0}`;
      $("#trKpi50Hint").textContent = `Above 50-DMA: ${b.above_50dma || 0}`;
      $("#trKpi52H").textContent = `${b.near_52w_high || 0}`;
      $("#trKpiVolSurge").textContent = `${b.volume_surges || 0}`;

      const topSec = (data.sector_performance || []).find((x) => x.avg_return !== null);
      if (topSec) {
        $("#trKpiTopSec").textContent = topSec.sector;
        $("#trKpiTopSecHint").innerHTML = `<strong class="${topSec.avg_return >= 0 ? "sig-bull" : "sig-bear"}">${topSec.avg_return >= 0 ? "+" : ""}${topSec.avg_return.toFixed(2)}%</strong> avg (${trState.tf.toUpperCase()})`;
      } else {
        $("#trKpiTopSec").textContent = "—";
        $("#trKpiTopSecHint").textContent = "Refresh trends";
      }

      // Sector heatmap
      $("#trSectorHeat").innerHTML = (data.sector_performance || []).map((sp) => {
        const ret = sp.avg_return;
        const cls = ret == null ? "" : (ret >= 0 ? "heat-up" : "heat-down");
        const active = trState.sector === sp.sector ? "active" : "";
        return `<div class="heat-tile ${cls} ${active}" data-heat-sector="${esc(sp.sector)}">
          <div class="heat-name" title="${esc(sp.sector)}">${esc(sp.sector)}</div>
          <div class="heat-val ${ret == null ? "muted" : (ret >= 0 ? "sig-bull" : "sig-bear")}">${ret == null ? "—" : `${ret >= 0 ? "+" : ""}${ret.toFixed(2)}%`}</div>
          <div class="heat-meta">
            <span>${sp.advancers}↑ / ${sp.decliners}↓</span>
            <span>${sp.top_gainer ? `${esc(sp.top_gainer.symbol)}` : `${sp.count} stks`}</span>
          </div>
        </div>`;
      }).join("");

      $$("#trSectorHeat [data-heat-sector]").forEach((tile) => {
        tile.onclick = () => {
          const sec = tile.dataset.heatSector;
          trState.sector = trState.sector === sec ? "" : sec;
          loadTrends();
        };
      });

      // Category leaderboards
      const c = data.categories || {};
      const box = $("#trTablesContainer");
      const tfLabel = trState.tf.toUpperCase();
      if (trState.cat === "overview") {
        box.innerHTML = `<div class="trends-grid-2">
          ${renderTrendTable("Top Gainers", `Highest ${tfLabel} % gainers`, c.top_gainers, "return")}
          ${renderTrendTable("Top Losers", `Steepest ${tfLabel} % decliners`, c.top_losers, "return")}
          ${renderTrendTable("Volume Surges (vs 20D Avg)", "Unusual trading activity spikes", c.volume_surge, "vol_surge")}
          ${renderTrendTable("Large Volume Leaders", "Highest session share volume", c.high_volume, "high_volume")}
        </div>`;
      } else if (trState.cat === "top_gainers") {
        box.innerHTML = renderTrendTable("Top Gainers", `Highest ${tfLabel} % gainers`, c.top_gainers, "return");
      } else if (trState.cat === "top_losers") {
        box.innerHTML = renderTrendTable("Top Losers", `Steepest ${tfLabel} % decliners`, c.top_losers, "return");
      } else if (trState.cat === "volume_surge") {
        box.innerHTML = renderTrendTable("Volume Surges (vs 20D Avg)", "Stocks trading above normal 20-day average volume", c.volume_surge, "vol_surge");
      } else if (trState.cat === "high_volume") {
        box.innerHTML = renderTrendTable("Large Volume Leaders", "Highest session share volume", c.high_volume, "high_volume");
      } else if (trState.cat === "most_active_value") {
        box.innerHTML = renderTrendTable("Most Active by Value (₹ Turnover)", "Highest traded rupee value (CMP × Volume)", c.most_active_value, "turnover");
      } else if (trState.cat === "near_52w_high") {
        box.innerHTML = renderTrendTable("Near 52-Week High", "Potential breakout & relative strength leaders", c.near_52w_high, "52w");
      } else if (trState.cat === "near_52w_low") {
        box.innerHTML = renderTrendTable("Deep Pullbacks (vs 52W High)", "Largest drawdowns from peak — contrarian watchlist", c.near_52w_low, "52w");
      } else if (trState.cat === "uptrend_leaders") {
        box.innerHTML = renderTrendTable("Strong Uptrend Leaders", "Stocks with CMP > 50-DMA > 200-DMA", c.uptrend_leaders, "return");
      }

      if (data.refresh_status?.running) ensureTrendsPolling();
    } catch (err) {
      toast(`Market Trends error: ${err.message}`, "err");
    }
  }

  function ensureTrendsPolling() {
    if (trState.pollTimer) return;
    const btn = $("#trRefreshBtn");
    if (btn) { btn.disabled = true; btn.textContent = "Refreshing..."; }
    trState.pollTimer = setInterval(async () => {
      try {
        const st = await api("/api/trends/refresh-status");
        if (btn) btn.textContent = `Refreshing ${Math.round(st.progress_pct || 0)}%...`;
        if (!st.running) {
          clearInterval(trState.pollTimer);
          trState.pollTimer = null;
          if (btn) { btn.disabled = false; btn.textContent = "↻ Refresh Live Trends"; }
          toast(`Trends updated for ${st.updated}/${st.total} stocks`, st.error ? "err" : "ok");
          if (state.view === "trends") loadTrends();
        }
      } catch { /* ignore */ }
    }, 1500);
  }

  // ---------- Overview ----------
  async function loadOverview() {
    try {
      const data = await api("/api/overview");
      $("#navStockCount").textContent = data.total_stocks;
      $("#kpiTotal").textContent = data.total_stocks;
      $("#kpiStrong").textContent = data.strong_picks;
      $("#kpiGarp").textContent = data.garp_picks;
      $("#kpiDebtFree").textContent = data.debt_free_count;
      $("#kpiAvg").textContent = data.total_stocks ? data.avg_score.toFixed(1) : "—";

      state.aiConfigured = data.ai_configured;
      state.aiProvider = data.ai_provider;
      const aiPill = $("#sidebarAiStatus");
      if (data.ai_configured) {
        aiPill.innerHTML = `<span class="dot dot-green"></span><span>AI: ${esc(data.ai_provider.toUpperCase())}</span>`;
      } else {
        aiPill.innerHTML = `<span class="dot dot-muted"></span><span>AI: Prompt Mode</span>`;
      }

      const sched = data.scheduler || {};
      const sp = $("#sidebarSchedStatus");
      if (sp) {
        if (!sched.enabled) {
          sp.innerHTML = `<span class="dot dot-muted"></span><span>Sched: Paused</span>`;
        } else if (sched.is_market_open_now) {
          sp.innerHTML = `<span class="dot dot-green"></span><span>Mkt Open · ${esc((sched.next_run?.time || "—"))}</span>`;
        } else {
          sp.innerHTML = `<span class="dot dot-green" style="background:var(--primary);box-shadow:none;"></span><span>Next: ${esc(sched.next_run?.time || "—")} IST</span>`;
        }
        sp.title = `${sched.market_status_label || ""} | Next run: ${sched.next_run?.display || "Disabled"}`;
      }

      if (data.total_stocks === 0) {
        $("#overviewEmpty").classList.remove("hidden");
        $("#overviewPopulated").classList.add("hidden");
      } else {
        $("#overviewEmpty").classList.add("hidden");
        $("#overviewPopulated").classList.remove("hidden");

        // Top picks table
        const tbody = $("#overviewTopTable tbody");
        tbody.innerHTML = data.top_picks.map((s) => `
          <tr onclick="openStock('${esc(s.symbol)}')">
            <td><div class="sym-cell"><span class="sym-code">${esc(s.symbol)}</span><span class="sym-name">${esc(s.name)}</span></div></td>
            <td><span class="muted">${esc(s.sector || "—")}</span></td>
            <td class="num">${fmtInr(s.cmp)}</td>
            <td class="num">${fmtNum(s.pe, 1)}</td>
            <td class="num">${fmtNum(s.roe, 1, "%")}</td>
            <td class="num">${fmtNum(s.profit_cagr_3y, 1, "%")}</td>
            <td class="num" style="font-weight:700;color:${scoreColor(s.total_score)}">${fmtNum(s.total_score, 1)}</td>
            <td><span class="grade-pill ${gradeClass(s.grade)}">${esc(s.grade)}</span></td>
          </tr>
        `).join("");

        // Grade chart
        const maxG = Math.max(1, ...Object.values(data.grade_counts));
        const gColors = { "A+": "var(--green)", A: "#34d399", "B+": "var(--indigo)", B: "var(--primary)", C: "var(--amber)", D: "var(--red)" };
        $("#gradeChart").innerHTML = Object.entries(data.grade_counts).map(([g, cnt]) => `
          <div class="bar-row">
            <span class="bar-label"><strong>${g}</strong></span>
            <div class="bar-track"><div class="bar-fill" style="width:${(cnt / maxG * 100).toFixed(1)}%;background:${gColors[g] || "var(--primary)"}"></div></div>
            <span class="bar-val">${cnt}</span>
          </div>
        `).join("");

        // Sector chart
        $("#sectorChart").innerHTML = data.sector_ranking.slice(0, 7).map((sec) => `
          <div class="bar-row" style="cursor:pointer" onclick="filterBySector('${esc(sec.sector)}')">
            <span class="bar-label" title="${esc(sec.sector)}">${esc(sec.sector)} (${sec.count})</span>
            <div class="bar-track"><div class="bar-fill" style="width:${sec.avg_score.toFixed(1)}%;background:${scoreColor(sec.avg_score)}"></div></div>
            <span class="bar-val">${sec.avg_score}</span>
          </div>
        `).join("");

        // Valuation zones
        $("#overviewValZones").innerHTML = Object.entries(data.valuation_zones).map(([zone, cnt]) => `
          <button class="chip" onclick="filterByZone('${esc(zone)}')">${esc(zone)} <strong>(${cnt})</strong></button>
        `).join("");
      }

      if (data.scan_status?.running) {
        updateScanBanner(data.scan_status);
        ensureScanPolling();
      }

      const fr = data.freshness || {};
      const fp = $("#topbarFreshness");
      if (fr.newest_at) {
        const m = freshnessMeta(fr.newest_at);
        fp.className = `fresh-pill ${m.cls}`;
        fp.title = `Latest analysis: ${m.full} | Fresh (<24h): ${fr.fresh_24h} | Aging (1-7d): ${fr.aging_7d} | Stale (>7d): ${fr.stale_7d}`;
        fp.innerHTML = `<span class="fresh-dot"></span>Last analyzed ${esc(m.text)}${fr.stale_7d ? ` · ${fr.stale_7d} stale` : ""}`;
        fp.classList.remove("hidden");
      } else {
        fp.classList.add("hidden");
      }
    } catch (err) {
      toast(`Failed to load overview: ${err.message}`, "err");
    }
  }

  window.filterBySector = (sector) => {
    switchView("screener");
    setTimeout(() => { $("#fSector").value = sector; loadScreener(); }, 100);
  };
  window.filterByZone = (zone) => {
    switchView("screener");
    setTimeout(() => { $("#fValZone").value = zone; loadScreener(); }, 100);
  };

  // ---------- Screener ----------
  function populateSectorDropdown(sectors) {
    state.sectors = sectors;
    const sel = $("#fSector");
    const curr = sel.value;
    sel.innerHTML = `<option value="">All Sectors</option>` + sectors.map((s) => `<option value="${esc(s)}">${esc(s)}</option>`).join("");
    if (sectors.includes(curr)) sel.value = curr;
  }

  async function loadScreener() {
    const params = new URLSearchParams();
    const map = [
      ["q", "#fSearch"], ["sector", "#fSector"], ["cap_tier", "#fCap"],
      ["grade", "#fGrade"], ["valuation_zone", "#fValZone"],
      ["min_score", "#fMinScore"], ["min_roe", "#fMinRoe"], ["min_roce", "#fMinRoce"],
      ["min_pat_cagr", "#fMinPat"], ["max_pe", "#fMaxPe"], ["max_peg", "#fMaxPeg"], ["max_de", "#fMaxDe"],
    ];
    map.forEach(([k, sel]) => {
      const val = $(sel).value.trim();
      if (val) params.set(k, val);
    });
    if ($("#fExclFin").checked) params.set("exclude_financials", "true");
    if ($("#fNoFlags").checked) params.set("no_red_flags", "true");
    params.set("sort_by", state.sortBy);
    params.set("sort_dir", state.sortDir);

    try {
      const data = await api(`/api/stocks?${params.toString()}`);
      state.stocks = data.items;
      populateSectorDropdown(data.sectors || []);
      $("#screenerCountText").textContent = `Showing ${data.items.length} of ${data.total} stocks`;
      $("#navStockCount").textContent = Math.max(Number($("#navStockCount").textContent) || 0, data.total);

      const tbody = $("#screenerTable tbody");
      if (!data.items.length) {
        tbody.innerHTML = `<tr><td colspan="15" style="text-align:center;padding:36px;" class="muted">No stocks match your current filters. Try resetting filters or running a scan.</td></tr>`;
        return;
      }

      tbody.innerHTML = data.items.map((s) => {
        const pillars = [
          { v: s.growth_score, c: "#10b981", n: "Growth" },
          { v: s.profitability_score, c: "#4f7cff", n: "Profit" },
          { v: s.health_score, c: "#818cf8", n: "Health" },
          { v: s.valuation_score, c: "#f59e0b", n: "Value" },
          { v: s.momentum_score, c: "#06b6d4", n: "Timing" },
        ];
        const mini = `<div class="mini-pillars">${pillars.map((p) => {
          const h = Math.max(3, Math.round(((p.v ?? 50) / 100) * 22));
          return `<div class="mini-bar" style="height:${h}px;background:${p.c}" title="${p.n}: ${p.v ?? "—"}"></div>`;
        }).join("")}</div>`;

        const tagChips = (s.thesis_tags || []).slice(0, 2).map((t) => `<span class="tag tag-good">${esc(t)}</span>`).join("");
        const flagChip = (s.red_flags || []).length ? `<span class="tag tag-flag" title="${esc(s.red_flags.join(" | "))}">⚠ ${s.red_flags.length}</span>` : "";

        return `
          <tr onclick="openStock('${esc(s.symbol)}')">
            <td><div class="sym-cell"><span class="sym-code">${esc(s.symbol)}</span><span class="sym-name">${esc(s.name)}</span></div></td>
            <td class="num">${fmtMcap(s.market_cap_cr)}</td>
            <td class="num">${fmtInr(s.cmp, 0)}</td>
            <td class="num">${fmtNum(s.pe, 1)}</td>
            <td class="num">${fmtNum(s.peg, 2)}</td>
            <td class="num">${fmtNum(s.roe, 1, "%")}</td>
            <td class="num">${fmtNum(s.roce, 1, "%")}</td>
            <td class="num">${fmtNum(s.revenue_cagr_3y, 1, "%")}</td>
            <td class="num">${fmtNum(s.profit_cagr_3y, 1, "%")}</td>
            <td class="num">${s.is_financial ? `<span class="muted">Fin</span>` : fmtNum(s.debt_to_equity, 2)}</td>
            <td class="num">${fmtNum(s.dividend_yield, 2, "%")}</td>
            <td class="num">
              <div style="display:flex;align-items:center;justify-content:flex-end;gap:6px;">
                <strong style="color:${scoreColor(s.total_score)}">${fmtNum(s.total_score, 1)}</strong>
                <span class="grade-pill ${gradeClass(s.grade)}">${esc(s.grade)}</span>
              </div>
            </td>
            <td>${mini}</td>
            <td>${tagChips}${flagChip}</td>
            <td>${(() => {
              const ts = s.last_fetched_at || s.screener_updated_at || s.updated_at;
              const fm = freshnessMeta(ts);
              const tip = `Last analyzed: ${fm.full}${s.screener_updated_at ? " (includes Screener data)" : ""}`;
              return `<span class="fresh-cell ${fm.cls}" style="background:none;border:none;" title="${esc(tip)}"><span class="fresh-dot"></span>${esc(fm.text)}</span>`;
            })()}</td>
          </tr>
        `;
      }).join("");
    } catch (err) {
      toast(`Screener error: ${err.message}`, "err");
    }
  }

  function applyPreset(preset) {
    $$(".chip-preset").forEach((c) => c.classList.toggle("active", c.dataset.preset === preset));
    resetFilterInputs();
    if (preset === "compounders") {
      $("#fMinScore").value = "72"; $("#fMinPat").value = "15"; $("#fMinRoe").value = "15";
    } else if (preset === "garp") {
      $("#fMinScore").value = "62"; $("#fMaxPeg").value = "1.5";
    } else if (preset === "debtfree") {
      $("#fMaxDe").value = "0.2"; $("#fMinRoce").value = "18"; $("#fExclFin").checked = true;
    } else if (preset === "pullback") {
      $("#fMinScore").value = "66"; state.sortBy = "pct_from_52w_high"; state.sortDir = "asc";
    } else if (preset === "dividends") {
      state.sortBy = "dividend_yield"; state.sortDir = "desc";
    } else if (preset === "clean") {
      $("#fNoFlags").checked = true; $("#fMinScore").value = "60";
    } else if (preset === "financials") {
      $("#fSector").value = "Financial Services";
    }
    loadScreener();
  }

  function resetFilterInputs() {
    ["#fSearch", "#fSector", "#fCap", "#fGrade", "#fValZone", "#fMinScore", "#fMinRoe", "#fMinRoce", "#fMinPat", "#fMaxPe", "#fMaxPeg", "#fMaxDe"].forEach((s) => $(s).value = "");
    $("#fExclFin").checked = false;
    $("#fNoFlags").checked = false;
    state.sortBy = "total_score";
    state.sortDir = "desc";
  }

  // ---------- Stock Deep-Dive Drawer ----------
  window.openStock = async function (symbol) {
    try {
      const s = await api(`/api/stocks/${encodeURIComponent(symbol)}`);
      state.currentStock = s;
      await ensureWatchlistsLoaded();
      renderDrawer(s);
      $("#drawerBackdrop").classList.remove("hidden");
      $("#stockDrawer").classList.remove("hidden");
    } catch (err) {
      toast(`Could not open ${symbol}: ${err.message}`, "err");
    }
  };

  function closeDrawer() {
    $("#drawerBackdrop").classList.add("hidden");
    $("#stockDrawer").classList.add("hidden");
    state.currentStock = null;
  }

  function renderDrawer(s) {
    $("#dSymbol").textContent = s.symbol;
    $("#dExchange").textContent = s.exchange || "NSE";
    $("#dGrade").textContent = s.grade || "—";
    $("#dGrade").className = `grade-pill ${gradeClass(s.grade)}`;
    $("#dZone").textContent = s.valuation_zone || "—";
    $("#dName").textContent = s.name || s.symbol;
    $("#dSector").textContent = [s.sector, s.industry, s.is_financial ? "Financial Model Scoring" : "Corporate Scoring"].filter(Boolean).join(" · ");
    $("#dScoreVal").textContent = s.total_score != null ? Math.round(s.total_score) : "—";
    $("#dScoreRing").style.borderColor = scoreColor(s.total_score || 0);
    $("#dCmp").textContent = fmtInr(s.cmp, 2);
    const r1 = s.return_1y;
    $("#dRet1y").innerHTML = r1 != null ? `1Y: <strong style="color:${r1 >= 0 ? "var(--green)" : "var(--red)"}">${r1 >= 0 ? "+" : ""}${r1.toFixed(1)}%</strong>` : "1Y: —";
    $("#dCoverage").textContent = `Data Coverage: ${fmtNum(s.data_coverage, 0, "%")}`;
    const fTs = s.last_fetched_at || s.screener_updated_at || s.updated_at;
    const fm = freshnessMeta(fTs);
    const dFr = $("#dFreshness");
    const tipParts = [`Fundamentals: ${fm.full}`];
    if (s.screener_updated_at) tipParts.push(`Screener upload: ${freshnessMeta(s.screener_updated_at).full}`);
    if (s.ai_research?.length) tipParts.push(`Latest AI memo: ${freshnessMeta(s.ai_research[0].created_at).full}`);
    dFr.className = `fresh-pill ${fm.cls}`;
    dFr.title = tipParts.join(" | ");
    dFr.innerHTML = `<span class="fresh-dot"></span>Analyzed ${esc(fm.text)}`;

    $("#dWatchlistSelect").innerHTML = state.watchlists.map((w) => `<option value="${w.id}">${esc(w.name)}</option>`).join("");

    // Tab 1: Overview & Score
    const pctPos = (s.week_52_low != null && s.week_52_high != null && s.week_52_high > s.week_52_low && s.cmp != null)
      ? Math.max(0, Math.min(100, ((s.cmp - s.week_52_low) / (s.week_52_high - s.week_52_low)) * 100))
      : 50;

    const tagsHtml = (s.thesis_tags || []).map((t) => `<span class="tag tag-good">${esc(t)}</span>`).join("") || `<span class="muted">No tags yet</span>`;
    const strengthsHtml = (s.strengths || []).length
      ? `<ul class="bullet-list good">${s.strengths.map((x) => `<li>✓ ${esc(x)}</li>`).join("")}</ul>`
      : `<div class="muted">No standout strengths flagged automatically.</div>`;
    const flagsHtml = (s.red_flags || []).length
      ? `<ul class="bullet-list bad">${s.red_flags.map((x) => `<li>⚠ ${esc(x)}</li>`).join("")}</ul>`
      : `<div class="tag tag-good">Zero quantitative red flags detected</div>`;

    const bd = s.score_breakdown || {};
    const breakdownHtml = Object.entries(bd).map(([key, obj]) => {
      const label = key.charAt(0).toUpperCase() + key.slice(1);
      const rows = (obj.metrics || []).map((m) => `
        <tr>
          <td>${esc(m.metric)}</td>
          <td class="num">${m.available ? fmtNum(m.value, 2) : `<span class="muted">N/A</span>`}</td>
          <td class="num">${m.weight}</td>
          <td class="num" style="width:130px;">
            ${m.available ? `<div style="display:flex;align-items:center;gap:6px;"><div class="bar-track" style="flex:1"><div class="bar-fill" style="width:${m.score}%;background:${scoreColor(m.score)}"></div></div><span>${m.score}</span></div>` : `<span class="muted">—</span>`}
          </td>
        </tr>
      `).join("");
      return `<div class="card mb-12" style="padding:12px 14px;">
        <div class="card-header" style="margin-bottom:6px;">
          <h4 style="font-size:13px;">${label} Pillar <span class="muted" style="font-weight:400">(Coverage ${obj.coverage}%)</span></h4>
          <strong style="color:${scoreColor(obj.score)}">${obj.score} / 100</strong>
        </div>
        <table class="data-table compact"><thead><tr><th>Metric</th><th class="num">Value</th><th class="num">Wt</th><th class="num">Score</th></tr></thead><tbody>${rows}</tbody></table>
      </div>`;
    }).join("");

    const pp = s.products_portfolio || { items: [] };
    const brandPreviewHtml = (pp.items || []).length
      ? `<div class="brand-preview-strip">
          <span class="muted" style="font-weight:600;font-size:11px;text-transform:uppercase;">Brands / Products:</span>
          ${pp.items.slice(0, 6).map((b) => `<span class="tag tag-info">${esc(b.name)}</span>`).join("")}
          ${pp.items.length > 6 ? `<button class="btn-link" style="font-size:11.5px" onclick="document.querySelector('.dtab[data-dtab=products]')?.click()">+${pp.items.length - 6} more →</button>` : `<button class="btn-link" style="font-size:11.5px" onclick="document.querySelector('.dtab[data-dtab=products]')?.click()">Manage →</button>`}
        </div>`
      : "";

    $("#dtab-overview").innerHTML = `
      <div class="mb-12">${tagsHtml}</div>
      ${brandPreviewHtml}
      <div class="chart-row">
        <div class="card" style="padding:10px;">${svgRadarChart(s)}</div>
        <div class="card" style="padding:12px;">
          <div style="display:flex;justify-content:space-between;font-size:11.5px;" class="muted">
            <span>1Y Price Trend &amp; Moving Averages</span>
            <span>52W: ${fmtInr(s.week_52_low)} – ${fmtInr(s.week_52_high)}</span>
          </div>
          ${svgPriceChart(s)}
          <div class="range-track"><div class="range-pin" style="left:${pctPos.toFixed(1)}%"></div></div>
          <div style="display:flex;justify-content:space-between;font-size:10.5px;" class="muted">
            <span>52W Low ${fmtInr(s.week_52_low)}</span>
            <span>From High: ${fmtNum(s.pct_from_52w_high, 1, "%")}</span>
            <span>52W High ${fmtInr(s.week_52_high)}</span>
          </div>
        </div>
      </div>

      <div class="metrics-grid mb-16">
        <div class="metric-box"><div class="ml">Market Cap</div><div class="mv">₹${fmtMcap(s.market_cap_cr)} Cr</div></div>
        <div class="metric-box"><div class="ml">P/E Ratio</div><div class="mv">${fmtNum(s.pe, 1)}</div></div>
        <div class="metric-box"><div class="ml">PEG Ratio</div><div class="mv">${fmtNum(s.peg, 2)}</div></div>
        <div class="metric-box"><div class="ml">P/B Ratio</div><div class="mv">${fmtNum(s.pb, 2)}</div></div>
        <div class="metric-box"><div class="ml">ROE</div><div class="mv">${fmtNum(s.roe, 1, "%")}</div></div>
        <div class="metric-box"><div class="ml">${s.is_financial ? "ROA" : "ROCE"}</div><div class="mv">${fmtNum(s.is_financial ? s.roa : s.roce, 1, "%")}</div></div>
        <div class="metric-box"><div class="ml">3Y Rev CAGR</div><div class="mv">${fmtNum(s.revenue_cagr_3y, 1, "%")}</div></div>
        <div class="metric-box"><div class="ml">3Y PAT CAGR</div><div class="mv">${fmtNum(s.profit_cagr_3y, 1, "%")}</div></div>
        <div class="metric-box"><div class="ml">OPM %</div><div class="mv">${fmtNum(s.opm, 1, "%")}</div></div>
        <div class="metric-box"><div class="ml">Debt / Equity</div><div class="mv">${fmtNum(s.debt_to_equity, 2)}</div></div>
        <div class="metric-box"><div class="ml">CFO / PAT (3Y)</div><div class="mv">${fmtNum(s.cfo_to_pat_3y ?? s.cfo_to_pat, 2, "x")}</div></div>
        <div class="metric-box"><div class="ml">Promoter / Pledge</div><div class="mv">${fmtNum(s.promoter_holding, 1, "%")} / ${s.promoter_pledge != null ? fmtNum(s.promoter_pledge, 1, "%") : "—"}</div></div>
      </div>

      <div class="grid-2 mb-16">
        <div><h4 class="mb-8">Key Strengths</h4>${strengthsHtml}</div>
        <div><h4 class="mb-8">Red Flags &amp; Watchouts</h4>${flagsHtml}</div>
      </div>

      <h3 class="mb-8">Transparent Pillar Score Breakdown</h3>
      ${breakdownHtml}
    `;

    // Tab 2: Chart & Technicals (lazy-load when tab is active)
    state.chartData = null;
    $("#dtab-chart").innerHTML = `<div class="muted" style="padding:36px 0;text-align:center;">Click <strong>Chart &amp; Technicals</strong> to load interactive multi-timeframe chart &amp; signals...</div>`;
    if ($('.dtab[data-dtab="chart"]')?.classList.contains("active")) {
      loadStockChart(s.symbol, state.chartTf, false);
    }

    // Tab 3: Financials
    const finRows = s.annual_financials || [];
    const finTable = finRows.length ? `
      <div class="table-wrap">
        <table class="data-table compact">
          <thead>
            <tr>
              <th>Metric (₹ Cr)</th>
              ${finRows.map((r) => `<th class="num">${esc(r.year)}</th>`).join("")}
            </tr>
          </thead>
          <tbody>
            ${[
              ["Revenue", "revenue_cr", 0], ["EBITDA / Op Profit", "ebitda_cr", 0], ["Net Profit (PAT)", "net_profit_cr", 0],
              ["Operating Cash Flow", "cfo_cr", 0], ["Free Cash Flow", "fcf_cr", 0], ["Total Debt", "total_debt_cr", 0],
              ["Cash & Equivalents", "cash_cr", 0], ["OPM %", "opm", 1], ["NPM %", "npm", 1],
              ["ROE %", "roe", 1], ["ROCE %", "roce", 1], ["EPS (₹)", "eps", 2],
            ].map(([label, key, dec]) => `
              <tr>
                <td><strong>${label}</strong></td>
                ${finRows.map((r) => `<td class="num">${fmtNum(r[key], dec)}</td>`).join("")}
              </tr>
            `).join("")}
          </tbody>
        </table>
      </div>` : `<div class="muted">No annual financial history stored yet. Refresh live data or upload Screener.in single-company Excel workbook.</div>`;

    $("#dtab-financials").innerHTML = `
      <div class="card mb-16">${svgFinancialsChart(finRows)}</div>
      <div class="card mb-16"><h4 class="mb-8">Annual Financial Statements</h4>${finTable}</div>
      <div class="card"><h4 class="mb-8">Business Profile</h4><p class="muted" style="line-height:1.65">${esc(s.summary || "No business description available.")}</p></div>
    `;

    // Tab 4: Shareholding & 5 Peers (peers instant; NSE XBRL lazy-loaded + cached in SQLite)
    renderDrawerShareholdingTab(s, s.shareholding && s.shareholding.quarter_date ? s.shareholding : null, false);
    if ($('.dtab[data-dtab="shareholding"]')?.classList.contains("active") && !(s.shareholding && s.shareholding.source === "NSE SEBI XBRL")) {
      loadStockShareholding(s.symbol, false);
    }

    // Tab 5: Products & Brands Portfolio
    renderDrawerProductsTab(s);

    // Tab 5: Dividends & Corporate Actions
    renderDrawerActionsTab(s);

    // Tab 4: AI Research
    renderDrawerAiTab(s);

    // Tab 4: My Notes
    const note = s.user_note || { thesis: "", risks: "", checklist: {} };
    const checks = [
      ["moat", "Durable competitive moat / pricing power"],
      ["management", "Clean management & strong capital allocation"],
      ["runway", "Multi-year growth runway / large TAM"],
      ["cashflow", "Healthy cash flows match reported profits"],
      ["balance_sheet", "Comfortable debt & interest coverage"],
      ["valuation", "Reasonable margin of safety in valuation"],
    ];
    $("#dtab-notes").innerHTML = `
      <div class="card mb-12">
        <h4 class="mb-8">6-Point Long-Term Compounder Checklist</h4>
        <div class="checklist-grid">
          ${checks.map(([k, lbl]) => `
            <label class="check-item"><input type="checkbox" class="note-check" data-key="${k}" ${note.checklist?.[k] ? "checked" : ""}/><span>${lbl}</span></label>
          `).join("")}
        </div>
      </div>
      <div class="field mb-12">
        <label>My Investment Thesis</label>
        <textarea id="noteThesis" rows="5" placeholder="Why can this company compound earnings for the next 5-10 years?">${esc(note.thesis || "")}</textarea>
      </div>
      <div class="field mb-12">
        <label>Key Risks / Exit Triggers</label>
        <textarea id="noteRisks" rows="4" placeholder="What would break the thesis and make me sell?">${esc(note.risks || "")}</textarea>
      </div>
      <button class="btn btn-primary" id="saveNoteBtn">Save Notes</button>
    `;
    $("#saveNoteBtn").onclick = async () => {
      const checklist = {};
      $$(".note-check").forEach((ch) => { checklist[ch.dataset.key] = ch.checked; });
      await api(`/api/stocks/${encodeURIComponent(s.symbol)}/note`, {
        method: "PUT",
        body: JSON.stringify({ thesis: $("#noteThesis").value, risks: $("#noteRisks").value, checklist }),
      });
      toast("Notes saved locally", "ok");
    };
  }

  // ---------- Interactive Technical Chart & Signals Tab ----------
  async function loadStockChart(symbol, tf = "daily", refresh = false) {
    state.chartTf = tf;
    const box = $("#dtab-chart");
    box.innerHTML = `<div class="muted" style="padding:40px 0;text-align:center;">Loading ${esc(tf.toUpperCase())} chart &amp; technical signals for <strong>${esc(symbol)}</strong>...</div>`;
    try {
      const data = await api(`/api/stocks/${encodeURIComponent(symbol)}/chart?tf=${encodeURIComponent(tf)}&refresh=${refresh}`);
      if (!state.currentStock || state.currentStock.symbol !== symbol) return;
      state.chartData = data;
      renderChartTab(data);
    } catch (err) {
      box.innerHTML = `<div class="tag tag-flag" style="padding:12px;">Could not load chart: ${esc(err.message)}</div>`;
    }
  }

  function sigClass(s) {
    const v = (s || "").toLowerCase();
    if (v.includes("bull")) return "sig-bull";
    if (v.includes("bear")) return "sig-bear";
    return "sig-neut";
  }

  function sigArrow(s) {
    const v = (s || "").toLowerCase();
    if (v.includes("bull")) return "↑";
    if (v.includes("bear")) return "↓";
    return "→";
  }

  function buildTechSvgs(data) {
    const candles = data.candles || [];
    if (candles.length < 2) return `<div class="muted" style="padding:28px 0;text-align:center;">Insufficient price bars for this timeframe.</div>`;

    const W = 760, padL = 56, padR = 14;
    const plotW = W - padL - padR;
    const n = candles.length;
    const xOf = (i) => padL + (n === 1 ? plotW / 2 : (i / (n - 1)) * plotW);
    const stepW = plotW / Math.max(1, n);
    const bodyW = Math.max(1.6, Math.min(8, stepW * 0.62));
    const ov = state.chartOverlays;

    const H1 = 230, pT = 14, pB = 22;
    const vals = [];
    candles.forEach((c) => {
      vals.push(c.low, c.high);
      if (ov.sma50 && c.sma50 != null) vals.push(c.sma50);
      if (ov.sma200 && c.sma200 != null) vals.push(c.sma200);
      if (ov.ema20 && c.ema20 != null) vals.push(c.ema20);
      if (ov.bb && c.bb_upper != null) vals.push(c.bb_upper);
      if (ov.bb && c.bb_lower != null) vals.push(c.bb_lower);
    });
    const minP = Math.min(...vals) * 0.985;
    const maxP = Math.max(...vals) * 1.015;
    const yP = (v) => pT + (1 - (v - minP) / (maxP - minP || 1)) * (H1 - pT - pB);

    const pGrid = [minP, (minP + maxP) / 2, maxP].map((v) => {
      const y = yP(v);
      return `<line x1="${padL}" y1="${y.toFixed(1)}" x2="${W - padR}" y2="${y.toFixed(1)}" stroke="var(--border)" stroke-width="0.7"/>
        <text x="${padL - 6}" y="${(y + 3).toFixed(1)}" text-anchor="end" fill="var(--text-dim)" font-size="10">₹${Math.round(v).toLocaleString("en-IN")}</text>`;
    }).join("");

    let bbSvg = "";
    if (ov.bb) {
      const upPts = [], loPts = [];
      candles.forEach((c, i) => {
        if (c.bb_upper != null && c.bb_lower != null) {
          upPts.push(`${xOf(i).toFixed(1)},${yP(c.bb_upper).toFixed(1)}`);
          loPts.unshift(`${xOf(i).toFixed(1)},${yP(c.bb_lower).toFixed(1)}`);
        }
      });
      if (upPts.length > 2) {
        bbSvg = `<polygon points="${upPts.concat(loPts).join(" ")}" fill="rgba(129,140,248,0.10)"/>
          <polyline points="${upPts.join(" ")}" fill="none" stroke="rgba(129,140,248,0.55)" stroke-width="1" stroke-dasharray="3 3"/>
          <polyline points="${[...loPts].reverse().join(" ")}" fill="none" stroke="rgba(129,140,248,0.55)" stroke-width="1" stroke-dasharray="3 3"/>`;
      }
    }

    const lineFor = (key, color, width = 1.4, dash = "") => {
      const pts = [];
      candles.forEach((c, i) => { if (c[key] != null) pts.push(`${xOf(i).toFixed(1)},${yP(c[key]).toFixed(1)}`); });
      if (pts.length < 2) return "";
      return `<polyline points="${pts.join(" ")}" fill="none" stroke="${color}" stroke-width="${width}" ${dash ? `stroke-dasharray="${dash}"` : ""}/>`;
    };

    let priceBody = "";
    if (state.chartMode === "candles") {
      priceBody = candles.map((c, i) => {
        const cx = xOf(i);
        const bull = c.close >= c.open;
        const col = bull ? "var(--green)" : "var(--red)";
        const yH = yP(c.high), yL = yP(c.low), yO = yP(c.open), yC = yP(c.close);
        const rectY = Math.min(yO, yC);
        const rectH = Math.max(1.2, Math.abs(yC - yO));
        return `<line x1="${cx.toFixed(1)}" y1="${yH.toFixed(1)}" x2="${cx.toFixed(1)}" y2="${yL.toFixed(1)}" stroke="${col}" stroke-width="1"/>
          <rect x="${(cx - bodyW / 2).toFixed(1)}" y="${rectY.toFixed(1)}" width="${bodyW.toFixed(1)}" height="${rectH.toFixed(1)}" fill="${col}" rx="0.6"/>`;
      }).join("");
    } else {
      const pts = candles.map((c, i) => `${xOf(i).toFixed(1)},${yP(c.close).toFixed(1)}`).join(" ");
      const up = candles[n - 1].close >= candles[0].close;
      const col = up ? "var(--green)" : "var(--red)";
      const fill = up ? "rgba(16,185,129,0.14)" : "rgba(239,68,68,0.14)";
      priceBody = `<polygon points="${padL},${H1 - pB} ${pts} ${W - padR},${H1 - pB}" fill="${fill}"/>
        <polyline points="${pts}" fill="none" stroke="${col}" stroke-width="2"/>`;
    }

    const xIdx = [0, Math.floor((n - 1) / 3), Math.floor(((n - 1) * 2) / 3), n - 1];
    const xTicks = [...new Set(xIdx)].map((i) => {
      const anchor = i === 0 ? "start" : (i === n - 1 ? "end" : "middle");
      return `<text x="${xOf(i).toFixed(1)}" y="${H1 - 5}" text-anchor="${anchor}" fill="var(--text-dim)" font-size="10">${esc(candles[i].date)}</text>`;
    }).join("");

    const hoverTargets = candles.map((c, i) => {
      const cx = xOf(i);
      return `<rect class="chart-hit" data-idx="${i}" x="${(cx - stepW / 2).toFixed(1)}" y="${pT}" width="${Math.max(2, stepW).toFixed(1)}" height="${H1 - pT - pB}" fill="transparent"/>`;
    }).join("");

    const HV = 54;
    const maxVol = Math.max(1, ...candles.map((c) => c.volume || 0));
    const volBars = candles.map((c, i) => {
      const vh = Math.max(1, ((c.volume || 0) / maxVol) * (HV - 8));
      const col = c.close >= c.open ? "rgba(16,185,129,0.48)" : "rgba(239,68,68,0.48)";
      return `<rect x="${(xOf(i) - bodyW / 2).toFixed(1)}" y="${(HV - vh - 2).toFixed(1)}" width="${bodyW.toFixed(1)}" height="${vh.toFixed(1)}" fill="${col}"/>`;
    }).join("");

    const HR = 74;
    const yR = (v) => 6 + (1 - v / 100) * (HR - 14);
    const rsiPts = candles.map((c, i) => c.rsi != null ? `${xOf(i).toFixed(1)},${yR(c.rsi).toFixed(1)}` : null).filter(Boolean).join(" ");
    const rsiSvg = `<rect x="${padL}" y="${yR(70).toFixed(1)}" width="${plotW}" height="${(yR(30) - yR(70)).toFixed(1)}" fill="rgba(129,140,248,0.06)"/>
      <line x1="${padL}" y1="${yR(70).toFixed(1)}" x2="${W - padR}" y2="${yR(70).toFixed(1)}" stroke="rgba(239,68,68,0.45)" stroke-dasharray="3 3" stroke-width="0.9"/>
      <line x1="${padL}" y1="${yR(50).toFixed(1)}" x2="${W - padR}" y2="${yR(50).toFixed(1)}" stroke="var(--border)" stroke-width="0.7"/>
      <line x1="${padL}" y1="${yR(30).toFixed(1)}" x2="${W - padR}" y2="${yR(30).toFixed(1)}" stroke="rgba(16,185,129,0.45)" stroke-dasharray="3 3" stroke-width="0.9"/>
      <text x="${padL - 6}" y="${(yR(70) + 3).toFixed(1)}" text-anchor="end" fill="var(--text-dim)" font-size="9">70</text>
      <text x="${padL - 6}" y="${(yR(30) + 3).toFixed(1)}" text-anchor="end" fill="var(--text-dim)" font-size="9">30</text>
      <polyline points="${rsiPts}" fill="none" stroke="var(--indigo)" stroke-width="1.5"/>`;

    const HM = 78;
    const mVals = [];
    candles.forEach((c) => {
      if (c.macd != null) mVals.push(c.macd);
      if (c.macd_signal != null) mVals.push(c.macd_signal);
      if (c.macd_hist != null) mVals.push(c.macd_hist);
    });
    const mAbs = Math.max(1e-3, ...mVals.map((v) => Math.abs(v))) * 1.15;
    const yM = (v) => 6 + (1 - (v + mAbs) / (2 * mAbs)) * (HM - 14);
    const yM0 = yM(0);
    const mHist = candles.map((c, i) => {
      if (c.macd_hist == null) return "";
      const y = yM(c.macd_hist);
      const top = Math.min(y, yM0);
      const h = Math.max(1, Math.abs(y - yM0));
      const col = c.macd_hist >= 0 ? "rgba(16,185,129,0.55)" : "rgba(239,68,68,0.55)";
      return `<rect x="${(xOf(i) - bodyW / 2).toFixed(1)}" y="${top.toFixed(1)}" width="${bodyW.toFixed(1)}" height="${h.toFixed(1)}" fill="${col}"/>`;
    }).join("");
    const mLine = candles.map((c, i) => c.macd != null ? `${xOf(i).toFixed(1)},${yM(c.macd).toFixed(1)}` : null).filter(Boolean).join(" ");
    const sLine = candles.map((c, i) => c.macd_signal != null ? `${xOf(i).toFixed(1)},${yM(c.macd_signal).toFixed(1)}` : null).filter(Boolean).join(" ");

    return `
      <div class="chart-hover-bar" id="chartHoverBar">Hover chart to inspect OHLCV, moving averages &amp; RSI</div>
      <svg id="techMainSvg" viewBox="0 0 ${W} ${H1}" width="100%" height="${H1}">
        ${pGrid}${bbSvg}${priceBody}
        ${ov.ema20 ? lineFor("ema20", "#06b6d4", 1.2) : ""}
        ${ov.sma50 ? lineFor("sma50", "var(--amber)", 1.4) : ""}
        ${ov.sma200 ? lineFor("sma200", "var(--indigo)", 1.5, "4 3") : ""}
        <line id="techCrosshair" x1="0" y1="${pT}" x2="0" y2="${H1 - pB}" stroke="var(--text-dim)" stroke-dasharray="3 3" stroke-width="1" visibility="hidden"/>
        ${xTicks}${hoverTargets}
      </svg>
      <div class="subchart-label">Volume</div>
      <svg viewBox="0 0 ${W} ${HV}" width="100%" height="${HV}">${volBars}</svg>
      <div class="subchart-label">RSI (14) <span style="color:var(--text-muted);font-weight:400">— Latest: ${candles[n - 1].rsi ?? "—"}</span></div>
      <svg viewBox="0 0 ${W} ${HR}" width="100%" height="${HR}">${rsiSvg}</svg>
      <div class="subchart-label">MACD (12, 26, 9) <span style="color:var(--text-muted);font-weight:400">— <span style="color:var(--primary)">MACD</span> · <span style="color:var(--amber)">Signal</span></span></div>
      <svg viewBox="0 0 ${W} ${HM}" width="100%" height="${HM}">
        <line x1="${padL}" y1="${yM0.toFixed(1)}" x2="${W - padR}" y2="${yM0.toFixed(1)}" stroke="var(--border-strong)" stroke-width="0.8"/>
        ${mHist}
        <polyline points="${mLine}" fill="none" stroke="var(--primary)" stroke-width="1.3"/>
        <polyline points="${sLine}" fill="none" stroke="var(--amber)" stroke-width="1.2"/>
      </svg>
    `;
  }

  function renderChartTab(data) {
    const tech = data.technicals || {};
    const tfs = tech.timeframes || {};
    const rets = tech.returns || {};
    const sr = tech.support_resistance || {};
    const am = freshnessMeta(data.analyzed_at);

    const tfButtons = [
      ["daily", "Daily (6M)"],
      ["1y", "1Y Daily"],
      ["monthly", "Monthly (3Y)"],
      ["5y", "5Y Weekly"],
      ["yearly", "Yearly (All)"],
    ].map(([k, lbl]) => `<button class="tf-btn ${state.chartTf === k ? "active" : ""}" data-tf="${k}">${lbl}</button>`).join("");

    const trendCard = (label, obj) => {
      const b = obj?.bias || "Neutral";
      const pct = obj?.pct_change;
      return `<div class="trend-card">
        <div class="tl">${label}</div>
        <div class="tv">
          <span class="${sigClass(b)}">${sigArrow(b)} ${esc(b)}</span>
          ${pct != null ? `<small class="${pct >= 0 ? "sig-bull" : "sig-bear"}">${pct >= 0 ? "+" : ""}${pct.toFixed(1)}%</small>` : ""}
        </div>
      </div>`;
    };

    const retBoxes = ["1D", "1W", "1M", "3M", "6M", "1Y", "3Y", "5Y"].map((k) => {
      const v = rets[k];
      return `<div class="ret-box">
        <div class="rl">${k}</div>
        <div class="rv ${v == null ? "muted" : (v >= 0 ? "sig-bull" : "sig-bear")}">${v == null ? "—" : `${v >= 0 ? "+" : ""}${v.toFixed(1)}%`}</div>
      </div>`;
    }).join("");

    const sigRows = (tech.signals || []).map((sig) => `
      <tr>
        <td><strong>${esc(sig.indicator)}</strong></td>
        <td style="font-variant-numeric:tabular-nums">${esc(sig.value)}</td>
        <td><span class="tag ${sig.signal === "Bullish" ? "tag-good" : (sig.signal === "Bearish" ? "tag-flag" : "tag-warn")}">${sigArrow(sig.signal)} ${esc(sig.signal)}</span></td>
        <td class="muted">${esc(sig.note)}</td>
      </tr>
    `).join("");

    $("#dtab-chart").innerHTML = `
      <div class="chart-controls">
        <div class="btn-group">${tfButtons}</div>
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
          <div class="btn-group">
            <button class="tf-btn ${state.chartMode === "candles" ? "active" : ""}" data-mode="candles">Candles</button>
            <button class="tf-btn ${state.chartMode === "line" ? "active" : ""}" data-mode="line">Line</button>
          </div>
          <button class="btn btn-sm btn-outline" id="chartRefreshBtn">↻ Refresh</button>
        </div>
      </div>

      <div class="overlay-bar">
        <label><input type="checkbox" data-ov="sma50" ${state.chartOverlays.sma50 ? "checked" : ""}/> <span style="color:var(--amber)">●</span> SMA 50</label>
        <label><input type="checkbox" data-ov="sma200" ${state.chartOverlays.sma200 ? "checked" : ""}/> <span style="color:var(--indigo)">●</span> SMA 200</label>
        <label><input type="checkbox" data-ov="ema20" ${state.chartOverlays.ema20 ? "checked" : ""}/> <span style="color:#06b6d4">●</span> EMA 20</label>
        <label><input type="checkbox" data-ov="bb" ${state.chartOverlays.bb ? "checked" : ""}/> <span style="color:var(--indigo)">◌</span> Bollinger (20,2)</label>
        <div class="spacer"></div>
        <span class="fresh-pill ${am.cls}" title="Technical chart computed at ${esc(am.full)}"><span class="fresh-dot"></span>Last analyzed ${esc(am.text)} (${esc(am.full)})</span>
      </div>

      <div class="trend-grid">
        <div class="trend-card">
          <div class="tl">Overall Technical Bias</div>
          <div class="tv"><span class="${sigClass(tech.overall_bias)}">${esc(tech.overall_bias || "Neutral")}</span><small class="muted">${tech.bullish_count}B · ${tech.neutral_count}N · ${tech.bearish_count}S</small></div>
        </div>
        ${trendCard("Daily Trend", tfs.daily)}
        ${trendCard("Monthly Trend", tfs.monthly)}
        ${trendCard("Yearly Trend", tfs.yearly)}
      </div>

      <div class="returns-strip">${retBoxes}</div>

      <div class="chart-stack mb-16">${buildTechSvgs(data)}</div>

      <div class="metrics-grid mb-16">
        <div class="metric-box"><div class="ml">60D Support</div><div class="mv" style="color:var(--green)">${fmtInr(sr.support_60d, 1)}</div></div>
        <div class="metric-box"><div class="ml">60D Resistance</div><div class="mv" style="color:var(--red)">${fmtInr(sr.resistance_60d, 1)}</div></div>
        <div class="metric-box"><div class="ml">52W Low</div><div class="mv">${fmtInr(sr.low_52w, 1)}</div></div>
        <div class="metric-box"><div class="ml">52W High</div><div class="mv">${fmtInr(sr.high_52w, 1)}</div></div>
      </div>

      <div class="card">
        <div class="card-header"><h4>Technical Indicators &amp; Signals (Daily Basis)</h4><span class="muted" style="font-size:11.5px">${esc(data.timeframe_label)} · ${data.candle_count} bars</span></div>
        <div class="table-wrap">
          <table class="data-table compact">
            <thead><tr><th>Indicator</th><th>Value</th><th>Signal</th><th>Interpretation</th></tr></thead>
            <tbody>${sigRows || `<tr><td colspan="4" class="muted">No signals available.</td></tr>`}</tbody>
          </table>
        </div>
      </div>
    `;

    $$("#dtab-chart [data-tf]").forEach((b) => b.onclick = () => loadStockChart(data.symbol, b.dataset.tf, false));
    $$("#dtab-chart [data-mode]").forEach((b) => b.onclick = () => { state.chartMode = b.dataset.mode; renderChartTab(data); });
    $$("#dtab-chart [data-ov]").forEach((cb) => cb.onchange = () => { state.chartOverlays[cb.dataset.ov] = cb.checked; renderChartTab(data); });
    $("#chartRefreshBtn").onclick = () => loadStockChart(data.symbol, state.chartTf, true);

    const hoverBar = $("#chartHoverBar");
    const cross = $("#techCrosshair");
    const showCandleAt = (idx, cx) => {
      const c = data.candles[idx];
      if (!c || !hoverBar) return;
      if (cross && cx != null) { cross.setAttribute("x1", cx); cross.setAttribute("x2", cx); cross.setAttribute("visibility", "visible"); }
      const chg = c.open ? ((c.close - c.open) / c.open * 100) : 0;
      hoverBar.innerHTML = `<strong>${esc(c.date)}</strong>
        <span>O: ₹${c.open}</span><span>H: ₹${c.high}</span><span>L: ₹${c.low}</span>
        <span style="color:${chg >= 0 ? "var(--green)" : "var(--red)"}"><strong>C: ₹${c.close} (${chg >= 0 ? "+" : ""}${chg.toFixed(2)}%)</strong></span>
        <span>Vol: ${Number(c.volume || 0).toLocaleString("en-IN")}</span>
        ${c.sma50 != null ? `<span style="color:var(--amber)">SMA50: ₹${c.sma50}</span>` : ""}
        ${c.sma200 != null ? `<span style="color:var(--indigo)">SMA200: ₹${c.sma200}</span>` : ""}
        ${c.rsi != null ? `<span>RSI: ${c.rsi}</span>` : ""}`;
    };
    $$("#dtab-chart .chart-hit").forEach((rect) => {
      rect.addEventListener("mouseenter", () => {
        const cx = Number(rect.getAttribute("x")) + Number(rect.getAttribute("width")) / 2;
        showCandleAt(Number(rect.dataset.idx), cx);
      });
    });
    const mainSvg = $("#techMainSvg");
    if (mainSvg) {
      mainSvg.addEventListener("mouseleave", () => { if (cross) cross.setAttribute("visibility", "hidden"); });
      const handleTouch = (ev) => {
        const touch = ev.touches && ev.touches[0];
        if (!touch) return;
        const box = mainSvg.getBoundingClientRect();
        const relX = ((touch.clientX - box.left) / (box.width || 1)) * 760;
        const plotW = 760 - 56 - 14;
        const frac = Math.max(0, Math.min(1, (relX - 56) / plotW));
        const idx = Math.round(frac * (data.candles.length - 1));
        const cx = 56 + (data.candles.length > 1 ? (idx / (data.candles.length - 1)) * plotW : plotW / 2);
        showCandleAt(idx, cx);
      };
      mainSvg.addEventListener("touchstart", handleTouch, { passive: true });
      mainSvg.addEventListener("touchmove", handleTouch, { passive: true });
    }
  }

  // ---------- Shareholding Composition & 5 Peers Comparison Tab ----------
  async function loadStockShareholding(symbol, refresh = false) {
    const holder = $("#shpLiveArea");
    if (holder) {
      holder.innerHTML = `<div class="muted" style="padding:26px 0;text-align:center;">Fetching official NSE SEBI XBRL shareholding pattern for <strong>${esc(symbol)}</strong>...</div>`;
    }
    try {
      const data = await api(`/api/stocks/${encodeURIComponent(symbol)}/shareholding?refresh=${refresh}`);
      if (!state.currentStock || state.currentStock.symbol !== symbol) return;
      state.currentStock.shareholding = data;
      renderDrawerShareholdingTab(state.currentStock, data, false);
    } catch (err) {
      if (holder) holder.innerHTML = `<div class="tag tag-flag">Could not load shareholding: ${esc(err.message)}</div>`;
    }
  }

  function svgDonutChart(segments) {
    const size = 180, r = 64, cx = 90, cy = 90;
    const circ = 2 * Math.PI * r;
    const nonZero = segments.filter((seg) => seg.val > 0);
    if (!nonZero.length) {
      return `<div class="muted" style="text-align:center;padding:40px 0;">No data</div>`;
    }
    let offset = 0;
    const arcs = nonZero.map((seg) => {
      const len = (seg.val / 100) * circ;
      const el = `<circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="${seg.color}" stroke-width="24"
        stroke-dasharray="${len.toFixed(2)} ${circ.toFixed(2)}" stroke-dashoffset="${(-offset).toFixed(2)}"
        transform="rotate(-90 ${cx} ${cy})"><title>${esc(seg.label)}: ${seg.val.toFixed(2)}%</title></circle>`;
      offset += len;
      return el;
    }).join("");
    const total = nonZero.reduce((a, b) => a + b.val, 0);
    return `<svg viewBox="0 0 ${size} ${size}" width="180" height="180" style="display:block;margin:0 auto;">
      <circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="var(--bg-input)" stroke-width="24"/>
      ${arcs}
      <text x="${cx}" y="${cy - 4}" text-anchor="middle" fill="var(--text)" font-size="16" font-weight="800">${total.toFixed(1)}%</text>
      <text x="${cx}" y="${cy + 13}" text-anchor="middle" fill="var(--text-dim)" font-size="10">Ownership</text>
    </svg>`;
  }

  function renderDrawerShareholdingTab(s, shp, showLoading = false) {
    const segs = shp ? [
      { label: "Promoter & Group", val: Number(shp.promoter || 0), color: "#4f7cff" },
      { label: "FII / FPI", val: Number(shp.fii || 0), color: "#10b981" },
      { label: "DII (MF / Ins / Banks)", val: Number(shp.dii || 0), color: "#818cf8" },
      { label: "Retail & Public", val: Number(shp.public_retail || 0), color: "#f59e0b" },
      { label: "Emp Trusts / Govt", val: Number((shp.employee_trusts || 0) + (shp.government || 0)), color: "#06b6d4" },
    ] : [];

    const bd = shp?.breakdown || {};
    const pledge = shp?.pledge_pct;
    const pledgeBadge = pledge != null
      ? `<span class="tag ${pledge <= 1 ? "tag-good" : (pledge <= 10 ? "tag-warn" : "tag-flag")}">Pledged: ${pledge.toFixed(2)}%</span>`
      : "";

    const shpContent = shp ? `
      <div class="shp-layout">
        <div>${svgDonutChart(segs)}</div>
        <div>
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:6px;">
            <span class="tag tag-good">${esc(shp.source || "NSE")}</span>
            ${shp.quarter_date ? `<span class="muted" style="font-size:12px;">Quarter ended: <strong>${esc(shp.quarter_date)}</strong></span>` : ""}
            ${pledgeBadge}
          </div>
          <div class="shp-stacked-bar">
            ${segs.filter((x) => x.val > 0).map((x) => `<div style="width:${x.val}%;background:${x.color}" title="${esc(x.label)}: ${x.val.toFixed(2)}%"></div>`).join("")}
          </div>
          <div class="shp-legend">
            ${segs.map((x) => `
              <div class="shp-leg-item">
                <span><span class="shp-swatch" style="background:${x.color}"></span>${esc(x.label)}</span>
                <strong>${x.val.toFixed(2)}%</strong>
              </div>
            `).join("")}
          </div>
        </div>
      </div>

      ${Object.keys(bd).length ? `
        <h4 class="mt-16 mb-8" style="font-size:12px;color:var(--text-muted);text-transform:uppercase;letter-spacing:0.04em;">Detailed Institutional &amp; Retail Breakdown</h4>
        <div class="metrics-grid">
          <div class="metric-box"><div class="ml">Mutual Funds / UTI</div><div class="mv">${fmtNum(bd.mutual_funds, 2, "%")}</div></div>
          <div class="metric-box"><div class="ml">Insurance Cos.</div><div class="mv">${fmtNum(bd.insurance, 2, "%")}</div></div>
          <div class="metric-box"><div class="ml">Pension / PF</div><div class="mv">${fmtNum(bd.pension_funds, 2, "%")}</div></div>
          <div class="metric-box"><div class="ml">Banks / AIF / NBFC</div><div class="mv">${fmtNum((bd.banks || 0) + (bd.aifs || 0) + (bd.nbfcs || 0), 2, "%")}</div></div>
          <div class="metric-box"><div class="ml">Retail &amp; HNI Ind.</div><div class="mv" style="color:var(--amber)">${fmtNum(bd.retail_individuals, 2, "%")}</div></div>
          <div class="metric-box"><div class="ml">Bodies Corporate</div><div class="mv">${fmtNum(bd.bodies_corporate, 2, "%")}</div></div>
          <div class="metric-box"><div class="ml">NRIs</div><div class="mv">${fmtNum(bd.nris, 2, "%")}</div></div>
          <div class="metric-box"><div class="ml">Directors / KMP / IEPF</div><div class="mv">${fmtNum((bd.directors_kmp || 0) + (bd.iepf || 0), 2, "%")}</div></div>
        </div>
      ` : ""}

      ${shp.remarks ? `<div class="muted mt-12" style="font-size:11.5px;padding:8px 10px;background:var(--bg-input);border-radius:6px;border-left:3px solid var(--amber);"><strong>Disclosure Note:</strong> ${esc(shp.remarks)}</div>` : ""}

      ${(shp.history || []).length ? `
        <h4 class="mt-16 mb-8" style="font-size:12px;color:var(--text-muted);text-transform:uppercase;letter-spacing:0.04em;">Quarterly Promoter vs Public Trend</h4>
        <div class="table-wrap">
          <table class="data-table compact">
            <thead><tr><th>Quarter Ended</th><th class="num">Promoter %</th><th class="num">Public %</th><th class="num">Emp Trusts %</th></tr></thead>
            <tbody>
              ${shp.history.map((h) => `
                <tr>
                  <td>${esc(h.date || "—")}</td>
                  <td class="num"><strong>${fmtNum(h.promoter, 2, "%")}</strong></td>
                  <td class="num">${fmtNum(h.public, 2, "%")}</td>
                  <td class="num muted">${fmtNum(h.employee_trusts, 2, "%")}</td>
                </tr>
              `).join("")}
            </tbody>
          </table>
        </div>
      ` : ""}
    ` : `<div class="muted" style="padding:22px 0;text-align:center;">
      ${showLoading ? "Loading official NSE shareholding..." : "Click <strong>↻ Fetch Official NSE Data</strong> to load exact Promoter, FII, DII, Mutual Fund, Insurance, Retail &amp; Pledge breakdown from SEBI XBRL filings."}
    </div>`;

    // 5 Peers Quick Comparison
    const peers = s.peers || [];
    const currentRow = {
      symbol: s.symbol, name: s.name, sector: s.sector, industry: s.industry,
      is_financial: s.is_financial, is_current: true, cmp: s.cmp, market_cap_cr: s.market_cap_cr,
      pe: s.pe, peg: s.peg, pb: s.pb, roe: s.roe, roce: s.roce, roa: s.roa,
      revenue_cagr_3y: s.revenue_cagr_3y, profit_cagr_3y: s.profit_cagr_3y,
      debt_to_equity: s.debt_to_equity, dividend_yield: s.dividend_yield,
      total_score: s.total_score, grade: s.grade,
    };
    const peerRows = [currentRow, ...peers];

    const peersHtml = peers.length ? `
      <div class="table-wrap">
        <table class="data-table compact">
          <thead>
            <tr>
              <th>Stock</th>
              <th class="num">MCap</th>
              <th class="num">CMP</th>
              <th class="num">P/E</th>
              <th class="num">P/B</th>
              <th class="num">ROE%</th>
              <th class="num">${s.is_financial ? "ROA%" : "ROCE%"}</th>
              <th class="num">3Y Rev</th>
              <th class="num">3Y PAT</th>
              <th class="num">D/E</th>
              <th class="num">Div%</th>
              <th class="num">Score</th>
            </tr>
          </thead>
          <tbody>
            ${peerRows.map((p) => `
              <tr class="${p.is_current ? "peer-current" : ""}" ${p.is_current ? "" : `onclick="openStock('${esc(p.symbol)}')" style="cursor:pointer"`}>
                <td>
                  <div class="sym-cell">
                    <span class="sym-code">${esc(p.symbol)} ${p.is_current ? `<span class="tag tag-info" style="font-size:9px;padding:1px 5px">Current</span>` : ""}</span>
                    <span class="sym-name" style="max-width:130px">${esc(p.name || "")}</span>
                  </div>
                </td>
                <td class="num">${fmtMcap(p.market_cap_cr)}</td>
                <td class="num">${fmtInr(p.cmp, 0)}</td>
                <td class="num">${fmtNum(p.pe, 1)}</td>
                <td class="num">${fmtNum(p.pb, 1)}</td>
                <td class="num">${fmtNum(p.roe, 1, "%")}</td>
                <td class="num">${fmtNum(s.is_financial ? p.roa : p.roce, 1, "%")}</td>
                <td class="num">${fmtNum(p.revenue_cagr_3y, 1, "%")}</td>
                <td class="num">${fmtNum(p.profit_cagr_3y, 1, "%")}</td>
                <td class="num">${p.is_financial ? `<span class="muted">Fin</span>` : fmtNum(p.debt_to_equity, 2)}</td>
                <td class="num">${fmtNum(p.dividend_yield, 2, "%")}</td>
                <td class="num">
                  <strong style="color:${scoreColor(p.total_score || 0)}">${fmtNum(p.total_score, 1)}</strong>
                  ${p.grade ? `<span class="grade-pill ${gradeClass(p.grade)}" style="margin-left:3px">${esc(p.grade)}</span>` : ""}
                </td>
              </tr>
            `).join("")}
          </tbody>
        </table>
      </div>
    ` : `<div class="muted" style="padding:12px 0;">No peers in the same sector/industry found in your local database yet.</div>`;

    $("#dtab-shareholding").innerHTML = `
      <div class="card mb-16">
        <div class="card-header">
          <div>
            <h4>Shareholding Composition</h4>
            <div class="muted" style="font-size:11.5px;">Official quarterly NSE / SEBI XBRL pattern (Promoter, FII, DII, Mutual Funds, Retail &amp; Pledge)</div>
          </div>
          <button class="btn btn-sm btn-secondary" id="shpRefreshBtn">${shp ? "↻ Refresh" : "↻ Fetch Official NSE Data"}</button>
        </div>
        <div id="shpLiveArea">${shpContent}</div>
      </div>

      <div class="card">
        <div class="card-header">
          <div>
            <h4>5 Closest Peers — Quick Comparison</h4>
            <div class="muted" style="font-size:11.5px;">Matched by industry/sector &amp; closest market cap · click any peer to open</div>
          </div>
        </div>
        ${peersHtml}
      </div>
    `;

    $("#shpRefreshBtn").onclick = () => loadStockShareholding(s.symbol, true);
  }

  // ---------- Products & Brands Portfolio Tab ----------
  function renderDrawerProductsTab(s) {
    const pp = s.products_portfolio || { items: [], count: 0, has_curated: false };
    const items = pp.items || [];
    const customEditable = s.custom_products || [];

    // Group by category
    const groups = new Map();
    items.forEach((it) => {
      const cat = it.category || "Portfolio";
      if (!groups.has(cat)) groups.set(cat, []);
      groups.get(cat).push(it);
    });

    const srcBadge = (src) => {
      if (src === "Curated") return `<span class="tag tag-good">Curated</span>`;
      if (src === "AI") return `<span class="tag tag-info">AI</span>`;
      if (src === "Custom") return `<span class="tag tag-warn">Custom</span>`;
      return `<span class="badge-exchange">${esc(src || "Profile")}</span>`;
    };

    const groupedHtml = groups.size
      ? Array.from(groups.entries()).map(([cat, list]) => `
          <div class="mb-16">
            <h4 class="mb-8" style="font-size:12.5px;color:var(--text-muted);text-transform:uppercase;letter-spacing:0.04em;">${esc(cat)} (${list.length})</h4>
            <div class="brand-grid">
              ${list.map((b) => {
                const isCustom = b.source === "Custom" || b.source === "AI";
                return `<div class="brand-card">
                  <div style="min-width:0;">
                    <div class="brand-card-name">${esc(b.name)}</div>
                    ${b.note ? `<div class="brand-card-meta">${esc(b.note)}</div>` : ""}
                    <div style="margin-top:5px;">${srcBadge(b.source)}</div>
                  </div>
                  ${isCustom ? `<button class="brand-remove-btn" data-remove-brand="${esc(b.name)}" title="Remove">×</button>` : ""}
                </div>`;
              }).join("")}
            </div>
          </div>
        `).join("")
      : `<div class="card muted mb-16" style="text-align:center;padding:24px;">No known brands/products listed yet for <strong>${esc(s.symbol)}</strong>. Add one below or click <strong>✦ Discover via AI</strong>.</div>`;

    $("#dtab-products").innerHTML = `
      <div class="card mb-16">
        <div class="card-header">
          <div>
            <h4>Known Brands, Products &amp; Franchises (${items.length})</h4>
            <div class="muted" style="font-size:11.5px;">${pp.has_curated ? "Includes curated Indian listed-company brand portfolio." : "Auto-extracted from business profile where available — add custom brands or run AI discovery."}</div>
          </div>
          <button class="btn btn-sm btn-outline" id="discoverBrandsBtn">✦ Discover via AI</button>
        </div>
        <div class="inline-form">
          <input type="text" id="prodNameInput" placeholder="Brand or product (e.g. Parachute, Zudio)" />
          <input type="text" id="prodCatInput" placeholder="Category (e.g. Hair Care, QSR)" />
          <input type="text" id="prodNoteInput" placeholder="Short note (optional)" />
          <button class="btn btn-sm btn-primary" id="addBrandBtn">+ Add</button>
        </div>
        <div id="brandDiscoverBox" class="mt-12"></div>
      </div>
      ${groupedHtml}
    `;

    const persistCustom = async (nextList) => {
      const updated = await api(`/api/stocks/${encodeURIComponent(s.symbol)}/products`, {
        method: "PUT",
        body: JSON.stringify({ items: nextList }),
      });
      s.custom_products = nextList;
      s.products_portfolio = updated;
      clearTypeaheadCache();
      renderDrawerProductsTab(s);
    };

    $("#addBrandBtn").onclick = async () => {
      const name = $("#prodNameInput").value.trim();
      if (!name) return toast("Enter a brand or product name", "info");
      const next = [
        ...customEditable,
        {
          name,
          category: $("#prodCatInput").value.trim() || "Portfolio",
          note: $("#prodNoteInput").value.trim(),
          source: "Custom",
        },
      ];
      try {
        await persistCustom(next);
        toast(`Added "${name}" to ${s.symbol}`, "ok");
      } catch (err) { toast(err.message, "err"); }
    };

    $$("#dtab-products [data-remove-brand]").forEach((btn) => {
      btn.onclick = async () => {
        const target = btn.dataset.removeBrand.toLowerCase();
        const next = customEditable.filter((x) => (x.name || "").toLowerCase() !== target);
        try {
          await persistCustom(next);
          toast(`Removed "${btn.dataset.removeBrand}"`, "ok");
        } catch (err) { toast(err.message, "err"); }
      };
    });

    $("#discoverBrandsBtn").onclick = async () => {
      const btn = $("#discoverBrandsBtn");
      btn.disabled = true; btn.textContent = "Discovering...";
      try {
        const res = await api(`/api/stocks/${encodeURIComponent(s.symbol)}/products/discover`, { method: "POST" });
        if (res.mode === "prompt_only") {
          $("#brandDiscoverBox").innerHTML = `<div class="muted mb-8" style="font-size:12px">${esc(res.message)}</div><div class="prompt-box" style="max-height:140px">${esc(res.prompt)}</div>`;
        } else {
          toast(`Added ${(res.items || []).length} brand/product items via ${res.provider}`, "ok");
          s.products_portfolio = res.portfolio;
          s.custom_products = (res.portfolio?.items || []).filter((x) => x.source === "Custom" || x.source === "AI");
          clearTypeaheadCache();
          renderDrawerProductsTab(s);
        }
      } catch (err) {
        toast(`AI brand lookup failed: ${err.message}`, "err");
      } finally {
        btn.disabled = false; btn.textContent = "✦ Discover via AI";
      }
    };
  }

  function caBadgeClass(cat) {
    const c = (cat || "").toLowerCase();
    if (c.includes("bonus") && !c.includes("split / bonus")) return "tag-good";
    if (c.includes("split")) return "tag-info";
    if (c.includes("demerger") || c.includes("right")) return "tag-warn";
    if (c.includes("buyback")) return "tag-good";
    return "tag-info";
  }

  function svgDividendChart(annual) {
    if (!annual || !annual.length) {
      return `<div class="muted" style="padding:28px 0;text-align:center;">No dividend history recorded yet. Click <strong>↻ Refresh</strong> in the header to load NSE + Yahoo Finance data.</div>`;
    }
    const W = 720, H = 190, padL = 48, padR = 16, padT = 20, padB = 26;
    const maxV = Math.max(1, ...annual.map((r) => Number(r.dividend) || 0)) * 1.18;
    const yOf = (v) => padT + (1 - v / maxV) * (H - padT - padB);
    const yZero = yOf(0);
    const step = (W - padL - padR) / annual.length;
    const barW = Math.min(34, step * 0.62);

    const bars = annual.map((r, i) => {
      const val = Number(r.dividend) || 0;
      const cx = padL + i * step + step / 2;
      const y = yOf(val);
      const h = Math.max(2, yZero - y);
      return `<rect x="${(cx - barW / 2).toFixed(1)}" y="${y.toFixed(1)}" width="${barW.toFixed(1)}" height="${h.toFixed(1)}" rx="3" fill="var(--green)" opacity="0.88"><title>${esc(r.year)}: ₹${val.toFixed(2)}/share</title></rect>
        <text x="${cx.toFixed(1)}" y="${(y - 5).toFixed(1)}" text-anchor="middle" fill="var(--text)" font-size="10" font-weight="600">₹${val.toFixed(val >= 10 ? 0 : 1)}</text>
        <text x="${cx.toFixed(1)}" y="${H - 8}" text-anchor="middle" fill="var(--text-muted)" font-size="10.5">${esc(r.year)}</text>`;
    }).join("");

    const ticks = [0, maxV / 2, maxV].map((v) => {
      const y = yOf(v);
      return `<text x="${padL - 6}" y="${y + 3}" text-anchor="end" fill="var(--text-dim)" font-size="10">₹${Math.round(v)}</text>
        <line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="var(--border)" stroke-width="0.7"/>`;
    }).join("");

    return `<svg viewBox="0 0 ${W} ${H}" width="100%" height="190">${ticks}${bars}</svg>`;
  }

  function renderDrawerActionsTab(s) {
    const dh = s.dividend_history || {};
    const annual = dh.annual || [];
    const payouts = dh.payouts || [];
    const actions = s.corporate_actions || [];
    const mult = dh.cumulative_split_bonus_multiplier || 1;

    const actionsHtml = actions.length ? `
      <div class="table-wrap">
        <table class="data-table compact">
          <thead><tr><th>Ex-Date</th><th>Type</th><th>Ratio / Detail</th><th>Description</th><th>Source</th></tr></thead>
          <tbody>
            ${actions.map((a) => `
              <tr>
                <td style="white-space:nowrap">${esc(a.date || "—")}</td>
                <td><span class="tag ${caBadgeClass(a.category)}">${esc(a.category)}</span></td>
                <td><strong>${esc(a.detail || (a.multiplier ? `${a.multiplier}x` : "—"))}</strong></td>
                <td class="muted">${esc(a.subject || "")}</td>
                <td><span class="badge-exchange">${esc(a.source || "—")}</span></td>
              </tr>
            `).join("")}
          </tbody>
        </table>
      </div>
    ` : `<div class="muted" style="padding:12px 0;">No bonus shares, stock splits, demergers, buybacks, or rights issues found (or click <strong>↻ Refresh</strong> to fetch official NSE corporate actions).</div>`;

    const payoutsHtml = payouts.length ? `
      <div class="table-wrap">
        <table class="data-table compact">
          <thead><tr><th>Ex-Date</th><th class="num">Amount (₹/sh)</th><th>Type</th><th>Subject</th><th>Source</th></tr></thead>
          <tbody>
            ${payouts.map((p) => `
              <tr>
                <td style="white-space:nowrap">${esc(p.date || "—")}</td>
                <td class="num"><strong>₹${fmtNum(p.amount, 2)}</strong></td>
                <td><span class="tag tag-good">${esc(p.subtype || "Dividend")}</span></td>
                <td class="muted">${esc(p.subject || "")}</td>
                <td><span class="badge-exchange">${esc(p.source || "")}</span></td>
              </tr>
            `).join("")}
          </tbody>
        </table>
      </div>
    ` : `<div class="muted" style="padding:12px 0;">No historical dividend payouts recorded.</div>`;

    $("#dtab-actions").innerHTML = `
      <div class="metrics-grid mb-16">
        <div class="metric-box"><div class="ml">Dividend Yield</div><div class="mv" style="color:var(--green)">${fmtNum(s.dividend_yield, 2, "%")}</div></div>
        <div class="metric-box"><div class="ml">5Y Avg Yield</div><div class="mv">${fmtNum(s.dividend_yield_5y_avg, 2, "%")}</div></div>
        <div class="metric-box"><div class="ml">Annual Payout</div><div class="mv">${s.dividend_rate != null ? fmtInr(s.dividend_rate, 2) : "—"}</div></div>
        <div class="metric-box"><div class="ml">Payout Ratio</div><div class="mv">${fmtNum(s.payout_ratio, 1, "%")}</div></div>
        <div class="metric-box"><div class="ml">Dividend Streak</div><div class="mv">${s.dividend_streak_years ? `${s.dividend_streak_years} yrs` : "—"}</div></div>
        <div class="metric-box"><div class="ml">5Y Div Growth</div><div class="mv">${fmtNum(s.dividend_growth_5y, 1, "%")}</div></div>
        <div class="metric-box"><div class="ml">Ex-Dividend Date</div><div class="mv" style="font-size:13px">${esc(s.ex_dividend_date || "—")}</div></div>
        <div class="metric-box"><div class="ml">Face Value</div><div class="mv">${s.face_value != null ? `₹${s.face_value}` : "—"}</div></div>
      </div>

      ${mult > 1 ? `<div class="card mb-16" style="padding:10px 14px;border-left:3px solid var(--indigo);display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">
        <span><strong>Long-Term Share Multiplier:</strong> 1 historical share became <strong style="color:var(--indigo)">${mult.toLocaleString("en-IN")} shares</strong> via splits &amp; bonuses</span>
        <span class="muted" style="font-size:12px">Last action: ${esc(s.last_split_factor || "—")} (${esc(s.last_split_date || "—")})</span>
      </div>` : ""}

      <div class="card mb-16">
        <div class="card-header"><h4>Annual Dividend Per Share (₹, split-adjusted)</h4><span class="muted" style="font-size:11.5px">${dh.total_payouts_recorded || 0} payouts recorded</span></div>
        ${svgDividendChart(annual)}
      </div>

      <div class="card mb-16">
        <div class="card-header"><h4>Bonus Shares, Stock Splits, Demergers, Buybacks &amp; Rights</h4><span class="muted" style="font-size:11.5px">${actions.length} events</span></div>
        ${actionsHtml}
        <div class="muted" style="font-size:11px;margin-top:8px;">Note: Official <strong>NSE</strong> corporate actions distinguish Bonus vs Stock Split vs Demerger. Older pre-NSE history from <strong>yfinance</strong> lumps splits &amp; bonuses together (shown as <em>Split / Bonus (yf)</em>).</div>
      </div>

      <div class="card">
        <div class="card-header"><h4>Recent Dividend Payout History</h4></div>
        ${payoutsHtml}
      </div>
    `;
  }

  let caCategoryFilter = "";
  async function loadCorporateActions(cat = caCategoryFilter) {
    caCategoryFilter = cat;
    try {
      const qs = cat ? `?category=${encodeURIComponent(cat)}` : "";
      const data = await api(`/api/corporate-actions${qs}`);
      $("#caKpiBonus").textContent = data.counts.bonus || 0;
      $("#caKpiSplit").textContent = data.counts.split || 0;
      $("#caKpiDemerger").textContent = data.counts.demerger || 0;
      $("#caKpiOther").textContent = (data.counts.buyback || 0) + (data.counts.rights || 0);
      $("#caKpiDivPayers").textContent = (data.dividend_leaders || []).length;

      const dBody = $("#caDivTable tbody");
      if (!(data.dividend_leaders || []).length) {
        dBody.innerHTML = `<tr><td colspan="10" class="muted" style="text-align:center;padding:24px;">No dividend data cached yet. Click <strong>↻ Refresh All Tracked Stocks</strong> above to populate NSE + yfinance corporate actions.</td></tr>`;
      } else {
        dBody.innerHTML = data.dividend_leaders.map((s) => `
          <tr onclick="openStock('${esc(s.symbol)}')">
            <td><div class="sym-cell"><span class="sym-code">${esc(s.symbol)}</span><span class="sym-name">${esc(s.name)}</span></div></td>
            <td class="num">${fmtInr(s.cmp)}</td>
            <td class="num"><strong style="color:var(--green)">${fmtNum(s.dividend_yield, 2, "%")}</strong></td>
            <td class="num">${fmtNum(s.dividend_yield_5y_avg, 2, "%")}</td>
            <td class="num">${s.dividend_rate != null ? fmtInr(s.dividend_rate, 2) : "—"}</td>
            <td class="num">${fmtNum(s.payout_ratio, 1, "%")}</td>
            <td class="num">${s.dividend_streak_years ? `${s.dividend_streak_years}y` : "—"}</td>
            <td class="num">${fmtNum(s.dividend_growth_5y, 1, "%")}</td>
            <td class="muted">${esc(s.ex_dividend_date || "—")}</td>
            <td class="muted">${s.last_split_factor ? `${esc(s.last_split_factor)} (${esc((s.last_split_date || "").slice(0, 4))})` : "—"}</td>
          </tr>
        `).join("");
      }

      const eBody = $("#caEventsTable tbody");
      if (!(data.events || []).length) {
        eBody.innerHTML = `<tr><td colspan="6" class="muted" style="text-align:center;padding:24px;">No matching corporate actions found. Click <strong>↻ Refresh All Tracked Stocks</strong> to load live NSE data.</td></tr>`;
      } else {
        eBody.innerHTML = data.events.map((e) => `
          <tr onclick="openStock('${esc(e.symbol)}')">
            <td style="white-space:nowrap">${esc(e.date || "—")}</td>
            <td><strong>${esc(e.symbol)}</strong></td>
            <td><span class="tag ${caBadgeClass(e.category)}">${esc(e.category)}</span></td>
            <td><strong>${esc(e.detail || (e.multiplier ? `${e.multiplier}x` : "—"))}</strong></td>
            <td class="muted">${esc(e.subject || "")}</td>
            <td><span class="badge-exchange">${esc(e.source || "")}</span></td>
          </tr>
        `).join("");
      }
    } catch (err) {
      toast(`Corporate actions error: ${err.message}`, "err");
    }
  }

  function renderDrawerAiTab(s) {
    const memos = s.ai_research || [];
    const memosHtml = memos.length ? memos.map((m) => `
      <div class="memo-card">
        <div class="card-header" style="margin-bottom:4px;">
          <div>
            <strong>${esc(m.verdict || "Research Memo")}</strong>
            ${m.conviction ? `<span class="tag tag-info">${esc(m.conviction)} Conviction</span>` : ""}
          </div>
          <span class="muted" style="font-size:11.5px">${esc(m.provider)} · ${esc(m.model)} · ${esc((m.created_at || "").slice(0, 10))}</span>
        </div>
        <div class="memo-ratings">
          ${m.moat_rating ? `<span class="tag tag-good">Moat ${m.moat_rating}/5</span>` : ""}
          ${m.management_rating ? `<span class="tag tag-good">Mgmt ${m.management_rating}/5</span>` : ""}
          ${m.growth_runway_rating ? `<span class="tag tag-info">Runway ${m.growth_runway_rating}/5</span>` : ""}
          ${m.risk_rating ? `<span class="tag tag-warn">Risk ${m.risk_rating}/5</span>` : ""}
        </div>
        <div class="memo-md">${renderMarkdown(m.content_markdown)}</div>
      </div>
    `).join("") : `<div class="muted mb-12">No AI memos generated for ${esc(s.symbol)} yet.</div>`;

    $("#dtab-ai").innerHTML = `
      <div class="card mb-16">
        <div class="card-header">
          <h4>Run Qualitative AI Deep-Dive</h4>
          <span class="tag ${state.aiConfigured ? "tag-good" : "tag-warn"}">${state.aiConfigured ? `Provider: ${esc(state.aiProvider.toUpperCase())}` : "No API Key — Prompt Mode"}</span>
        </div>
        <p class="muted mb-12">Generates a structured memo evaluating economic moat, 5–10Y India growth runway, management governance, bear case, and concall questions.</p>
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <button class="btn btn-primary" id="runAiMemoBtn">✦ Generate AI Research Memo</button>
          <button class="btn btn-outline" id="copyPromptBtn">Copy Structured Prompt</button>
          <button class="btn btn-outline" onclick="switchView('settings');closeDrawer();">Configure AI Provider</button>
        </div>
      </div>
      <div id="aiMemoArea">${memosHtml}</div>
      <div class="card mt-16">
        <h4 class="mb-8">Ready-to-Use Research Prompt (Works with Any AI)</h4>
        <div class="prompt-box" id="rawPromptBox">${esc(s.research_prompt || "")}</div>
      </div>
    `;

    $("#copyPromptBtn").onclick = async () => {
      try {
        await navigator.clipboard.writeText(s.research_prompt || "");
        toast("Research prompt copied to clipboard!", "ok");
      } catch {
        toast("Select and copy the prompt box manually.", "info");
      }
    };

    $("#runAiMemoBtn").onclick = async () => {
      const btn = $("#runAiMemoBtn");
      btn.disabled = true; btn.textContent = "Analyzing...";
      try {
        const res = await api(`/api/stocks/${encodeURIComponent(s.symbol)}/ai-research`, { method: "POST", body: JSON.stringify({}) });
        if (res.mode === "prompt_only") {
          toast(res.message, "info");
        } else {
          toast(`AI memo generated via ${res.provider}!`, "ok");
          const updated = await api(`/api/stocks/${encodeURIComponent(s.symbol)}`);
          state.currentStock = updated;
          renderDrawerAiTab(updated);
        }
      } catch (err) {
        toast(`AI Research error: ${err.message}`, "err");
      } finally {
        btn.disabled = false; btn.textContent = "✦ Generate AI Research Memo";
      }
    };
  }
  window.closeDrawer = closeDrawer;

  // ---------- Watchlists ----------
  async function ensureWatchlistsLoaded() {
    const res = await api("/api/watchlists");
    state.watchlists = res.items || [];
  }

  async function loadWatchlists() {
    try {
      await ensureWatchlistsLoaded();
      const box = $("#watchlistsContainer");
      if (!state.watchlists.length) {
        box.innerHTML = `<div class="muted">No watchlists yet.</div>`;
        return;
      }
      box.innerHTML = state.watchlists.map((wl) => `
        <div class="wl-card">
          <div class="wl-header">
            <div>
              <h3>${esc(wl.name)} <span class="muted" style="font-weight:400;font-size:12.5px">(${wl.count} stocks)</span></h3>
              <div class="muted" style="font-size:12px">${esc(wl.description || "")}</div>
            </div>
            <button class="btn btn-sm btn-danger" onclick="deleteWatchlist(${wl.id})">Delete</button>
          </div>
          ${wl.items.length ? `
            <div class="table-wrap">
              <table class="data-table compact">
                <thead><tr><th>Symbol</th><th>Sector</th><th class="num">CMP</th><th class="num">Target</th><th class="num">Score</th><th>Grade</th><th>Notes</th><th></th></tr></thead>
                <tbody>
                  ${wl.items.map((i) => `
                    <tr>
                      <td onclick="openStock('${esc(i.symbol)}')" style="cursor:pointer"><strong>${esc(i.symbol)}</strong><div class="sym-name">${esc(i.name || "")}</div></td>
                      <td class="muted">${esc(i.sector || "—")}</td>
                      <td class="num">${fmtInr(i.cmp)}</td>
                      <td class="num">${i.target_price ? fmtInr(i.target_price) : "—"}</td>
                      <td class="num" style="color:${scoreColor(i.total_score || 0)};font-weight:700">${fmtNum(i.total_score, 1)}</td>
                      <td>${i.grade ? `<span class="grade-pill ${gradeClass(i.grade)}">${esc(i.grade)}</span>` : "—"}</td>
                      <td class="muted">${esc(i.notes || "")}</td>
                      <td><button class="btn btn-sm btn-outline" onclick="removeWlItem(${wl.id}, '${esc(i.symbol)}')">Remove</button></td>
                    </tr>
                  `).join("")}
                </tbody>
              </table>
            </div>
          ` : `<div class="muted" style="padding:10px 0;">Empty watchlist — open any stock and click <strong>+ Watchlist</strong>.</div>`}
        </div>
      `).join("");
    } catch (err) {
      toast(`Watchlist error: ${err.message}`, "err");
    }
  }

  window.deleteWatchlist = async (id) => {
    await api(`/api/watchlists/${id}`, { method: "DELETE" });
    toast("Watchlist deleted", "ok");
    loadWatchlists();
  };
  window.removeWlItem = async (id, sym) => {
    await api(`/api/watchlists/${id}/items/${encodeURIComponent(sym)}`, { method: "DELETE" });
    toast(`Removed ${sym}`, "ok");
    loadWatchlists();
  };

  // ---------- Scan & Import ----------
  window.startQuickScan = async (universe, limit = null, symbols = null) => {
    try {
      const payload = { universe };
      if (limit) payload.limit = Number(limit);
      if (symbols) payload.symbols = symbols;
      const res = await api("/api/scan/start", { method: "POST", body: JSON.stringify(payload) });
      if (!res.started) {
        toast(res.reason || "Scan already running", "info");
        return;
      }
      toast(`Started scanning ${res.universe} (${res.total} symbols)`, "ok");
      state.wasScanning = true;
      ensureScanPolling();
    } catch (err) {
      toast(`Failed to start scan: ${err.message}`, "err");
    }
  };

  function updateScanBanner(s) {
    const banner = $("#scanBanner");
    if (s.running) {
      banner.classList.remove("hidden");
      $("#scanBannerTitle").textContent = `Scanning ${s.universe} (${s.current_symbol || "..."})`;
      $("#scanBannerMeta").textContent = `${s.completed} / ${s.total} · ${s.succeeded} ok · ${s.failed} failed`;
      $("#scanProgressFill").style.width = `${s.progress_pct || 0}%`;
    } else {
      banner.classList.add("hidden");
      if (state.wasScanning) {
        state.wasScanning = false;
        toast(`Scan finished: ${s.succeeded} succeeded, ${s.failed} failed`, s.failed > 0 && s.succeeded === 0 ? "err" : "ok");
        clearTypeaheadCache();
        if (state.view === "overview") loadOverview();
        if (state.view === "screener") loadScreener();
        if (state.view === "corporate-actions") loadCorporateActions();
        if (state.view === "import") loadSchedulerStatus();
      }
    }
  }

  function ensureScanPolling() {
    if (state.scanPollTimer) return;
    state.scanPollTimer = setInterval(async () => {
      try {
        const s = await api("/api/scan/status");
        updateScanBanner(s);
        if (!s.running) {
          clearInterval(state.scanPollTimer);
          state.scanPollTimer = null;
        }
      } catch { /* ignore */ }
    }, 1800);
  }

  async function uploadScreenerFile(file) {
    if (!file) return;
    const enrich = $("#enrichAfterUpload").checked;
    const fd = new FormData();
    fd.append("file", file);
    $("#uploadResult").innerHTML = `<div class="muted">Uploading &amp; scoring ${esc(file.name)}...</div>`;
    try {
      const res = await api(`/api/upload/screener?enrich=${enrich}`, { method: "POST", body: fd });
      const mapped = Object.keys(res.columns_mapped || {}).join(", ");
      $("#uploadResult").innerHTML = `
        <div class="memo-card" style="padding:12px;border-left:3px solid var(--green)">
          <strong>✓ Imported ${res.rows_saved} stocks</strong> (${esc(res.format_detected)})<br/>
          <span class="muted" style="font-size:12px">Mapped fields: ${esc(mapped || "Data Sheet rows")}</span>
          ${res.enrich_started ? `<div class="tag tag-info mt-12">Live yfinance enrichment started in background</div>` : ""}
        </div>`;
      toast(`Imported ${res.rows_saved} stocks from ${file.name}`, "ok");
      if (res.enrich_started) { state.wasScanning = true; ensureScanPolling(); }
      loadImportLogs();
      loadOverview();
    } catch (err) {
      $("#uploadResult").innerHTML = `<div class="tag tag-flag">${esc(err.message)}</div>`;
      toast(`Upload failed: ${err.message}`, "err");
    }
  }

  // ---------- Auto-Refresh Scheduler ----------
  async function loadSchedulerStatus() {
    try {
      const s = await api("/api/scheduler/status");
      const badge = $("#schedMarketBadge");
      badge.textContent = s.market_status_label || "—";
      badge.className = `tag ${s.is_market_open_now ? "tag-good" : (s.is_market_open_day ? "tag-info" : "tag-warn")}`;
      $("#schedClockText").textContent = s.now_display || "";
      $("#schedNextRunText").textContent = s.next_run ? s.next_run.display : (s.config?.enabled ? "No upcoming run in 14d" : "Scheduler paused");

      const slotsWrap = $("#schedTodaySlots");
      if (!(s.today_slots || []).length) {
        slotsWrap.innerHTML = `<span class="muted" style="font-size:12px">No slots scheduled today</span>`;
      } else {
        slotsWrap.innerHTML = s.today_slots.map((sl) => `
          <span class="slot-pill slot-${esc(sl.status)}" title="${esc(sl.label)} — ${esc(sl.status)}">${esc(sl.display_time)} ${sl.kind === "daily" ? "(Daily)" : ""} · ${esc(sl.status)}</span>
        `).join("");
      }

      const cfg = s.config || {};
      $("#schedEnabled").checked = Boolean(cfg.enabled);
      $("#schedIntradayEnabled").checked = Boolean(cfg.intraday_enabled);
      $("#schedDailyEnabled").checked = Boolean(cfg.daily_enabled);
      $("#schedDailyMktOnly").checked = Boolean(cfg.daily_market_days_only);
      $("#schedClearCache").checked = Boolean(cfg.clear_chart_cache);
      $("#schedTarget").value = cfg.target || "tracked";
      $("#schedIntradayTimes").value = (cfg.intraday_times || ["10:00", "12:00", "15:00"]).join(", ");
      $("#schedDailyTime").value = cfg.daily_time || "16:00";
      $("#schedHookToken").value = cfg.hook_token || "";
      $("#schedHolidays").value = (cfg.holidays || []).join(", ");

      const tbody = $("#schedLogsTable tbody");
      const logs = s.recent_logs || [];
      if (!logs.length) {
        tbody.innerHTML = `<tr><td colspan="7" class="muted" style="text-align:center;padding:18px;">No scheduled or on-demand refresh runs recorded yet.</td></tr>`;
      } else {
        tbody.innerHTML = logs.map((l) => {
          const fm = freshnessMeta(l.started_at);
          const stCls = l.status === "completed" ? "tag-good" : (l.status === "running" ? "tag-info" : (l.status === "skipped" ? "tag-warn" : "tag-flag"));
          return `<tr>
            <td style="white-space:nowrap" title="${esc(fm.full)}">${esc(fm.full)}</td>
            <td><span class="badge-exchange">${esc(l.trigger_type)}</span></td>
            <td>${esc(l.slot_label || "—")}</td>
            <td class="muted">${esc(l.target || "—")}</td>
            <td class="num">${l.succeeded ?? 0} / ${l.failed ?? 0}</td>
            <td><span class="tag ${stCls}">${esc(l.status)}</span></td>
            <td class="muted" style="font-size:11.5px">${esc(l.message || "")}</td>
          </tr>`;
        }).join("");
      }

      // Sync sidebar pill too
      const sp = $("#sidebarSchedStatus");
      if (sp) {
        if (!cfg.enabled) sp.innerHTML = `<span class="dot dot-muted"></span><span>Sched: Paused</span>`;
        else if (s.is_market_open_now) sp.innerHTML = `<span class="dot dot-green"></span><span>Mkt Open · ${esc(s.next_run?.time || "—")}</span>`;
        else sp.innerHTML = `<span class="dot dot-green" style="background:var(--primary);box-shadow:none;"></span><span>Next: ${esc(s.next_run?.time || "—")} IST</span>`;
      }
    } catch (err) {
      toast(`Scheduler status error: ${err.message}`, "err");
    }
  }

  async function loadImportLogs() {
    try {
      const res = await api("/api/upload/logs");
      const tbody = $("#importLogsTable tbody");
      if (!res.items.length) {
        tbody.innerHTML = `<tr><td colspan="6" class="muted" style="text-align:center;padding:18px;">No Screener.in files uploaded yet.</td></tr>`;
        return;
      }
      tbody.innerHTML = res.items.map((l) => `
        <tr>
          <td class="muted">${esc((l.created_at || "").replace("T", " ").slice(0, 16))}</td>
          <td><strong>${esc(l.filename)}</strong></td>
          <td><span class="tag tag-info">${esc(l.format_detected)}</span></td>
          <td class="num">${l.rows_processed}</td>
          <td class="num">${l.rows_matched}</td>
          <td class="muted" style="font-size:11.5px">${esc(Object.keys(l.summary?.columns_mapped || {}).slice(0, 10).join(", ") || l.summary?.note || "")}</td>
        </tr>
      `).join("");
    } catch (err) {
      toast(`Import logs error: ${err.message}`, "err");
    }
  }

  // ---------- AI Hub ----------
  async function loadAiHub() {
    try {
      const [stocksRes, memosRes] = await Promise.all([api("/api/stocks?limit=200"), api("/api/ai-research")]);
      $("#aiHubStockSelect").innerHTML = `<option value="">Select a tracked stock...</option>` +
        stocksRes.items.map((s) => `<option value="${esc(s.symbol)}">${esc(s.symbol)} — ${esc(s.name)} (Score ${fmtNum(s.total_score, 1)})</option>`).join("");

      const list = $("#aiHubList");
      if (!memosRes.items.length) {
        list.innerHTML = `<div class="card muted" style="text-align:center;padding:30px;">No AI memos saved yet. Select any stock above or open a stock drawer → AI Research tab.</div>`;
        return;
      }
      list.innerHTML = memosRes.items.map((m) => `
        <div class="memo-card">
          <div class="card-header">
            <div style="cursor:pointer" onclick="openStock('${esc(m.symbol)}')">
              <strong>${esc(m.symbol)}</strong> — ${esc(m.name || "")}
              ${m.verdict ? `<span class="tag tag-good">${esc(m.verdict)}</span>` : ""}
              ${m.conviction ? `<span class="tag tag-info">${esc(m.conviction)}</span>` : ""}
            </div>
            <span class="muted" style="font-size:11.5px">${esc(m.provider)} · ${esc((m.created_at || "").slice(0, 10))}</span>
          </div>
          <div class="memo-ratings">
            ${m.moat_rating ? `<span class="tag tag-good">Moat ${m.moat_rating}/5</span>` : ""}
            ${m.management_rating ? `<span class="tag tag-good">Mgmt ${m.management_rating}/5</span>` : ""}
            ${m.growth_runway_rating ? `<span class="tag tag-info">Runway ${m.growth_runway_rating}/5</span>` : ""}
            ${m.risk_rating ? `<span class="tag tag-warn">Risk ${m.risk_rating}/5</span>` : ""}
          </div>
          <div class="memo-md">${renderMarkdown((m.content_markdown || "").slice(0, 900) + ((m.content_markdown || "").length > 900 ? "\n\n*...click stock symbol to read full memo*" : ""))}</div>
        </div>
      `).join("");
    } catch (err) {
      toast(`AI Hub error: ${err.message}`, "err");
    }
  }

  // ---------- Settings ----------
  async function loadSettings() {
    try {
      const res = await api("/api/settings");
      state.weights = { ...res.weights };
      state.defaultWeights = { ...res.default_weights };
      renderWeightSliders();

      const ai = res.ai || {};
      $("#aiProviderSelect").value = ai.provider || "none";
      $("#cfgGeminiKey").value = ai.gemini_api_key || "";
      $("#cfgGeminiModel").value = ai.gemini_model || "gemini-2.5-flash";
      $("#cfgOpenaiKey").value = ai.openai_api_key || "";
      $("#cfgOpenaiModel").value = ai.openai_model || "gpt-4o-mini";
      $("#cfgOpenaiUrl").value = ai.openai_base_url || "https://api.openai.com/v1";
      $("#cfgAnthropicKey").value = ai.anthropic_api_key || "";
      $("#cfgAnthropicModel").value = ai.anthropic_model || "claude-3-5-sonnet-20241022";
      $("#cfgOllamaUrl").value = ai.ollama_base_url || "http://localhost:11434";
      $("#cfgOllamaModel").value = ai.ollama_model || "llama3.1";
      toggleAiCfgGroups();
    } catch (err) {
      toast(`Settings error: ${err.message}`, "err");
    }
  }

  function renderWeightSliders() {
    const labels = [
      ["growth", "Growth (CAGRs & YoY)"],
      ["profitability", "Profitability & Moat"],
      ["health", "Financial Health"],
      ["valuation", "Valuation (PE / PEG)"],
      ["momentum", "Market Structure / Timing"],
    ];
    $("#weightsSliders").innerHTML = labels.map(([k, lbl]) => `
      <div class="slider-row">
        <span>${lbl}</span>
        <input type="range" min="0" max="60" step="1" value="${Math.round(state.weights[k] ?? 0)}" data-wk="${k}" />
        <strong class="num" id="wval-${k}">${Math.round(state.weights[k] ?? 0)}%</strong>
      </div>
    `).join("");

    const updateSum = () => {
      let sum = 0;
      $$("[data-wk]").forEach((el) => {
        const v = Number(el.value);
        state.weights[el.dataset.wk] = v;
        sum += v;
        $(`#wval-${el.dataset.wk}`).textContent = `${v}%`;
      });
      $("#weightsSumText").textContent = `${sum}% (auto-normalized to 100%)`;
    };
    $$("[data-wk]").forEach((el) => el.addEventListener("input", updateSum));
    updateSum();
  }

  function toggleAiCfgGroups() {
    const p = $("#aiProviderSelect").value;
    $$(".ai-cfg-group").forEach((g) => g.classList.toggle("hidden", g.dataset.provider !== p));
  }

  // ---------- Reusable Typeahead Search (AbortController + Client Cache) ----------
  const _taCache = new Map();
  const _TA_CACHE_TTL_MS = 60000;
  const _TA_CACHE_MAX = 120;

  function clearTypeaheadCache() {
    _taCache.clear();
  }

  function highlightMatch(text, query) {
    const safe = esc(text || "");
    const q = (query || "").trim();
    if (!q) return safe;
    const escapedQ = q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    return safe.replace(new RegExp(`(${escapedQ})`, "ig"), '<mark class="ta-mark">$1</mark>');
  }

  function attachTypeahead(inputEl, opts) {
    if (!inputEl) return null;
    const anchor = inputEl.closest(".ta-anchor") || inputEl.parentElement;
    const menu = document.createElement("div");
    menu.className = "ta-menu hidden";
    menu.setAttribute("role", "listbox");
    anchor.appendChild(menu);

    let items = [];
    let activeIdx = -1;
    let debounceTimer = null;
    let reqSeq = 0;
    let abortCtrl = null;

    const getQuery = () => (opts.getQuery ? opts.getQuery(inputEl.value) : inputEl.value.trim());

    const close = () => {
      menu.classList.add("hidden");
      activeIdx = -1;
    };

    const render = (list, query) => {
      items = list || [];
      activeIdx = items.length ? 0 : -1;
      if (!items.length) {
        menu.innerHTML = `<div class="ta-empty">No matching stocks found</div>`;
        const rect = inputEl.getBoundingClientRect();
      const spaceBelow = window.innerHeight - rect.bottom;
      menu.classList.toggle("ta-up", spaceBelow < 220 && rect.top > spaceBelow);
      menu.classList.remove("hidden");
        return;
      }
      menu.innerHTML = items.map((s, idx) => {
        const badge = s.in_db && s.grade
          ? `<span class="muted">${fmtInr(s.cmp, 0)}</span><span class="grade-pill ${gradeClass(s.grade)}">${esc(s.grade)}</span>`
          : `<span class="badge-exchange">NSE</span>`;
        const sub = [s.name, s.sector].filter(Boolean).join(" · ");
        const brandHit = s.matched_brand ? `<span class="tag tag-good" style="margin-top:2px;width:fit-content;">Brand: ${highlightMatch(s.matched_brand, query)}</span>` : "";
        return `<div class="ta-item${idx === activeIdx ? " active" : ""}" data-idx="${idx}" role="option">
          <div class="ta-item-main">
            <span class="ta-sym">${highlightMatch(s.symbol, query)}</span>
            <span class="ta-name">${highlightMatch(sub, query)}</span>
            ${brandHit}
          </div>
          <div class="ta-item-meta">${badge}</div>
        </div>`;
      }).join("");
      const rect = inputEl.getBoundingClientRect();
      const spaceBelow = window.innerHeight - rect.bottom;
      menu.classList.toggle("ta-up", spaceBelow < 220 && rect.top > spaceBelow);
      menu.classList.remove("hidden");

      menu.querySelectorAll(".ta-item").forEach((el) => {
        el.addEventListener("mousedown", (e) => {
          e.preventDefault(); // keep focus cleanly without premature blur
          const picked = items[Number(el.dataset.idx)];
          if (picked) {
            opts.onSelect(picked, inputEl);
            close();
          }
        });
      });
    };

    const updateActive = () => {
      const els = menu.querySelectorAll(".ta-item");
      els.forEach((el, i) => el.classList.toggle("active", i === activeIdx));
      if (els[activeIdx]) els[activeIdx].scrollIntoView({ block: "nearest" });
    };

    const fetchSuggestions = async () => {
      const query = getQuery();
      if (!query || query.length < (opts.minChars || 1)) {
        if (abortCtrl) { abortCtrl.abort(); abortCtrl = null; }
        close();
        return;
      }
      const scope = opts.scope || "all";
      const cacheKey = `${scope}:${query.toLowerCase()}`;
      const hit = _taCache.get(cacheKey);
      if (hit && (Date.now() - hit.ts) < _TA_CACHE_TTL_MS) {
        let list = hit.items;
        if (opts.filterItems) list = opts.filterItems(list, inputEl.value);
        render(list, query);
        return;
      }

      if (abortCtrl) abortCtrl.abort();
      abortCtrl = new AbortController();
      const seq = ++reqSeq;
      try {
        const data = await api(
          `/api/search?q=${encodeURIComponent(query)}&scope=${encodeURIComponent(scope)}&limit=10`,
          { signal: abortCtrl.signal }
        );
        if (seq !== reqSeq) return;
        const rawList = data.items || [];
        if (_taCache.size >= _TA_CACHE_MAX) _taCache.clear();
        _taCache.set(cacheKey, { ts: Date.now(), items: rawList });
        let list = rawList;
        if (opts.filterItems) list = opts.filterItems(list, inputEl.value);
        render(list, query);
      } catch (err) {
        if (err && err.name === "AbortError") return;
        if (seq === reqSeq) close();
      }
    };

    inputEl.addEventListener("input", () => {
      clearTimeout(debounceTimer);
      debounceTimer = setTimeout(fetchSuggestions, 60);
    });

    inputEl.addEventListener("focus", () => {
      if (getQuery().length >= (opts.minChars || 1)) fetchSuggestions();
    });

    inputEl.addEventListener("blur", () => {
      setTimeout(close, 120);
    });

    inputEl.addEventListener("keydown", (e) => {
      const isOpen = !menu.classList.contains("hidden") && items.length > 0;
      if (e.key === "ArrowDown") {
        if (!isOpen) return;
        e.preventDefault();
        activeIdx = (activeIdx + 1) % items.length;
        updateActive();
      } else if (e.key === "ArrowUp") {
        if (!isOpen) return;
        e.preventDefault();
        activeIdx = (activeIdx - 1 + items.length) % items.length;
        updateActive();
      } else if (e.key === "Escape") {
        if (isOpen) { e.preventDefault(); e.stopPropagation(); close(); }
      } else if (e.key === "Enter") {
        if (isOpen && activeIdx >= 0 && items[activeIdx]) {
          e.preventDefault();
          e.stopImmediatePropagation();
          opts.onSelect(items[activeIdx], inputEl);
          close();
        }
      }
    });

    return { close };
  }

  // ---------- Event Wiring ----------
  function bindEvents() {
    $$(".nav-item").forEach((b) => b.addEventListener("click", () => switchView(b.dataset.view)));
    $$(".mnav-item").forEach((b) => b.addEventListener("click", () => switchView(b.dataset.view)));

    // Privacy data deletion & sign out
    $("#deleteAllDataBtn")?.addEventListener("click", async () => {
      if (!confirm("Permanently delete ALL watchlists, personal notes, AI memos, uploaded Screener files, and saved API keys?")) return;
      try {
        const res = await api("/api/privacy/delete-data", { method: "POST", body: JSON.stringify({ confirm: "DELETE" }) });
        toast(`Deleted personal data (${res.removed.watchlists} watchlists, ${res.removed.user_notes} notes, ${res.removed.ai_research} memos)`, "ok");
        loadOverview();
      } catch (err) { toast(err.message, "err"); }
    });
    $("#logoutBtn")?.addEventListener("click", async () => {
      await api("/api/auth/logout", { method: "POST" });
      location.reload();
    });

    $("#loginForm")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const errBox = $("#loginError");
      errBox.classList.add("hidden");
      try {
        await api("/api/auth/login", {
          method: "POST",
          body: JSON.stringify({ username: $("#loginUser").value.trim(), password: $("#loginPass").value }),
        });
        $("#authOverlay").classList.add("hidden");
        $("#logoutBtn")?.classList.remove("hidden");
        loadOverview();
      } catch (err) {
        errBox.textContent = err.message;
        errBox.classList.remove("hidden");
      }
    });

    // Theme toggle
    const savedTheme = localStorage.getItem("theme") || "dark";
    document.documentElement.dataset.theme = savedTheme;
    $("#themeLabel").textContent = savedTheme === "dark" ? "Light Mode" : "Dark Mode";
    $("#themeToggle").addEventListener("click", () => {
      const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
      document.documentElement.dataset.theme = next;
      localStorage.setItem("theme", next);
      $("#themeLabel").textContent = next === "dark" ? "Light Mode" : "Dark Mode";
    });

    // 1. Global search jump + typeahead (tracked DB + Nifty 500 NSE universe)
    attachTypeahead($("#globalSearch"), {
      scope: "all",
      onSelect: (picked, el) => {
        el.value = picked.symbol;
        if (picked.in_db) {
          openStock(picked.symbol);
        } else {
          switchView("import");
          $("#customSymbolsInput").value = picked.symbol;
          toast(`${picked.symbol} is not scanned yet — click Fetch Symbols to analyze it.`, "info");
        }
      },
    });
    $("#globalSearch").addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        const val = e.target.value.trim().toUpperCase();
        if (!val) return;
        switchView("screener");
        $("#fSearch").value = val;
        loadScreener();
      }
    });

    // 2. Screener filter search typeahead (tracked DB stocks only)
    attachTypeahead($("#fSearch"), {
      scope: "db",
      onSelect: (picked, el) => {
        el.value = picked.symbol;
        loadScreener();
      },
    });

    // 3. Scan & Import -> Scan specific NSE symbols multi-token typeahead
    attachTypeahead($("#customSymbolsInput"), {
      scope: "all",
      getQuery: (fullVal) => {
        const parts = fullVal.split(/[,\s;]+/);
        return (parts[parts.length - 1] || "").trim();
      },
      filterItems: (list, fullVal) => {
        const parts = fullVal.split(/[,\s;]+/).map((p) => p.trim().toUpperCase()).filter(Boolean);
        const endsWithSep = /[,\s;]$/.test(fullVal);
        const already = new Set(endsWithSep ? parts : parts.slice(0, -1));
        return list.filter((it) => !already.has(it.symbol.toUpperCase()));
      },
      onSelect: (picked, el) => {
        const val = el.value;
        const m = val.match(/^(.*[,\s;])\s*[^,\s;]*$/);
        const prefix = m ? m[1].replace(/[,\s;]+$/, "") + ", " : "";
        el.value = `${prefix}${picked.symbol}, `;
        el.focus();
      },
    });

    $("#topScanBtn").addEventListener("click", () => switchView("import"));
    $("#stopScanBtn").addEventListener("click", async () => {
      await api("/api/scan/stop", { method: "POST" });
      toast("Stopping scan after current batch...", "info");
    });

    // Market Trends controls
    $$("#trTfGroup [data-ttf]").forEach((b) => b.addEventListener("click", () => {
      $$("#trTfGroup [data-ttf]").forEach((x) => x.classList.toggle("active", x === b));
      trState.tf = b.dataset.ttf;
      loadTrends();
    }));
    $("#trSectorSelect")?.addEventListener("change", (e) => { trState.sector = e.target.value; loadTrends(); });
    $("#trCapSelect")?.addEventListener("change", (e) => { trState.cap = e.target.value; loadTrends(); });
    $("#trClearSectorBtn")?.addEventListener("click", () => { trState.sector = ""; loadTrends(); });
    $$("#trCatChips [data-tcat]").forEach((c) => c.addEventListener("click", () => {
      $$("#trCatChips [data-tcat]").forEach((x) => x.classList.toggle("active", x === c));
      trState.cat = c.dataset.tcat;
      loadTrends();
    }));
    $("#trRefreshBtn")?.addEventListener("click", async () => {
      try {
        const res = await api("/api/trends/refresh", { method: "POST" });
        if (!res.started) return toast(res.reason || "Already refreshing", "info");
        toast("Refreshing live trends & volume across all 500 stocks...", "ok");
        ensureTrendsPolling();
      } catch (err) { toast(err.message, "err"); }
    });

    // Screener controls
    $("#fApplyBtn").addEventListener("click", loadScreener);
    $("#fResetBtn").addEventListener("click", () => { resetFilterInputs(); loadScreener(); });
    $("#fSearch").addEventListener("keydown", (e) => { if (e.key === "Enter") loadScreener(); });
    $$(".chip-preset").forEach((c) => c.addEventListener("click", () => applyPreset(c.dataset.preset)));

    $$("#screenerTable th[data-sort]").forEach((th) => {
      th.addEventListener("click", () => {
        const col = th.dataset.sort;
        if (state.sortBy === col) state.sortDir = state.sortDir === "desc" ? "asc" : "desc";
        else { state.sortBy = col; state.sortDir = col === "symbol" ? "asc" : "desc"; }
        $$("#screenerTable th").forEach((x) => x.classList.remove("sorted-asc", "sorted-desc"));
        th.classList.add(state.sortDir === "asc" ? "sorted-asc" : "sorted-desc");
        loadScreener();
      });
    });

    // Drawer controls
    $("#closeDrawerBtn").addEventListener("click", closeDrawer);
    $("#drawerBackdrop").addEventListener("click", closeDrawer);
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeDrawer(); });
    $$(".dtab").forEach((t) => {
      t.addEventListener("click", () => {
        $$(".dtab").forEach((x) => x.classList.toggle("active", x === t));
        $$(".dtab-panel").forEach((p) => p.classList.toggle("active", p.id === `dtab-${t.dataset.dtab}`));
        const db = $(".drawer-body");
        if (db) db.scrollTop = 0;
        if (t.dataset.dtab === "chart" && state.currentStock && !state.chartData) {
          loadStockChart(state.currentStock.symbol, state.chartTf, false);
        }
        if (t.dataset.dtab === "shareholding" && state.currentStock && !(state.currentStock.shareholding && state.currentStock.shareholding.source === "NSE SEBI XBRL")) {
          loadStockShareholding(state.currentStock.symbol, false);
        }
      });
    });
    $("#dRefreshBtn").addEventListener("click", async () => {
      if (!state.currentStock) return;
      const btn = $("#dRefreshBtn");
      btn.disabled = true; btn.textContent = "Refreshing...";
      try {
        const updated = await api(`/api/stocks/${encodeURIComponent(state.currentStock.symbol)}/refresh`, { method: "POST" });
        state.currentStock = updated;
        renderDrawer(updated);
        toast(`Refreshed ${updated.symbol} live data`, "ok");
      } catch (err) {
        toast(`Refresh failed: ${err.message}`, "err");
      } finally {
        btn.disabled = false; btn.textContent = "↻ Refresh";
      }
    });
    $("#dAddWatchlistBtn").addEventListener("click", async () => {
      if (!state.currentStock) return;
      const wlId = Number($("#dWatchlistSelect").value);
      if (!wlId) return;
      await api(`/api/watchlists/${wlId}/items`, {
        method: "POST",
        body: JSON.stringify({ symbol: state.currentStock.symbol }),
      });
      toast(`Added ${state.currentStock.symbol} to watchlist`, "ok");
    });

    // Watchlists
    $("#wlCreateBtn").addEventListener("click", async () => {
      const name = $("#wlNewName").value.trim();
      if (!name) return;
      try {
        await api("/api/watchlists", { method: "POST", body: JSON.stringify({ name, description: $("#wlNewDesc").value.trim() }) });
        $("#wlNewName").value = ""; $("#wlNewDesc").value = "";
        toast(`Created watchlist "${name}"`, "ok");
        loadWatchlists();
      } catch (err) {
        toast(err.message, "err");
      }
    });

    // Scheduler controls
    $("#schedSaveBtn").addEventListener("click", async () => {
      try {
        const intraday = $("#schedIntradayTimes").value.split(/[,\s;]+/).map((x) => x.trim()).filter(Boolean);
        const holidays = $("#schedHolidays").value.split(/[,\n;\s]+/).map((x) => x.trim()).filter(Boolean);
        await api("/api/scheduler/config", {
          method: "PUT",
          body: JSON.stringify({
            enabled: $("#schedEnabled").checked,
            intraday_enabled: $("#schedIntradayEnabled").checked,
            intraday_times: intraday,
            daily_enabled: $("#schedDailyEnabled").checked,
            daily_time: $("#schedDailyTime").value.trim() || "16:00",
            daily_market_days_only: $("#schedDailyMktOnly").checked,
            target: $("#schedTarget").value,
            clear_chart_cache: $("#schedClearCache").checked,
            hook_token: $("#schedHookToken").value,
            holidays,
          }),
        });
        toast("Refresh schedule saved!", "ok");
        loadSchedulerStatus();
      } catch (err) {
        toast(`Save schedule failed: ${err.message}`, "err");
      }
    });
    $("#schedRunNowBtn").addEventListener("click", async () => {
      try {
        const res = await api("/api/scheduler/run", { method: "POST", body: JSON.stringify({}) });
        if (!res.started) {
          toast(res.reason || "Refresh skipped", "info");
        } else {
          toast(`On-demand refresh started (${res.total} symbols)`, "ok");
          state.wasScanning = true;
          ensureScanPolling();
        }
        loadSchedulerStatus();
      } catch (err) {
        toast(`On-demand refresh error: ${err.message}`, "err");
      }
    });

    // Scan & Upload
    $("#startUniverseScanBtn").addEventListener("click", () => {
      const univ = $("#scanUniverseSelect").value;
      const limit = $("#scanLimitInput").value ? Number($("#scanLimitInput").value) : null;
      startQuickScan(univ, limit);
    });
    $("#scanCustomBtn").addEventListener("click", () => {
      const raw = $("#customSymbolsInput").value;
      const syms = raw.split(/[,\s;]+/).map((s) => s.trim().toUpperCase()).filter(Boolean);
      if (!syms.length) return toast("Enter at least one NSE symbol", "info");
      startQuickScan("custom", null, syms);
    });

    const dz = $("#dropzone");
    const fi = $("#screenerFileInput");
    dz.addEventListener("click", () => fi.click());
    fi.addEventListener("change", (e) => { if (e.target.files[0]) uploadScreenerFile(e.target.files[0]); });
    dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("dragover"); });
    dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
    dz.addEventListener("drop", (e) => {
      e.preventDefault(); dz.classList.remove("dragover");
      if (e.dataTransfer.files[0]) uploadScreenerFile(e.dataTransfer.files[0]);
    });

    // Corporate Actions view
    $$(".chip-ca").forEach((c) => c.addEventListener("click", () => {
      $$(".chip-ca").forEach((x) => x.classList.toggle("active", x === c));
      loadCorporateActions(c.dataset.cat);
    }));
    $("#caRefreshAllBtn").addEventListener("click", async () => {
      try {
        const res = await api("/api/corporate-actions/refresh-all", { method: "POST" });
        if (!res.started) return toast(res.reason || "Scan already running", "info");
        toast(`Refreshing dividends & corporate actions for ${res.total} stocks...`, "ok");
        state.wasScanning = true;
        ensureScanPolling();
      } catch (err) {
        toast(err.message, "err");
      }
    });

    // AI Hub
    $("#aiHubRunBtn").addEventListener("click", async () => {
      const sym = $("#aiHubStockSelect").value;
      if (!sym) return toast("Select a stock first", "info");
      openStock(sym);
      setTimeout(() => {
        const aiTab = document.querySelector('.dtab[data-dtab="ai"]');
        if (aiTab) aiTab.click();
      }, 250);
    });

    // Settings
    $("#aiProviderSelect").addEventListener("change", toggleAiCfgGroups);
    $("#resetWeightsBtn").addEventListener("click", () => { state.weights = { ...state.defaultWeights }; renderWeightSliders(); });
    $("#saveWeightsBtn").addEventListener("click", async () => {
      try {
        const res = await api("/api/settings/weights", { method: "PUT", body: JSON.stringify(state.weights) });
        toast(`Saved weights & re-scored ${res.rescored} stocks!`, "ok");
      } catch (err) { toast(err.message, "err"); }
    });
    $("#saveAiBtn").addEventListener("click", async () => {
      try {
        await api("/api/settings/ai", {
          method: "PUT",
          body: JSON.stringify({
            provider: $("#aiProviderSelect").value,
            gemini_api_key: $("#cfgGeminiKey").value,
            gemini_model: $("#cfgGeminiModel").value,
            openai_api_key: $("#cfgOpenaiKey").value,
            openai_model: $("#cfgOpenaiModel").value,
            openai_base_url: $("#cfgOpenaiUrl").value,
            anthropic_api_key: $("#cfgAnthropicKey").value,
            anthropic_model: $("#cfgAnthropicModel").value,
            ollama_base_url: $("#cfgOllamaUrl").value,
            ollama_model: $("#cfgOllamaModel").value,
          }),
        });
        toast("AI settings saved", "ok");
        loadOverview();
      } catch (err) { toast(err.message, "err"); }
    });
  }

  // ---------- Init & Auth Check + PWA Service Worker ----------
  bindEvents();
  (async () => {
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("/sw.js").catch(() => {});
    }
    try {
      const auth = await api("/api/auth/status");
      if (auth.auth_enabled && !auth.authenticated) {
        $("#authOverlay")?.classList.remove("hidden");
        return;
      }
      if (auth.auth_enabled) $("#logoutBtn")?.classList.remove("hidden");
    } catch { /* proceed */ }
    loadOverview();
  })();
})();
