(() => {
  "use strict";

  const STORAGE_KEYS = {
    theme: "ft_theme_v1",
    selected: "ft_selected_routes_v1",
    customPresets: "ft_custom_presets_v1",
    routeDraft: "ft_route_draft_v2",
    ghRepo: "ft_gh_repo_v1",
    ghBranch: "ft_gh_branch_v1",
    ghToken: "ft_gh_token_v1",
  };

  const QUICK_PRESETS = [
    { origin: "TPE", destination: "FUK", name: "日本（福岡）", region: "日韓熱門" },
    { origin: "TPE", destination: "CTS", name: "日本（札幌新千歲）", region: "日韓熱門" },
    { origin: "TPE", destination: "CDG", name: "法國（巴黎戴高樂）", region: "歐洲" },
    { origin: "TPE", destination: "SIN", name: "新加坡（樟宜）", region: "東南亞" },
    { origin: "TPE", destination: "SYD", name: "澳洲（雪梨）", region: "紐澳" },
    { origin: "TPE", destination: "SFO", name: "美國（舊金山）", region: "北美" },
    { origin: "KHH", destination: "NRT", name: "高雄 → 東京成田", region: "日韓熱門" },
    { origin: "KHH", destination: "KIX", name: "高雄 → 大阪關西", region: "日韓熱門" },
    { origin: "KHH", destination: "ICN", name: "高雄 → 首爾仁川", region: "日韓熱門" },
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
    repoRoutes: [],
    managedRoutes: [],
    editingRouteId: null,
  };

  const el = (id) => document.getElementById(id);

  function escapeHtml(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function escapeTomlString(val) {
    return String(val ?? "")
      .replace(/\\/g, "\\\\")
      .replace(/"/g, '\\"')
      .replace(/\r?\n/g, " ");
  }

  function utf8ToBase64(str) {
    const bytes = new TextEncoder().encode(str);
    let binary = "";
    for (let i = 0; i < bytes.length; i++) binary += String.fromCharCode(bytes[i]);
    return btoa(binary);
  }

  function base64ToUtf8(b64) {
    const binary = atob(String(b64 || "").replace(/\s+/g, ""));
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
    return new TextDecoder("utf-8").decode(bytes);
  }

  function getDefaultOrigin() {
    return String(state.market?.config?.origin || "TPE").trim().toUpperCase();
  }

  function detectGitHubRepo() {
    const saved = (localStorage.getItem(STORAGE_KEYS.ghRepo) || "").trim();
    if (saved) return saved;
    const fromConfig = String(state.market?.config?.repo || "").trim();
    if (fromConfig) return fromConfig;
    const host = window.location.hostname || "";
    if (host.endsWith(".github.io")) {
      const owner = host.slice(0, -".github.io".length);
      const seg = (window.location.pathname || "").split("/").filter(Boolean)[0];
      if (owner && seg) return `${owner}/${seg}`;
    }
    return "";
  }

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

  function normalizeRouteEntry(entry, defaultOrigin) {
    const origin = String(entry.origin || defaultOrigin || "TPE").trim().toUpperCase();
    const destination = String(entry.destination || entry.code || "").trim().toUpperCase();
    const minPriceRaw = entry.min_sane_price;
    const minPrice =
      minPriceRaw !== null && minPriceRaw !== undefined && minPriceRaw !== "" && Number.isFinite(Number(minPriceRaw))
        ? Math.max(1, Math.round(Number(minPriceRaw)))
        : null;
    return {
      route_id: `${origin}-${destination}`,
      origin,
      destination,
      name: String(entry.name || destination).trim() || destination,
      region: String(entry.region || "其他").trim() || "其他",
      enabled: entry.enabled !== false,
      min_sane_price: minPrice,
    };
  }

  function computeRepoSignature(routes) {
    return routes
      .map((r) => `${r.route_id}|${r.name}|${r.region}|${r.enabled ? 1 : 0}|${r.min_sane_price ?? ""}`)
      .join(";");
  }

  function saveManagedRoutesDraft() {
    try {
      const payload = {
        baseSignature: computeRepoSignature(state.repoRoutes),
        routes: state.managedRoutes,
      };
      localStorage.setItem(STORAGE_KEYS.routeDraft, JSON.stringify(payload));
    } catch (_) {}
  }

  function initManagedRoutes() {
    const defaultOrigin = getDefaultOrigin();
    const sourceList =
      Array.isArray(state.market.configured_routes) && state.market.configured_routes.length > 0
        ? state.market.configured_routes
        : state.market.routes || [];

    const repoRoutes = sourceList
      .map((r) => normalizeRouteEntry(r, defaultOrigin))
      .filter((r) => /^[A-Z]{3}$/.test(r.origin) && /^[A-Z]{3}$/.test(r.destination));

    state.repoRoutes = repoRoutes;
    const currentSig = computeRepoSignature(repoRoutes);

    let restored = null;
    try {
      const rawDraft = JSON.parse(localStorage.getItem(STORAGE_KEYS.routeDraft) || "null");
      if (rawDraft && Array.isArray(rawDraft.routes) && rawDraft.routes.length > 0) {
        const cleaned = rawDraft.routes
          .map((r) => normalizeRouteEntry(r, defaultOrigin))
          .filter((r) => /^[A-Z]{3}$/.test(r.origin) && /^[A-Z]{3}$/.test(r.destination));
        if (rawDraft.baseSignature === currentSig) {
          restored = cleaned;
        } else {
          // Repo config changed: keep latest repo routes and preserve any still-unsynced custom additions
          const repoIds = new Set(repoRoutes.map((r) => r.route_id));
          const extraUnsynced = cleaned.filter((r) => !repoIds.has(r.route_id));
          restored = [...repoRoutes.map((r) => ({ ...r })), ...extraUnsynced];
        }
      }
    } catch (_) {}

    if (!restored) {
      // Migrate legacy v1 custom presets if present
      const legacyExtras = [];
      try {
        const legacy = JSON.parse(localStorage.getItem(STORAGE_KEYS.customPresets) || "[]");
        const repoIds = new Set(repoRoutes.map((r) => r.route_id));
        for (const c of legacy) {
          if (c && c.code) {
            const norm = normalizeRouteEntry({ ...c, origin: defaultOrigin, enabled: true }, defaultOrigin);
            if (/^[A-Z]{3}$/.test(norm.destination) && !repoIds.has(norm.route_id)) {
              legacyExtras.push(norm);
            }
          }
        }
      } catch (_) {}
      restored = [...repoRoutes.map((r) => ({ ...r })), ...legacyExtras];
    }

    state.managedRoutes = restored;
    saveManagedRoutesDraft();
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
          <span class="watch-code">${escapeHtml(r.origin)} → ${escapeHtml(r.destination)}</span>
          <span class="watch-region">${escapeHtml(r.region || "其他")}</span>
        </div>
        <div class="watch-name">${escapeHtml(r.name)}</div>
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

    // Show unsynced custom routes added locally in browser so user sees them immediately
    const liveIds = new Set(routes.map((r) => r.route_id));
    const pendingRoutes = state.managedRoutes.filter((r) => r.enabled && !liveIds.has(r.route_id));
    if (pendingRoutes.length > 0 && state.regionFilter !== "僅看買點") {
      const divider = document.createElement("div");
      divider.className = "watchlist-pending-divider";
      divider.innerHTML = `<span>待同步自訂航線 (${pendingRoutes.length})</span><button type="button" class="btn-link">前往同步</button>`;
      divider.querySelector("button").addEventListener("click", () => openRouteManagerModal(false));
      list.appendChild(divider);

      for (const pr of pendingRoutes) {
        const matchesPending =
          !query ||
          pr.route_id.toLowerCase().includes(query) ||
          pr.origin.toLowerCase().includes(query) ||
          pr.destination.toLowerCase().includes(query) ||
          pr.name.toLowerCase().includes(query) ||
          (pr.region || "").toLowerCase().includes(query);
        if (!matchesPending) continue;

        const row = document.createElement("div");
        row.className = "watch-item pending-route";
        row.setAttribute("role", "listitem");
        const quickUrl = `https://www.google.com/travel/flights?q=${encodeURIComponent(`Flights from ${pr.origin} to ${pr.destination}`)}&curr=TWD&hl=zh-TW`;
        row.innerHTML = `
          <span class="route-status-pill pending">待同步</span>
          <div class="watch-info">
            <div class="watch-code-row">
              <span class="watch-code">${escapeHtml(pr.origin)} → ${escapeHtml(pr.destination)}</span>
              <span class="watch-region">${escapeHtml(pr.region || "自訂")}</span>
            </div>
            <div class="watch-name">${escapeHtml(pr.name)}</div>
          </div>
          <a class="btn-link" href="${quickUrl}" target="_blank" rel="noopener noreferrer">查票 ↗</a>
        `;
        row.querySelector("a").addEventListener("click", (ev) => ev.stopPropagation());
        row.addEventListener("click", () => openRouteManagerModal(false));
        list.appendChild(row);
      }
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

  function formatDestinationsToml(routes, defaultOrigin) {
    const defOrigin = String(defaultOrigin || "TPE").trim().toUpperCase();
    return routes
      .map((r) => {
        const lines = ["[[destinations]]"];
        if (r.origin && r.origin !== defOrigin) {
          lines.push(`origin = "${escapeTomlString(r.origin)}"`);
        }
        lines.push(`code = "${escapeTomlString(r.destination)}"`);
        lines.push(`name = "${escapeTomlString(r.name)}"`);
        lines.push(`region = "${escapeTomlString(r.region || "其他")}"`);
        lines.push(`enabled = ${r.enabled ? "true" : "false"}`);
        if (r.min_sane_price !== null && r.min_sane_price !== undefined) {
          lines.push(`min_sane_price = ${Math.round(r.min_sane_price)}`);
        }
        return lines.join("\n");
      })
      .join("\n\n");
  }

  function replaceDestinationsInToml(rawToml, routes, defaultOrigin) {
    const newline = rawToml.includes("\r\n") ? "\r\n" : "\n";
    const lines = rawToml.split(/\r?\n/);
    const destHeaderRe = /^[ \t]*\[\[destinations\]\][ \t]*(?:#.*)?$/;
    const tableHeaderRe = /^[ \t]*\[(?!\[)[^\]]+\][ \t]*(?:#.*)?$/;

    let firstDestIdx = -1;
    for (let i = 0; i < lines.length; i++) {
      if (destHeaderRe.test(lines[i])) {
        firstDestIdx = i;
        break;
      }
    }

    const formatted = formatDestinationsToml(routes, defaultOrigin);
    if (firstDestIdx === -1) {
      const prefix = rawToml.trimEnd();
      const combined = prefix ? `${prefix}\n\n${formatted}\n` : `${formatted}\n`;
      return combined.replace(/\n/g, newline);
    }

    let suffixStartIdx = -1;
    for (let i = firstDestIdx + 1; i < lines.length; i++) {
      if (tableHeaderRe.test(lines[i])) {
        suffixStartIdx = i;
        break;
      }
    }

    const prefixLines = lines.slice(0, firstDestIdx);
    while (prefixLines.length > 0 && prefixLines[prefixLines.length - 1].trim() === "") {
      prefixLines.pop();
    }

    const parts = [];
    if (prefixLines.length > 0) parts.push(prefixLines.join("\n"));
    parts.push(formatted);
    if (suffixStartIdx !== -1) {
      const suffix = lines.slice(suffixStartIdx).join("\n").trim();
      if (suffix) parts.push(suffix);
    }
    return `${parts.join("\n\n")}\n`.replace(/\n/g, newline);
  }

  function setInlineFeedback(elId, message, kind = "info", allowHtml = false) {
    const box = el(elId);
    if (!box) return;
    if (!message) {
      box.classList.add("hidden");
      box.textContent = "";
      return;
    }
    box.className = `inline-feedback ${kind}`;
    if (allowHtml) box.innerHTML = message;
    else box.textContent = message;
    box.classList.remove("hidden");
  }

  function updateGitHubLinks() {
    const repo = (el("gh-repo")?.value || detectGitHubRepo()).trim();
    const branch = (el("gh-branch")?.value || "main").trim() || "main";
    const editLink = el("link-edit-config");
    const wfLink = el("link-manage-workflow");
    if (repo && /^[^/\s]+\/[^/\s]+$/.test(repo)) {
      if (editLink) editLink.href = `https://github.com/${repo}/edit/${encodeURIComponent(branch)}/config.toml`;
      if (wfLink) wfLink.href = `https://github.com/${repo}/actions/workflows/manage_routes.yml`;
    } else {
      if (editLink) editLink.href = "https://github.com";
      if (wfLink) wfLink.href = "https://github.com";
    }
  }

  function renderTomlOutput() {
    const output = el("toml-output");
    if (!output) return;
    output.value = formatDestinationsToml(state.managedRoutes, getDefaultOrigin());
  }

  function resetRouteForm() {
    state.editingRouteId = null;
    el("route-form-heading").textContent = "新增自訂航線";
    el("btn-submit-route").textContent = "+ 加入航線";
    el("btn-cancel-edit").classList.add("hidden");
    el("custom-origin").value = getDefaultOrigin();
    el("custom-code").value = "";
    el("custom-name").value = "";
    el("custom-region").value = "自訂";
    el("custom-min-price").value = "";
  }

  function renderQuickPresets() {
    const strip = el("quick-presets-strip");
    if (!strip) return;
    strip.innerHTML = "";
    const existingIds = new Set(state.managedRoutes.map((r) => r.route_id));
    let count = 0;

    for (const p of QUICK_PRESETS) {
      const rid = `${p.origin}-${p.destination}`;
      if (existingIds.has(rid)) continue;
      count++;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "preset-pill";
      btn.textContent = `+ ${p.origin}→${p.destination} ${p.name}`;
      btn.addEventListener("click", () => {
        state.managedRoutes.push(normalizeRouteEntry({ ...p, enabled: true }, getDefaultOrigin()));
        saveManagedRoutesDraft();
        setInlineFeedback("route-form-msg", `已加入 ${p.origin} → ${p.destination}（${p.name}），記得同步到 GitHub 才會開始自動抓價。`, "ok");
        renderRouteManagerModal();
        renderWatchlist();
      });
      strip.appendChild(btn);
    }

    if (count === 0) {
      strip.innerHTML = '<span class="muted">所有常用範例皆已加入清單</span>';
    }
  }

  function renderManagedRoutesList() {
    const container = el("managed-routes-list");
    if (!container) return;
    container.innerHTML = "";

    const enabledCount = state.managedRoutes.filter((r) => r.enabled).length;
    el("managed-routes-summary").textContent = `目前航線清單：共 ${state.managedRoutes.length} 條（啟用 ${enabledCount} 條）`;

    if (state.managedRoutes.length === 0) {
      container.innerHTML = '<div class="muted" style="padding:10px;text-align:center;">目前沒有任何航線，請使用上方表單新增。</div>';
      return;
    }

    const repoMap = new Map(state.repoRoutes.map((r) => [r.route_id, r]));

    for (const route of state.managedRoutes) {
      const repoEntry = repoMap.get(route.route_id);
      let statusText = "待同步新增";
      let statusClass = "pending";
      if (repoEntry) {
        const changed =
          repoEntry.name !== route.name ||
          repoEntry.region !== route.region ||
          repoEntry.enabled !== route.enabled ||
          repoEntry.min_sane_price !== route.min_sane_price;
        if (changed) {
          statusText = "已修改待同步";
          statusClass = "pending";
        } else if (route.enabled) {
          statusText = "追蹤中";
          statusClass = "synced";
        } else {
          statusText = "已停用";
          statusClass = "";
        }
      } else if (!route.enabled) {
        statusText = "待同步(停用)";
        statusClass = "";
      }

      const row = document.createElement("div");
      row.className = `managed-route-row${route.enabled ? "" : " is-disabled"}`;

      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = route.enabled;
      cb.setAttribute("aria-label", `啟用或停用 ${route.origin} 到 ${route.destination}`);
      cb.addEventListener("change", () => {
        if (!cb.checked && state.managedRoutes.filter((r) => r.enabled).length <= 1) {
          cb.checked = true;
          setInlineFeedback("route-form-msg", "至少需保留 1 條啟用中的航線，否則排程設定會無法通過驗證。", "err");
          return;
        }
        route.enabled = cb.checked;
        saveManagedRoutesDraft();
        setInlineFeedback("route-form-msg", "");
        renderRouteManagerModal();
        renderWatchlist();
      });

      const codeEl = document.createElement("span");
      codeEl.className = "route-code-badge";
      codeEl.textContent = `${route.origin} → ${route.destination}`;

      const metaEl = document.createElement("div");
      metaEl.className = "route-main-meta";
      const minPriceTag = route.min_sane_price ? `<span class="region-tag">下限 NT$${route.min_sane_price}</span>` : "";
      metaEl.innerHTML = `
        <span class="route-main-name">${escapeHtml(route.name)}</span>
        <span class="region-tag">${escapeHtml(route.region || "其他")}</span>
        ${minPriceTag}
      `;

      const statusEl = document.createElement("span");
      statusEl.className = `route-status-pill ${statusClass}`;
      statusEl.textContent = statusText;

      const actionsEl = document.createElement("div");
      actionsEl.className = "route-row-actions";

      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "btn-link";
      editBtn.textContent = "編輯";
      editBtn.addEventListener("click", () => {
        state.editingRouteId = route.route_id;
        el("route-form-heading").textContent = `編輯航線：${route.origin} → ${route.destination}`;
        el("btn-submit-route").textContent = "儲存修改";
        el("btn-cancel-edit").classList.remove("hidden");
        el("custom-origin").value = route.origin;
        el("custom-code").value = route.destination;
        el("custom-name").value = route.name;
        el("custom-region").value = route.region || "自訂";
        el("custom-min-price").value = route.min_sane_price ?? "";
        el("custom-name").focus();
      });

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn-link btn-danger-link";
      delBtn.textContent = "刪除";
      delBtn.addEventListener("click", () => {
        const remainingEnabled = state.managedRoutes.filter((r) => r.route_id !== route.route_id && r.enabled).length;
        if (remainingEnabled === 0) {
          setInlineFeedback("route-form-msg", "無法刪除最後一條啟用中的航線，請先新增或啟用其他航線。", "err");
          return;
        }
        state.managedRoutes = state.managedRoutes.filter((r) => r.route_id !== route.route_id);
        if (state.editingRouteId === route.route_id) resetRouteForm();
        saveManagedRoutesDraft();
        setInlineFeedback("route-form-msg", `已從清單移除 ${route.origin} → ${route.destination}（記得同步回 GitHub）。`, "info");
        renderRouteManagerModal();
        renderWatchlist();
      });

      actionsEl.appendChild(editBtn);
      actionsEl.appendChild(delBtn);

      row.appendChild(cb);
      row.appendChild(codeEl);
      row.appendChild(metaEl);
      row.appendChild(statusEl);
      row.appendChild(actionsEl);
      container.appendChild(row);
    }
  }

  function renderRouteManagerModal() {
    renderQuickPresets();
    renderManagedRoutesList();
    renderTomlOutput();
    updateGitHubLinks();
  }

  function openRouteManagerModal(focusDestination = false) {
    const repoInput = el("gh-repo");
    const branchInput = el("gh-branch");
    const tokenInput = el("gh-token");
    if (repoInput && !repoInput.value.trim()) {
      repoInput.value = detectGitHubRepo();
    }
    if (branchInput) {
      branchInput.value = localStorage.getItem(STORAGE_KEYS.ghBranch) || branchInput.value || "main";
    }
    if (tokenInput) {
      tokenInput.value = localStorage.getItem(STORAGE_KEYS.ghToken) || "";
    }
    setInlineFeedback("route-form-msg", "");
    setInlineFeedback("gh-sync-status", "");
    renderRouteManagerModal();
    el("config-modal").classList.remove("hidden");
    if (focusDestination) {
      el("custom-code")?.focus();
    }
  }

  async function syncRoutesToGitHub() {
    const repo = el("gh-repo").value.trim();
    const branch = el("gh-branch").value.trim() || "main";
    const token = el("gh-token").value.trim();
    const triggerFetch = el("gh-trigger-fetch").checked;

    if (!/^[^/\s]+\/[^/\s]+$/.test(repo)) {
      setInlineFeedback("gh-sync-status", "請輸入正確的 Repository 格式，例如 jiajiehsu/flight-deal-tracker。", "err");
      return;
    }
    if (!token) {
      setInlineFeedback(
        "gh-sync-status",
        "請先填入 GitHub Fine-Grained Token（僅存本機瀏覽器），或改用下方「方式二：Actions 表單增刪 / 編輯 config.toml」。",
        "err"
      );
      return;
    }
    if (!state.managedRoutes.some((r) => r.enabled)) {
      setInlineFeedback("gh-sync-status", "至少需要 1 條啟用中的航線才能同步。", "err");
      return;
    }

    localStorage.setItem(STORAGE_KEYS.ghRepo, repo);
    localStorage.setItem(STORAGE_KEYS.ghBranch, branch);
    localStorage.setItem(STORAGE_KEYS.ghToken, token);
    updateGitHubLinks();

    const syncBtn = el("btn-sync-github");
    syncBtn.disabled = true;
    syncBtn.textContent = "同步中…";
    setInlineFeedback("gh-sync-status", "正在讀取 GitHub 上的 config.toml…", "info");

    const headers = {
      Accept: "application/vnd.github+json",
      Authorization: `Bearer ${token}`,
      "X-GitHub-Api-Version": "2022-11-28",
    };

    try {
      const getResp = await fetch(
        `https://api.github.com/repos/${repo}/contents/config.toml?ref=${encodeURIComponent(branch)}`,
        { headers }
      );
      if (!getResp.ok) {
        const errBody = await getResp.json().catch(() => ({}));
        throw new Error(`讀取 config.toml 失敗 (${getResp.status}): ${errBody.message || getResp.statusText}`);
      }
      const fileData = await getResp.json();
      const currentToml = base64ToUtf8(fileData.content);
      const updatedToml = replaceDestinationsInToml(currentToml, state.managedRoutes, getDefaultOrigin());

      setInlineFeedback("gh-sync-status", "正在將自訂航線寫入 GitHub config.toml…", "info");
      const putResp = await fetch(`https://api.github.com/repos/${repo}/contents/config.toml`, {
        method: "PUT",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify({
          message: `chore(routes): update custom routes (${state.managedRoutes.filter((r) => r.enabled).length} enabled)`,
          content: utf8ToBase64(updatedToml),
          sha: fileData.sha,
          branch,
        }),
      });
      if (!putResp.ok) {
        const errBody = await putResp.json().catch(() => ({}));
        throw new Error(`寫入 config.toml 失敗 (${putResp.status}): ${errBody.message || putResp.statusText}`);
      }

      // Sync succeeded — mark repoRoutes snapshot updated locally
      state.repoRoutes = state.managedRoutes.map((r) => ({ ...r }));
      saveManagedRoutesDraft();
      renderRouteManagerModal();

      let workflowMsg = "";
      if (triggerFetch) {
        setInlineFeedback("gh-sync-status", "config.toml 已更新！正在觸發 GitHub Actions 抓價任務…", "info");
        const wfResp = await fetch(
          `https://api.github.com/repos/${repo}/actions/workflows/flight_tracker.yml/dispatches`,
          {
            method: "POST",
            headers: { ...headers, "Content-Type": "application/json" },
            body: JSON.stringify({
              ref: branch,
              inputs: { mode: "normal", provider_override: "", dry_run: "false" },
            }),
          }
        );
        if (wfResp.ok) {
          const actionsUrl = `https://github.com/${repo}/actions/workflows/flight_tracker.yml`;
          workflowMsg = `並已啟動抓價排程！<a href="${actionsUrl}" target="_blank" rel="noopener noreferrer" class="btn-link">查看 Actions 執行進度 ↗</a>（完成後重新整理此頁即可看到新航線票價）`;
        } else {
          const errBody = await wfResp.json().catch(() => ({}));
          workflowMsg = `但自動觸發 Workflow 失敗（${wfResp.status}: ${escapeHtml(errBody.message || "請確認 Token 具 Actions: Read and write 權限")}），可先手動到 GitHub Actions 執行。`;
        }
      } else {
        workflowMsg = "下次定時排程（或手動執行 Workflow）將套用新航線。";
      }

      setInlineFeedback("gh-sync-status", `✅ config.toml 已同步回 GitHub！${workflowMsg}`, "ok", true);
    } catch (err) {
      setInlineFeedback("gh-sync-status", `❌ ${err.message || "同步失敗，請檢查網路、Repo 名稱與 Token 權限。"}`, "err");
    } finally {
      syncBtn.disabled = false;
      syncBtn.textContent = "🚀 一鍵同步到 GitHub";
    }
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
    const closeModal = () => {
      modal.classList.add("hidden");
      resetRouteForm();
    };
    el("btn-manage-countries").addEventListener("click", () => openRouteManagerModal(false));
    el("btn-quick-add-route")?.addEventListener("click", () => openRouteManagerModal(true));
    el("btn-close-modal").addEventListener("click", closeModal);
    el("config-modal-backdrop").addEventListener("click", closeModal);
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && !modal.classList.contains("hidden")) closeModal();
    });

    el("btn-cancel-edit").addEventListener("click", () => {
      resetRouteForm();
      setInlineFeedback("route-form-msg", "");
    });

    el("btn-reset-routes").addEventListener("click", () => {
      state.managedRoutes = state.repoRoutes.map((r) => ({ ...r }));
      resetRouteForm();
      saveManagedRoutesDraft();
      setInlineFeedback("route-form-msg", "已恢復為目前 Repository 中的航線設定。", "info");
      renderRouteManagerModal();
      renderWatchlist();
    });

    el("custom-airport-form").addEventListener("submit", (e) => {
      e.preventDefault();
      const origin = el("custom-origin").value.trim().toUpperCase();
      const code = el("custom-code").value.trim().toUpperCase();
      const name = el("custom-name").value.trim();
      const region = el("custom-region").value.trim() || "自訂";
      const minPriceStr = el("custom-min-price").value.trim();
      const minPrice = minPriceStr ? Number(minPriceStr) : null;

      if (!/^[A-Z]{3}$/.test(origin)) {
        setInlineFeedback("route-form-msg", "出發機場代碼必須為 3 碼英文 IATA 代碼（例如 TPE、KHH、TSA）。", "err");
        return;
      }
      if (!/^[A-Z]{3}$/.test(code)) {
        setInlineFeedback("route-form-msg", "目的地機場代碼必須為 3 碼英文 IATA 代碼（例如 FUK、CDG、SYD）。", "err");
        return;
      }
      if (origin === code) {
        setInlineFeedback("route-form-msg", `出發地與目的地不可皆為 ${origin}。`, "err");
        return;
      }
      if (!name) {
        setInlineFeedback("route-form-msg", "請輸入航線顯示名稱（例如 日本（福岡））。", "err");
        return;
      }
      if (minPrice !== null && (!Number.isFinite(minPrice) || minPrice < 1)) {
        setInlineFeedback("route-form-msg", "最低合理價下限必須為大於 0 的數字。", "err");
        return;
      }

      const newEntry = normalizeRouteEntry(
        { origin, destination: code, name, region, enabled: true, min_sane_price: minPrice },
        getDefaultOrigin()
      );

      if (state.editingRouteId) {
        const conflict = state.managedRoutes.some(
          (r) => r.route_id === newEntry.route_id && r.route_id !== state.editingRouteId
        );
        if (conflict) {
          setInlineFeedback("route-form-msg", `清單中已存在 ${origin} → ${code}，請直接編輯該筆航線。`, "err");
          return;
        }
        state.managedRoutes = state.managedRoutes.map((r) =>
          r.route_id === state.editingRouteId ? { ...newEntry, enabled: r.enabled } : r
        );
        setInlineFeedback("route-form-msg", `已更新 ${origin} → ${code}（${name}）。`, "ok");
      } else {
        const existingIdx = state.managedRoutes.findIndex((r) => r.route_id === newEntry.route_id);
        if (existingIdx >= 0) {
          state.managedRoutes[existingIdx] = newEntry;
          setInlineFeedback("route-form-msg", `已更新既有航線 ${origin} → ${code}（${name}）並設為啟用。`, "ok");
        } else {
          state.managedRoutes.push(newEntry);
          setInlineFeedback("route-form-msg", `已新增自訂航線 ${origin} → ${code}（${name}）！請同步至 GitHub 開始自動抓價。`, "ok");
        }
      }

      resetRouteForm();
      saveManagedRoutesDraft();
      renderRouteManagerModal();
      renderWatchlist();
    });

    el("gh-repo").addEventListener("input", () => {
      localStorage.setItem(STORAGE_KEYS.ghRepo, el("gh-repo").value.trim());
      updateGitHubLinks();
    });
    el("gh-branch").addEventListener("input", () => {
      localStorage.setItem(STORAGE_KEYS.ghBranch, el("gh-branch").value.trim() || "main");
      updateGitHubLinks();
    });
    el("gh-token").addEventListener("input", () => {
      const val = el("gh-token").value.trim();
      if (val) localStorage.setItem(STORAGE_KEYS.ghToken, val);
      else localStorage.removeItem(STORAGE_KEYS.ghToken);
    });
    el("btn-clear-token").addEventListener("click", () => {
      el("gh-token").value = "";
      localStorage.removeItem(STORAGE_KEYS.ghToken);
      setInlineFeedback("gh-sync-status", "已從本機瀏覽器清除 Token。", "info");
    });
    el("btn-sync-github").addEventListener("click", syncRoutesToGitHub);

    el("btn-copy-toml").addEventListener("click", async () => {
      const txt = el("toml-output").value;
      try {
        await navigator.clipboard.writeText(txt);
        el("btn-copy-toml").textContent = "已複製 ✓";
        setTimeout(() => (el("btn-copy-toml").textContent = "複製 TOML"), 1800);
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
    const marketUrl = document.body?.dataset?.marketUrl || "./data/market.json";
    try {
      const resp = await fetch(marketUrl, { cache: "no-store" });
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
    initManagedRoutes();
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
