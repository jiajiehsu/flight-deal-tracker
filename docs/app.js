(() => {
  "use strict";

  const STORAGE_KEYS = {
    theme: "ft_theme_v1",
    selected: "ft_selected_routes_v1",
    customPresets: "ft_custom_presets_v1",
  };

  const EXTRA_PRESETS = [
    { code: "CDG", name: "法國（巴黎戴高樂）", region: "歐洲" },
    { code: "SIN", name: "新加坡（樟宜）", region: "東南亞" },
    { code: "SYD", name: "澳洲（雪梨）", region: "紐澳" },
    { code: "SFO", name: "美國（舊金山）", region: "北美" },
    { code: "FUK", name: "日本（福岡）", region: "日韓熱門" },
    { code: "CTS", name: "日本（札幌新千歲）", region: "日韓熱門" },
  ];

  const state = {
    market: null,
    selectedRoutes: new Set(),
    activeRouteId: null,
    searchQuery: "",
    regionFilter: "全部",
    chartMode: "forward",
    durationFilter: "all",
    sdMultiplier: 2.0,
    activeTab: "heatmap",
    hoverIndex: null,
    pinnedPoint: null,
    chartPoints: [],
    chartMeta: null,
    presets: [],
    configCheckedCodes: new Set(),
  };

  const el = (id) => document.getElementById(id);

  function fmtTwd(val) {
    if (val === null || val === undefined || Number.isNaN(val)) return "--";
    return `NT$ ${Math.round(val).toLocaleString("en-US")}`;
  }

  function buildGoogleFlightsUrl(origin, destination, outboundDate, returnDate, currency = "TWD") {
    const q = encodeURIComponent(`Flights from ${origin} to ${destination} on ${outboundDate} through ${returnDate}`);
    return `https://www.google.com/travel/flights?q=${q}&curr=${encodeURIComponent(currency)}&hl=zh-TW`;
  }

  function computeStats(quotes, sdMultiplier, fallbackStats) {
    if (!quotes || quotes.length === 0) {
      return {
        count: fallbackStats?.sample_count || 0,
        mean: fallbackStats?.mean_price || 0,
        sd: fallbackStats?.sd_price || 0,
        threshold: fallbackStats?.threshold_price || 0,
        upper: (fallbackStats?.mean_price || 0) + sdMultiplier * (fallbackStats?.sd_price || 0),
        min: fallbackStats?.min_price || 0,
        max: fallbackStats?.max_price || 0,
        bestQuote: null,
      };
    }

    const prices = quotes.map((q) => q.price);
    const count = prices.length;
    const mean = prices.reduce((a, b) => a + b, 0) / count;
    let sd = 0;
    if (count >= 2) {
      const variance = prices.reduce((acc, p) => acc + (p - mean) ** 2, 0) / (count - 1);
      sd = Math.sqrt(variance);
    }
    const threshold = Math.max(0, mean - sdMultiplier * sd);
    const upper = mean + sdMultiplier * sd;
    let bestQuote = quotes[0];
    let min = quotes[0].price;
    let max = quotes[0].price;
    for (const q of quotes) {
      if (q.price < bestQuote.price) bestQuote = q;
      if (q.price < min) min = q.price;
      if (q.price > max) max = q.price;
    }

    return { count, mean, sd, threshold, upper, min, max, bestQuote };
  }

  function getFilteredQuotes(route) {
    const quotes = route.quotes || [];
    if (state.durationFilter === "all") return quotes;
    const days = Number(state.durationFilter);
    return quotes.filter((q) => q.trip_days === days);
  }

  function getRouteMetrics(route) {
    const filteredQuotes = getFilteredQuotes(route);
    const stats = computeStats(filteredQuotes, state.sdMultiplier, route.stats);
    const best = stats.bestQuote;
    const zScore = best && stats.sd > 0 ? (best.price - stats.mean) / stats.sd : route.stats?.best_z_score ?? null;
    const isBuy = Boolean(best && stats.sd > 0 && best.price < stats.threshold);
    const isHigh = Boolean(best && stats.sd > 0 && best.price > stats.mean + 0.8 * stats.sd);
    return { filteredQuotes, stats, best, zScore, isBuy, isHigh };
  }

  function createSparklineSvg(quotes, threshold) {
    if (!quotes || quotes.length < 2) {
      return '<svg width="56" height="20" viewBox="0 0 56 20" aria-hidden="true"></svg>';
    }
    const step = Math.max(1, Math.floor(quotes.length / 24));
    const sampled = [];
    for (let i = 0; i < quotes.length; i += step) sampled.push(quotes[i].price);
    const min = Math.min(...sampled);
    const max = Math.max(...sampled);
    const span = max - min || 1;
    const pts = sampled
      .map((p, idx) => {
        const x = (idx / Math.max(1, sampled.length - 1)) * 54 + 1;
        const y = 18 - ((p - min) / span) * 16;
        return `${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ");
    const strokeColor = min < threshold ? "var(--buy)" : "var(--accent)";
    return `<svg width="56" height="20" viewBox="0 0 56 20" aria-hidden="true"><polyline fill="none" stroke="${strokeColor}" stroke-width="1.6" points="${pts}" /></svg>`;
  }

  function buildFallbackDemoData() {
    const today = new Date();
    const specs = [
      ["CMB", "斯里蘭卡（可倫坡）", "南亞探索", 21500, true],
      ["ALA", "哈薩克（阿拉木圖）", "中亞探索", 31000, false],
      ["TAS", "烏茲別克（塔什干）", "中亞探索", 42000, false],
      ["UBN", "蒙古（烏蘭巴托）", "東北亞探索", 26000, true],
      ["TGD", "蒙特內哥羅（波德戈里察）", "歐洲", 34000, false],
      ["NRT", "日本（東京成田）", "日韓熱門", 12500, true],
      ["KIX", "日本（大阪關西）", "日韓熱門", 11800, false],
      ["ICN", "韓國（首爾仁川）", "日韓熱門", 9200, false],
      ["BKK", "泰國（曼谷）", "東南亞", 8900, false],
      ["LHR", "英國（倫敦希斯洛）", "歐洲", 28500, false],
    ];
    const routes = specs.map(([code, name, region, base, hasDeal], rIdx) => {
      const quotes = [];
      for (let i = 0; i < 40; i++) {
        for (const dur of [5, 6, 7, 8]) {
          const out = new Date(today.getTime() + (14 + i * 7) * 86400000);
          const ret = new Date(out.getTime() + dur * 86400000);
          const outStr = out.toISOString().slice(0, 10);
          const retStr = ret.toISOString().slice(0, 10);
          const wave = Math.sin((i / 40) * Math.PI * 2 + rIdx) * (base * 0.04);
          const jitter = (((i * 37 + dur * 13 + rIdx * 7) % 19) - 9) * (base * 0.005);
          let price = Math.round(base + wave + jitter);
          if (hasDeal && i === 18 && dur === 6) price = Math.round(base * 0.54);
          quotes.push({
            outbound_date: outStr,
            return_date: retStr,
            trip_days: dur,
            price,
            airline: "CX",
            stops: 1,
            booking_url: buildGoogleFlightsUrl("TPE", code, outStr, retStr),
          });
        }
      }
      const history = Array.from({ length: 14 }, (_, d) => {
        const dt = new Date(today.getTime() - (13 - d) * 86400000).toISOString().slice(0, 10);
        return {
          date: dt,
          min_price: d === 13 && hasDeal ? Math.round(base * 0.54) : Math.round(base * 0.92),
          avg_price: Math.round(base * (1.01 - d * 0.001)),
          count: 42,
        };
      });
      return {
        route_id: `TPE-${code}`,
        origin: "TPE",
        destination: code,
        name,
        region,
        enabled: true,
        stats: {
          sample_count: quotes.length,
          mean_price: base,
          sd_price: Math.round(base * 0.045),
          threshold_price: Math.round(base * 0.91),
          min_price: Math.min(...quotes.map((q) => q.price)),
          max_price: Math.max(...quotes.map((q) => q.price)),
          week_ago_min_price: Math.round(base * 0.92),
          week_change_pct: hasDeal ? -41.3 : -1.2,
          best_z_score: hasDeal ? -3.1 : -1.6,
        },
        best_quote: quotes.reduce((a, b) => (b.price < a.price ? b : a)),
        quotes,
        history,
      };
    });
    return {
      schema_version: 1,
      generated_at: today.toISOString(),
      provider: "demo",
      status: "ok",
      is_demo: true,
      config: { origin: "TPE", currency: "TWD", trip_durations: [5, 6, 7, 8], sd_multiplier: 2.0 },
      routes,
    };
  }

  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem(STORAGE_KEYS.theme, theme);
    const btn = el("btn-theme-toggle");
    if (btn) btn.textContent = theme === "dark" ? "淺色模式" : "深色模式";
    renderChart();
  }

  function saveSelectedRoutes() {
    localStorage.setItem(STORAGE_KEYS.selected, JSON.stringify([...state.selectedRoutes]));
  }

  function initPresets() {
    const routes = state.market.routes || [];
    const seen = new Set();
    const list = [];
    for (const r of routes) {
      seen.add(r.destination);
      list.push({ code: r.destination, name: r.name, region: r.region || "其他", activeInRepo: true });
    }
    for (const p of EXTRA_PRESETS) {
      if (!seen.has(p.code)) {
        seen.add(p.code);
        list.push({ ...p, activeInRepo: false });
      }
    }
    try {
      const custom = JSON.parse(localStorage.getItem(STORAGE_KEYS.customPresets) || "[]");
      for (const c of custom) {
        if (c.code && !seen.has(c.code)) {
          seen.add(c.code);
          list.push({ ...c, activeInRepo: false });
        }
      }
    } catch (_) {}

    state.presets = list;
    state.configCheckedCodes = new Set(list.filter((p) => p.activeInRepo).map((p) => p.code));
  }

  function renderHeader() {
    const m = state.market;
    const badge = el("data-badge");
    badge.textContent = m.is_demo ? "展示資料 DEMO" : `即時資料 (${m.provider})`;
    badge.className = `status-badge ${m.is_demo ? "demo" : "live"}`;

    const dt = new Date(m.generated_at);
    el("updated-at").textContent = Number.isNaN(dt.getTime())
      ? m.generated_at
      : `更新：${dt.toLocaleString("zh-TW", { hour12: false })}`;

    el("header-sd-label").textContent = state.sdMultiplier.toFixed(1);

    const routes = m.routes || [];
    const selected = routes.filter((r) => state.selectedRoutes.has(r.route_id));
    let buyCount = 0;
    let marketMin = Infinity;

    for (const r of selected) {
      const { filteredQuotes, stats } = getRouteMetrics(r);
      for (const q of filteredQuotes) {
        if (stats.sd > 0 && q.price < stats.threshold) buyCount++;
        if (q.price < marketMin) marketMin = q.price;
      }
    }

    el("kpi-selected-count").textContent = `${selected.length} / ${routes.length} 國`;
    el("kpi-buy-count").textContent = `${buyCount} 筆`;
    el("kpi-market-min").textContent = marketMin < Infinity ? fmtTwd(marketMin) : "--";
  }

  function renderRegionFilters() {
    const routes = state.market.routes || [];
    const regions = new Set(["全部"]);
    for (const r of routes) regions.add(r.region || "其他");
    regions.add("僅看買點");

    const container = el("region-filters");
    container.innerHTML = "";
    for (const reg of regions) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `filter-chip${state.regionFilter === reg ? " active" : ""}`;
      btn.textContent = reg;
      btn.addEventListener("click", () => {
        state.regionFilter = reg;
        renderRegionFilters();
        renderWatchlist();
      });
      container.appendChild(btn);
    }
  }

  function renderWatchlist() {
    const routes = state.market.routes || [];
    const query = state.searchQuery.trim().toLowerCase();
    const list = el("watchlist-items");
    list.innerHTML = "";

    const filtered = routes.filter((r) => {
      const matchesText =
        !query ||
        r.route_id.toLowerCase().includes(query) ||
        r.destination.toLowerCase().includes(query) ||
        r.name.toLowerCase().includes(query) ||
        (r.region || "").toLowerCase().includes(query);
      if (!matchesText) return false;
      if (state.regionFilter === "全部") return true;
      if (state.regionFilter === "僅看買點") return getRouteMetrics(r).isBuy;
      return (r.region || "其他") === state.regionFilter;
    });

    if (filtered.length === 0) {
      list.innerHTML = '<div class="muted" style="padding:16px;text-align:center;">沒有符合條件的航線</div>';
      return;
    }

    for (const r of filtered) {
      const { filteredQuotes, stats, best, zScore, isBuy, isHigh } = getRouteMetrics(r);
      const isActive = r.route_id === state.activeRouteId;
      const isChecked = state.selectedRoutes.has(r.route_id);

      const item = document.createElement("div");
      item.className = `watch-item${isActive ? " active" : ""}`;
      item.setAttribute("role", "listitem");

      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = isChecked;
      cb.setAttribute("aria-label", `納入比較 ${r.name}`);
      cb.addEventListener("click", (ev) => {
        ev.stopPropagation();
        if (cb.checked) state.selectedRoutes.add(r.route_id);
        else state.selectedRoutes.delete(r.route_id);
        saveSelectedRoutes();
        renderHeader();
        renderBottomPanels();
      });

      const info = document.createElement("div");
      info.className = "watch-info";
      info.innerHTML = `
        <div class="watch-code-row">
          <span class="watch-code">${r.origin} → ${r.destination}</span>
          <span class="watch-region">${r.region || "其他"}</span>
        </div>
        <div class="watch-name">${r.name}</div>
      `;

      const right = document.createElement("div");
      right.className = "watch-right tabular";
      const zText = zScore !== null ? `${zScore.toFixed(1)} SD` : "--";
      const zClass = isBuy ? "buy" : isHigh ? "high" : "";
      const weekPct = r.stats?.week_change_pct;
      const trendHtml =
        weekPct === null || weekPct === undefined
          ? '<span class="muted">--</span>'
          : `<span class="${weekPct <= 0 ? "text-buy" : "text-sell"}">${weekPct <= 0 ? "↘" : "↗"} ${Math.abs(weekPct).toFixed(1)}%</span>`;

      right.innerHTML = `
        <div class="watch-price-row">
          ${createSparklineSvg(filteredQuotes, stats.threshold)}
          <span class="watch-price">${best ? fmtTwd(best.price) : "--"}</span>
        </div>
        <div class="watch-meta-row">
          <span class="z-pill ${zClass}">${zText}</span>
          ${trendHtml}
        </div>
      `;

      item.appendChild(cb);
      item.appendChild(info);
      item.appendChild(right);
      item.addEventListener("click", () => {
        state.activeRouteId = r.route_id;
        state.hoverIndex = null;
        state.pinnedPoint = null;
        renderWatchlist();
        renderActiveQuoteHeader();
        renderChart();
        if (window.innerWidth <= 1040) {
          el("terminal-main").scrollIntoView({ behavior: "smooth", block: "start" });
        }
      });

      list.appendChild(item);
    }
  }

  function renderActiveQuoteHeader() {
    const route = (state.market.routes || []).find((r) => r.route_id === state.activeRouteId);
    if (!route) return;

    const { stats, best, zScore, isBuy, isHigh } = getRouteMetrics(route);

    el("active-route-code").textContent = `${route.origin} → ${route.destination}`;
    el("active-route-region").textContent = route.region || "其他";
    el("active-route-name").textContent = route.name;

    const badge = el("active-signal-badge");
    if (isBuy) {
      badge.textContent = `破下軌買進 (${zScore.toFixed(2)} SD)`;
      badge.className = "signal-badge buy";
    } else if (isHigh) {
      badge.textContent = `高於均線 (${zScore.toFixed(2)} SD)`;
      badge.className = "signal-badge high";
    } else if (zScore !== null) {
      badge.textContent = `通道內觀望 (${zScore.toFixed(2)} SD)`;
      badge.className = "signal-badge";
    } else {
      badge.textContent = "樣本累積中";
      badge.className = "signal-badge";
    }

    el("kpi-best-price").textContent = best ? fmtTwd(best.price) : "--";
    el("kpi-best-dates").textContent = best ? `${best.outbound_date} → ${best.return_date}（${best.trip_days}天）` : "--";
    el("kpi-mean-price").textContent = fmtTwd(stats.mean);
    el("kpi-sample-count").textContent = `有效樣本 ${stats.count} 筆`;
    el("kpi-sd-mult").textContent = state.sdMultiplier.toFixed(1);
    el("kpi-threshold-price").textContent = fmtTwd(stats.threshold);
    el("kpi-sd-value").textContent = `標準差 SD：${fmtTwd(stats.sd)}`;

    el("kpi-range-min").textContent = fmtTwd(stats.min);
    el("kpi-range-max").textContent = fmtTwd(stats.max);
    const span = stats.max - stats.min;
    const pct = best && span > 0 ? Math.max(0, Math.min(100, ((best.price - stats.min) / span) * 100)) : 50;
    el("kpi-range-fill").style.width = `${pct}%`;
    el("kpi-range-dot").style.left = `${pct}%`;

    const weekPct = route.stats?.week_change_pct;
    el("kpi-week-trend").textContent =
      weekPct === null || weekPct === undefined
        ? "週趨勢：基準建立中"
        : `7日變化：${weekPct > 0 ? "+" : ""}${weekPct.toFixed(1)}%`;

    const bookBtn = el("btn-book-best");
    bookBtn.href = best?.booking_url || buildGoogleFlightsUrl(route.origin, route.destination, best?.outbound_date || "", best?.return_date || "");

    const pinnedBarText = el("pinned-quote-text");
    const pinnedBarLink = el("pinned-quote-link");
    if (state.pinnedPoint && state.chartMode === "forward") {
      const p = state.pinnedPoint;
      const diffPct = stats.mean > 0 ? ((p.price - stats.mean) / stats.mean) * 100 : 0;
      pinnedBarText.textContent = `已選日期：${p.outbound_date} → ${p.return_date}（${p.trip_days} 天）｜ ${fmtTwd(p.price)}（較均價 ${diffPct >= 0 ? "+" : ""}${diffPct.toFixed(1)}%）`;
      pinnedBarText.className = p.price < stats.threshold ? "text-buy" : "";
      pinnedBarLink.href = p.booking_url || buildGoogleFlightsUrl(route.origin, route.destination, p.outbound_date, p.return_date);
      pinnedBarLink.classList.remove("hidden");
    } else {
      pinnedBarText.textContent =
        state.chartMode === "forward"
          ? "點擊圖表任一日期可固定查看詳情與訂票連結"
          : "歷史採集模式顯示每日追蹤最低價與均價變化";
      pinnedBarText.className = "muted";
      pinnedBarLink.classList.add("hidden");
    }
  }

  function renderChart() {
    const canvas = el("bollinger-chart");
    const route = (state.market?.routes || []).find((r) => r.route_id === state.activeRouteId);
    if (!canvas || !route) return;

    const rect = canvas.parentElement.getBoundingClientRect();
    const width = Math.max(300, Math.floor(rect.width));
    const height = Math.max(240, Math.floor(rect.height));
    const dpr = window.devicePixelRatio || 1;
    canvas.width = width * dpr;
    canvas.height = height * dpr;

    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);

    const css = getComputedStyle(document.documentElement);
    const cText = css.getPropertyValue("--muted").trim();
    const cGrid = css.getPropertyValue("--grid-line").trim();
    const cPrice = css.getPropertyValue("--accent").trim();
    const cMean = css.getPropertyValue("--mean").trim();
    const cBuy = css.getPropertyValue("--buy").trim();
    const cBand = css.getPropertyValue("--band").trim();
    const cBorder = css.getPropertyValue("--border-strong").trim();

    const { filteredQuotes, stats } = getRouteMetrics(route);
    let points = [];
    if (state.chartMode === "forward") {
      // If multiple stay lengths exist on the same outbound date, plot the cheapest per outbound date for a crisp line
      const byOutbound = new Map();
      for (const q of filteredQuotes) {
        const cur = byOutbound.get(q.outbound_date);
        if (!cur || q.price < cur.price) byOutbound.set(q.outbound_date, q);
      }
      points = [...byOutbound.values()].sort((a, b) => a.outbound_date.localeCompare(b.outbound_date));
    } else {
      points = (route.history || []).map((h) => ({
        outbound_date: h.date,
        price: h.min_price,
        avg_price: h.avg_price,
        count: h.count,
      }));
    }

    state.chartPoints = points;
    if (points.length === 0) {
      ctx.fillStyle = cText;
      ctx.font = "13px sans-serif";
      ctx.textAlign = "center";
      ctx.fillText("此篩選條件目前沒有資料", width / 2, height / 2);
      return;
    }

    const pad = { top: 20, right: 18, bottom: 32, left: 68 };
    const plotW = width - pad.left - pad.right;
    const plotH = height - pad.top - pad.bottom;

    const rawValues = points.map((p) => p.price);
    if (state.chartMode === "forward" && stats.sd > 0) {
      rawValues.push(stats.upper, stats.threshold, stats.mean);
    } else if (state.chartMode === "history") {
      for (const p of points) if (p.avg_price) rawValues.push(p.avg_price);
    }
    const rawMin = Math.min(...rawValues);
    const rawMax = Math.max(...rawValues);
    const padVal = (rawMax - rawMin || rawMax * 0.1 || 1000) * 0.08;
    const yMin = Math.max(0, rawMin - padVal);
    const yMax = rawMax + padVal;

    const xFor = (i) => pad.left + (points.length === 1 ? plotW / 2 : (i / (points.length - 1)) * plotW);
    const yFor = (val) => pad.top + ((yMax - val) / (yMax - yMin || 1)) * plotH;

    state.chartMeta = { pad, plotW, plotH, xFor, yFor, stats };

    // Horizontal grid & Y labels
    ctx.font = "12px ui-monospace, monospace";
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    const ticks = 4;
    for (let t = 0; t <= ticks; t++) {
      const val = yMin + ((yMax - yMin) * t) / ticks;
      const y = yFor(val);
      ctx.strokeStyle = cGrid;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(pad.left, y);
      ctx.lineTo(width - pad.right, y);
      ctx.stroke();

      ctx.fillStyle = cText;
      const label = val >= 1000 ? `${(val / 1000).toFixed(1)}k` : `${Math.round(val)}`;
      ctx.fillText(label, pad.left - 8, y);
    }

    // X axis labels
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    const xTickCount = Math.min(points.length, width < 540 ? 4 : 6);
    for (let k = 0; k < xTickCount; k++) {
      const idx = Math.round((k / Math.max(1, xTickCount - 1)) * (points.length - 1));
      const x = xFor(idx);
      ctx.fillStyle = cText;
      ctx.fillText(points[idx].outbound_date.slice(2, 7), x, height - pad.bottom + 8);
    }

    // Bollinger Band in forward mode
    if (state.chartMode === "forward" && stats.sd > 0) {
      const yTop = yFor(stats.upper);
      const yBot = yFor(stats.threshold);
      ctx.fillStyle = cBand;
      ctx.fillRect(pad.left, yTop, plotW, Math.max(0, yBot - yTop));

      // Mean line
      ctx.save();
      ctx.setLineDash([5, 5]);
      ctx.strokeStyle = cMean;
      ctx.lineWidth = 1.4;
      ctx.beginPath();
      ctx.moveTo(pad.left, yFor(stats.mean));
      ctx.lineTo(width - pad.right, yFor(stats.mean));
      ctx.stroke();

      // -N SD threshold line
      ctx.strokeStyle = cBuy;
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      ctx.moveTo(pad.left, yBot);
      ctx.lineTo(width - pad.right, yBot);
      ctx.stroke();
      ctx.restore();
    } else if (state.chartMode === "history") {
      ctx.save();
      ctx.setLineDash([4, 4]);
      ctx.strokeStyle = cMean;
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      points.forEach((p, idx) => {
        const x = xFor(idx);
        const y = yFor(p.avg_price || p.price);
        if (idx === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      });
      ctx.stroke();
      ctx.restore();
    }

    // Main price curve
    ctx.strokeStyle = cPrice;
    ctx.lineWidth = 2;
    ctx.beginPath();
    points.forEach((p, idx) => {
      const x = xFor(idx);
      const y = yFor(p.price);
      if (idx === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.stroke();

    // Buy markers
    if (state.chartMode === "forward" && stats.sd > 0) {
      for (let i = 0; i < points.length; i++) {
        if (points[i].price < stats.threshold) {
          const x = xFor(i);
          const y = yFor(points[i].price);
          ctx.fillStyle = cBuy;
          ctx.beginPath();
          ctx.arc(x, y, 5, 0, Math.PI * 2);
          ctx.fill();
        }
      }
    }

    // Hover crosshair
    if (state.hoverIndex !== null && points[state.hoverIndex]) {
      const i = state.hoverIndex;
      const x = xFor(i);
      const y = yFor(points[i].price);
      ctx.save();
      ctx.strokeStyle = cBorder;
      ctx.setLineDash([3, 3]);
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(x, pad.top);
      ctx.lineTo(x, height - pad.bottom);
      ctx.moveTo(pad.left, y);
      ctx.lineTo(width - pad.right, y);
      ctx.stroke();
      ctx.restore();

      ctx.fillStyle = points[i].price < stats.threshold ? cBuy : cPrice;
      ctx.beginPath();
      ctx.arc(x, y, 6, 0, Math.PI * 2);
      ctx.fill();
    }
  }

  function updateTooltip(clientX, clientY) {
    const canvas = el("bollinger-chart");
    const tooltip = el("chart-tooltip");
    const points = state.chartPoints;
    const meta = state.chartMeta;
    if (!points.length || !meta) return;

    const rect = canvas.getBoundingClientRect();
    const relX = clientX - rect.left;
    const ratio = Math.max(0, Math.min(1, (relX - meta.pad.left) / Math.max(1, meta.plotW)));
    const idx = Math.round(ratio * (points.length - 1));
    state.hoverIndex = idx;
    renderChart();

    const p = points[idx];
    const s = meta.stats;
    if (state.chartMode === "forward") {
      const z = s.sd > 0 ? (p.price - s.mean) / s.sd : 0;
      const diffPct = s.mean > 0 ? ((p.price - s.mean) / s.mean) * 100 : 0;
      const tag = p.price < s.threshold ? '<strong class="text-buy">🟢 破下軌買進點</strong>' : "";
      tooltip.innerHTML = `
        <div><strong>${p.outbound_date}</strong> → ${p.return_date}（${p.trip_days}天）</div>
        <div class="tabular">票價：<strong>${fmtTwd(p.price)}</strong></div>
        <div class="tabular">偏離均價：${diffPct >= 0 ? "+" : ""}${diffPct.toFixed(1)}% (${z.toFixed(2)} SD)</div>
        ${tag ? `<div>${tag}</div>` : ""}
      `;
    } else {
      tooltip.innerHTML = `
        <div><strong>採集日：${p.outbound_date}</strong></div>
        <div class="tabular">當日最低：<strong>${fmtTwd(p.price)}</strong></div>
        <div class="tabular">當日均價：${fmtTwd(p.avg_price)}（${p.count} 筆）</div>
      `;
    }

    tooltip.classList.remove("hidden");
    const tipX = Math.min(rect.width - 210, Math.max(8, meta.xFor(idx) + 12));
    const tipY = Math.max(8, Math.min(rect.height - 90, meta.yFor(p.price) - 18));
    tooltip.style.left = `${tipX}px`;
    tooltip.style.top = `${tipY}px`;
  }

  function renderHeatmap() {
    const routes = (state.market.routes || []).filter((r) => state.selectedRoutes.has(r.route_id));
    const container = el("heatmap-container");

    if (routes.length === 0) {
      container.innerHTML = '<div class="muted" style="padding:12px;">請先在左側勾選至少一個國家以顯示熱力圖。</div>';
      return;
    }

    const monthSet = new Set();
    for (const r of routes) {
      for (const q of getFilteredQuotes(r)) {
        monthSet.add(q.outbound_date.slice(0, 7));
      }
    }
    const months = [...monthSet].sort().slice(0, 10);
    if (months.length === 0) {
      container.innerHTML = '<div class="muted" style="padding:12px;">目前篩選條件下無月份資料。</div>';
      return;
    }

    let html = '<table class="data-table"><thead><tr><th>航線</th>';
    for (const m of months) html += `<th class="num">${m}</th>`;
    html += "</tr></thead><tbody>";

    for (const r of routes) {
      const { filteredQuotes, stats } = getRouteMetrics(r);
      const monthMin = new Map();
      for (const q of filteredQuotes) {
        const ym = q.outbound_date.slice(0, 7);
        const cur = monthMin.get(ym);
        if (cur === undefined || q.price < cur) monthMin.set(ym, q.price);
      }

      html += `<tr><td><strong>${r.destination}</strong> <span class="muted">${r.name}</span></td>`;
      for (const m of months) {
        const val = monthMin.get(m);
        if (val === undefined) {
          html += '<td><div class="heat-cell empty">--</div></td>';
          continue;
        }
        let cls = "normal";
        if (stats.sd > 0) {
          if (val < stats.threshold) cls = "buy";
          else if (val < stats.mean - 0.5 * stats.sd) cls = "cool";
          else if (val > stats.mean + 0.8 * stats.sd) cls = "high";
        }
        html += `<td><div class="heat-cell ${cls}" data-route="${r.route_id}">${Math.round(val / 1000 * 10) / 10}k</div></td>`;
      }
      html += "</tr>";
    }
    html += "</tbody></table>";
    container.innerHTML = html;

    container.querySelectorAll(".heat-cell[data-route]").forEach((cell) => {
      cell.addEventListener("click", () => {
        state.activeRouteId = cell.getAttribute("data-route");
        state.hoverIndex = null;
        state.pinnedPoint = null;
        renderWatchlist();
        renderActiveQuoteHeader();
        renderChart();
      });
    });
  }

  function renderSignalTape() {
    const routes = (state.market.routes || []).filter((r) => state.selectedRoutes.has(r.route_id));
    const signals = [];

    for (const r of routes) {
      const { filteredQuotes, stats } = getRouteMetrics(r);
      if (stats.sd <= 0) continue;
      for (const q of filteredQuotes) {
        if (q.price < stats.threshold) {
          const z = (q.price - stats.mean) / stats.sd;
          const pct = stats.mean > 0 ? ((stats.mean - q.price) / stats.mean) * 100 : 0;
          signals.push({ route: r, quote: q, stats, z, pct });
        }
      }
    }

    signals.sort((a, b) => a.z - b.z || a.quote.price - b.quote.price);
    el("signal-tab-count").textContent = String(signals.length);

    const container = el("signals-container");
    if (signals.length === 0) {
      container.innerHTML = `<div class="muted" style="padding:12px;">目前沒有低於 -${state.sdMultiplier.toFixed(1)} SD 的買進訊號，可試著調低門檻滑桿或勾選更多國家。</div>`;
      return;
    }

    let html = `
      <table class="data-table">
        <thead>
          <tr>
            <th>航線</th>
            <th>出發 → 回程</th>
            <th class="num">天數</th>
            <th class="num">目前票價</th>
            <th class="num">年均價</th>
            <th class="num">偏離度</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
    `;

    for (const s of signals.slice(0, 60)) {
      const url =
        s.quote.booking_url ||
        buildGoogleFlightsUrl(s.route.origin, s.route.destination, s.quote.outbound_date, s.quote.return_date);
      html += `
        <tr>
          <td><strong>${s.route.origin}⇄${s.route.destination}</strong> <span class="muted">${s.route.name}</span></td>
          <td class="tabular">${s.quote.outbound_date} → ${s.quote.return_date}</td>
          <td class="num">${s.quote.trip_days}天</td>
          <td class="num text-buy"><strong>${fmtTwd(s.quote.price)}</strong></td>
          <td class="num muted">${fmtTwd(s.stats.mean)}</td>
          <td class="num text-buy">${s.z.toFixed(2)} SD (-${s.pct.toFixed(1)}%)</td>
          <td><a class="btn-link" href="${url}" target="_blank" rel="noopener noreferrer">查票 ↗</a></td>
        </tr>
      `;
    }
    html += "</tbody></table>";
    container.innerHTML = html;
  }

  function renderBottomPanels() {
    renderHeatmap();
    renderSignalTape();
  }

  function renderTomlOutput() {
    const selected = state.presets.filter((p) => state.configCheckedCodes.has(p.code));
    const blocks = selected.map(
      (p) =>
        `[[destinations]]\ncode = "${p.code}"\nname = "${p.name}"\nregion = "${p.region || "其他"}"\nenabled = true`
    );
    el("toml-output").value = blocks.join("\n\n");
  }

  function renderPresetModal() {
    const grid = el("preset-country-grid");
    grid.innerHTML = "";
    for (const p of state.presets) {
      const label = document.createElement("label");
      label.className = "preset-card";
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = state.configCheckedCodes.has(p.code);
      cb.addEventListener("change", () => {
        if (cb.checked) state.configCheckedCodes.add(p.code);
        else state.configCheckedCodes.delete(p.code);
        renderTomlOutput();
      });
      const txt = document.createElement("span");
      txt.innerHTML = `<strong>${p.code}</strong> ${p.name} <span class="muted">(${p.region})</span>`;
      label.appendChild(cb);
      label.appendChild(txt);
      grid.appendChild(label);
    }
    renderTomlOutput();
  }

  function bindEvents() {
    el("btn-theme-toggle").addEventListener("click", () => {
      const cur = document.documentElement.getAttribute("data-theme") || "dark";
      applyTheme(cur === "dark" ? "light" : "dark");
    });

    el("watchlist-search").addEventListener("input", (e) => {
      state.searchQuery = e.target.value;
      renderWatchlist();
    });

    el("btn-select-all").addEventListener("click", () => {
      for (const r of state.market.routes || []) state.selectedRoutes.add(r.route_id);
      saveSelectedRoutes();
      renderHeader();
      renderWatchlist();
      renderBottomPanels();
    });

    el("btn-deselect-all").addEventListener("click", () => {
      state.selectedRoutes.clear();
      saveSelectedRoutes();
      renderHeader();
      renderWatchlist();
      renderBottomPanels();
    });

    el("mode-forward").addEventListener("click", () => {
      state.chartMode = "forward";
      el("mode-forward").classList.add("active");
      el("mode-history").classList.remove("active");
      renderActiveQuoteHeader();
      renderChart();
    });

    el("mode-history").addEventListener("click", () => {
      state.chartMode = "history";
      el("mode-history").classList.add("active");
      el("mode-forward").classList.remove("active");
      renderActiveQuoteHeader();
      renderChart();
    });

    el("duration-filters").addEventListener("click", (e) => {
      const btn = e.target.closest(".pill-btn");
      if (!btn) return;
      state.durationFilter = btn.getAttribute("data-days");
      el("duration-filters").querySelectorAll(".pill-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.pinnedPoint = null;
      renderHeader();
      renderWatchlist();
      renderActiveQuoteHeader();
      renderChart();
      renderBottomPanels();
    });

    el("sd-slider").addEventListener("input", (e) => {
      state.sdMultiplier = Number(e.target.value);
      el("sd-readout").textContent = `${state.sdMultiplier.toFixed(1)} SD`;
      el("legend-sd").textContent = state.sdMultiplier.toFixed(1);
      renderHeader();
      renderWatchlist();
      renderActiveQuoteHeader();
      renderChart();
      renderBottomPanels();
    });

    const canvas = el("bollinger-chart");
    canvas.addEventListener("mousemove", (e) => updateTooltip(e.clientX, e.clientY));
    canvas.addEventListener("touchmove", (e) => {
      if (e.touches && e.touches[0]) {
        updateTooltip(e.touches[0].clientX, e.touches[0].clientY);
      }
    }, { passive: true });
    canvas.addEventListener("mouseleave", () => {
      state.hoverIndex = null;
      el("chart-tooltip").classList.add("hidden");
      renderChart();
    });
    canvas.addEventListener("click", () => {
      if (state.chartMode === "forward" && state.hoverIndex !== null && state.chartPoints[state.hoverIndex]) {
        state.pinnedPoint = state.chartPoints[state.hoverIndex];
        renderActiveQuoteHeader();
      }
    });

    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const tab = btn.getAttribute("data-tab");
        state.activeTab = tab;
        document.querySelectorAll(".tab-btn").forEach((b) => {
          b.classList.remove("active");
          b.setAttribute("aria-selected", "false");
        });
        document.querySelectorAll(".tab-content").forEach((c) => c.classList.remove("active"));
        btn.classList.add("active");
        btn.setAttribute("aria-selected", "true");
        el(`panel-${tab}`).classList.add("active");
      });
    });

    const modal = el("config-modal");
    const closeModal = () => modal.classList.add("hidden");
    el("btn-manage-countries").addEventListener("click", () => {
      renderPresetModal();
      modal.classList.remove("hidden");
    });
    el("btn-close-modal").addEventListener("click", closeModal);
    el("config-modal-backdrop").addEventListener("click", closeModal);

    el("custom-airport-form").addEventListener("submit", (e) => {
      e.preventDefault();
      const code = el("custom-code").value.trim().toUpperCase();
      const name = el("custom-name").value.trim();
      const region = el("custom-region").value.trim() || "自訂";
      if (!/^[A-Z]{3}$/.test(code) || !name) return;

      if (!state.presets.some((p) => p.code === code)) {
        state.presets.push({ code, name, region, activeInRepo: false });
        try {
          const custom = JSON.parse(localStorage.getItem(STORAGE_KEYS.customPresets) || "[]");
          custom.push({ code, name, region });
          localStorage.setItem(STORAGE_KEYS.customPresets, JSON.stringify(custom));
        } catch (_) {}
      }
      state.configCheckedCodes.add(code);
      el("custom-code").value = "";
      el("custom-name").value = "";
      renderPresetModal();
    });

    el("btn-copy-toml").addEventListener("click", async () => {
      const txt = el("toml-output").value;
      try {
        await navigator.clipboard.writeText(txt);
        el("btn-copy-toml").textContent = "已複製 ✓";
        setTimeout(() => (el("btn-copy-toml").textContent = "複製 TOML 設定"), 1800);
      } catch (_) {
        el("toml-output").select();
        document.execCommand("copy");
      }
    });

    if (typeof ResizeObserver !== "undefined") {
      new ResizeObserver(() => renderChart()).observe(canvas.parentElement);
    } else {
      window.addEventListener("resize", renderChart);
    }
  }

  async function bootstrap() {
    const savedTheme = localStorage.getItem(STORAGE_KEYS.theme) || "dark";
    applyTheme(savedTheme);

    let data = null;
    try {
      const resp = await fetch("./data/market.json", { cache: "no-store" });
      if (resp.ok) data = await resp.json();
    } catch (_) {}

    if (!data || !Array.isArray(data.routes) || data.routes.length === 0) {
      data = buildFallbackDemoData();
    }

    state.market = data;
    const allIds = data.routes.map((r) => r.route_id);
    try {
      const saved = JSON.parse(localStorage.getItem(STORAGE_KEYS.selected) || "null");
      if (Array.isArray(saved) && saved.length > 0) {
        const validSet = new Set(allIds);
        state.selectedRoutes = new Set(saved.filter((id) => validSet.has(id)));
      }
    } catch (_) {}
    if (state.selectedRoutes.size === 0) {
      state.selectedRoutes = new Set(allIds);
    }

    state.activeRouteId = allIds[0] || null;
    initPresets();
    bindEvents();
    renderHeader();
    renderRegionFilters();
    renderWatchlist();
    renderActiveQuoteHeader();
    renderChart();
    renderBottomPanels();
  }

  document.addEventListener("DOMContentLoaded", bootstrap);
})();
